"""Session orchestration: snapshots, lot-aware decisions and band episodes."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from .ledger import IdFactory, PortfolioLedger
from .model import (
    DecisionAction,
    EpisodeState,
    FillStatus,
    Side,
    Snapshot,
    TriggerEpisode,
)
from .rebalance import (
    SessionConstraints,
    TurnoverMeter,
    choose_plan,
    execute_plan,
)
from .snapshots import SnapshotStore


class BandTriggerController:
    """State machine for crossing-band triggers.

    Policy delivered in this exercise is **band-cross trigger**, not a fixed
    rebalance clock:

    * A crossing creates/continues an episode for that risk line and direction.
    * If execution cannot obtain enough round lots or turnover capacity, the
      episode stays open with an explicit blocked/pending reason; no stale
      order is retried blindly.
    * If the next visible snapshot crosses in the opposite direction, the old
      episode is marked ``SUPERSEDED`` and a new opposite episode starts.
    * When a later immutable snapshot shows the line back inside the band, the
      episode is closed ``CLOSED_IN_BAND`` and any residual intent is dropped.
    """

    def __init__(self, portfolio_id: str, episode_id_factory: IdFactory) -> None:
        self.portfolio_id = portfolio_id
        self.episode_id_factory = episode_id_factory
        self.active: dict[str, TriggerEpisode] = {}
        self.all_episodes: list[TriggerEpisode] = []

    def reconcile_pre_trade(
        self, snapshot: Snapshot
    ) -> dict[str, TriggerEpisode]:
        breached = {
            deviation.line_id: deviation
            for deviation in snapshot.deviations
            if deviation.breached
        }
        result: dict[str, TriggerEpisode] = {}

        for line_id, deviation in breached.items():
            direction = Side.SELL if deviation.deviation > 0 else Side.BUY
            existing = self.active.get(line_id)
            terminal = existing is not None and existing.state in {
                EpisodeState.SUPERSEDED,
                EpisodeState.CLOSED_IN_BAND,
                EpisodeState.CLOSED_NO_BREACH,
            }

            if existing is None or terminal:
                episode = TriggerEpisode(
                    episode_id=self.episode_id_factory.next_id(),
                    portfolio_id=self.portfolio_id,
                    started_snapshot_id=snapshot.snapshot_id,
                    line_id=line_id,
                    instrument_id=deviation.instrument_id,
                    first_direction=direction,
                    state=EpisodeState.OPEN_PENDING,
                    opened_at=snapshot.taken_at,
                    updated_at=snapshot.taken_at,
                    history=[
                        {
                            "at": snapshot.taken_at.isoformat(),
                            "event": "EPISODE_OPENED",
                            "snapshot_id": snapshot.snapshot_id,
                            "direction": direction.value,
                            "deviation": str(deviation.deviation),
                            "abs_deviation": str(deviation.abs_deviation),
                            "band": str(deviation.band),
                        }
                    ],
                )
                self.active[line_id] = episode
                self.all_episodes.append(episode)
            elif existing.first_direction != direction:
                existing.state = EpisodeState.SUPERSEDED
                existing.closed_at = snapshot.taken_at
                existing.close_reason = (
                    f"opposite band crossing at {snapshot.snapshot_id}: "
                    f"{existing.first_direction.value} -> {direction.value}; "
                    "stale intent is not executed"
                )
                existing.add_history(
                    snapshot.taken_at,
                    "SUPERSEDED_BY_OPPOSITE_CROSSING",
                    new_snapshot_id=snapshot.snapshot_id,
                    new_direction=direction.value,
                    deviation=str(deviation.deviation),
                )
                episode = TriggerEpisode(
                    episode_id=self.episode_id_factory.next_id(),
                    portfolio_id=self.portfolio_id,
                    started_snapshot_id=snapshot.snapshot_id,
                    line_id=line_id,
                    instrument_id=deviation.instrument_id,
                    first_direction=direction,
                    state=EpisodeState.OPEN_PENDING,
                    opened_at=snapshot.taken_at,
                    updated_at=snapshot.taken_at,
                    history=[
                        {
                            "at": snapshot.taken_at.isoformat(),
                            "event": "EPISODE_OPENED_OPPOSITE",
                            "snapshot_id": snapshot.snapshot_id,
                            "direction": direction.value,
                            "deviation": str(deviation.deviation),
                            "supersedes_episode": existing.episode_id,
                        }
                    ],
                )
                self.active[line_id] = episode
                self.all_episodes.append(episode)
            else:
                existing.add_history(
                    snapshot.taken_at,
                    "SAME_DIRECTION_CROSSING_OBSERVED",
                    snapshot_id=snapshot.snapshot_id,
                    deviation=str(deviation.deviation),
                )
            result[line_id] = self.active[line_id]

        for line_id, episode in list(self.active.items()):
            if line_id in breached:
                continue
            if episode.state in {
                EpisodeState.CLOSED_IN_BAND,
                EpisodeState.CLOSED_NO_BREACH,
                EpisodeState.SUPERSEDED,
            }:
                continue
            episode.state = EpisodeState.CLOSED_IN_BAND
            episode.closed_at = snapshot.taken_at
            episode.close_reason = (
                f"line back inside risk band at {snapshot.snapshot_id}; "
                "residual lot intent is cancelled"
            )
            episode.add_history(
                snapshot.taken_at,
                "CLOSED_REENTERED_BAND",
                snapshot_id=snapshot.snapshot_id,
            )
            self.active.pop(line_id, None)
            result[line_id] = episode

        return result

    def record_decision(
        self,
        episode: TriggerEpisode | None,
        decision_id: str,
        snapshot: Snapshot,
        action: DecisionAction,
        execution: Any | None,
        reason: str,
    ) -> None:
        if episode is None:
            return
        episode.related_decision_ids.append(decision_id)
        if execution is None:
            if action == DecisionAction.NO_FEASIBLE_TRADE:
                episode.state = EpisodeState.OPEN_BLOCKED
            episode.add_history(
                snapshot.taken_at,
                "DECISION_NO_FILL",
                decision_id=decision_id,
                action=action.value,
                reason=reason,
            )
            return

        fills = execution.fills
        episode.add_history(
            snapshot.taken_at,
            "DECISION_EXECUTED",
            decision_id=decision_id,
            action=action.value,
            fill_ids=[fill.fill_id for fill in fills],
            turnover_gross=str(execution.turnover_gross),
            fees=str(execution.fees),
            residual_reasons=list(execution.residual_reasons),
        )
        post = {item.line_id: item for item in execution.projected_deviations}
        line_dev = post.get(episode.line_id)
        if line_dev is not None and not line_dev.breached and all(
            result.filled_lots >= result.requested_lots
            for result in execution.leg_results
        ):
            episode.state = EpisodeState.EXECUTED_PENDING_CONFIRMATION
        elif fills:
            episode.state = EpisodeState.OPEN_PENDING
        else:
            episode.state = EpisodeState.OPEN_BLOCKED


@dataclass
class DeskEngine:
    snapshot_store: SnapshotStore = field(default_factory=SnapshotStore)
    plan_ids: IdFactory = field(default_factory=lambda: IdFactory("PLAN"))
    fill_ids: IdFactory = field(default_factory=lambda: IdFactory("FILL"))
    decision_ids: IdFactory = field(default_factory=lambda: IdFactory("DEC"))
    episode_ids: IdFactory = field(default_factory=lambda: IdFactory("EP"))
    decisions: list[dict[str, Any]] = field(default_factory=list)

    def run_tick(
        self,
        *,
        ledger: PortfolioLedger,
        snapshot: Snapshot,
        constraints: SessionConstraints,
        meter: TurnoverMeter,
        controller: BandTriggerController | None = None,
    ) -> dict[str, Any]:
        episodes = (
            controller.reconcile_pre_trade(snapshot) if controller else {}
        )
        plan_id = self.plan_ids.next_id()
        plan = choose_plan(
            snapshot=snapshot,
            instruments=ledger.instruments,
            constraints=constraints,
            turnover_used=meter.used,
            plan_id=plan_id,
        )

        execution = None
        if plan.legs:
            execution = execute_plan(
                ledger=ledger,
                snapshot=snapshot,
                plan=plan,
                constraints=constraints,
                meter=meter,
                fill_ids=self.fill_ids,
                timestamp=snapshot.taken_at,
            )
            if execution.fills:
                planned_legs_all_filled = all(
                    result.filled_lots == result.requested_lots
                    and result.status == FillStatus.FILLED
                    for result in execution.leg_results
                )
                action = (
                    DecisionAction.EXECUTED
                    if planned_legs_all_filled
                    else DecisionAction.PARTIALLY_EXECUTED
                )
            else:
                action = DecisionAction.BLOCKED
        elif any(deviation.breached for deviation in snapshot.deviations):
            action = DecisionAction.NO_FEASIBLE_TRADE
        else:
            action = DecisionAction.NO_BREACH

        decision_id = self.decision_ids.next_id()
        breached_lines = [
            deviation.line_id
            for deviation in snapshot.deviations
            if deviation.breached
        ]
        episode_ids: list[str] = []
        if controller is not None:
            # Attach the same decision to every risk-line episode crossed on this
            # snapshot; a multi-leg Alpha rebalance can resolve two episodes.
            for line_id in breached_lines:
                episode = episodes.get(line_id)
                if episode is None:
                    continue
                controller.record_decision(
                    episode,
                    decision_id,
                    snapshot,
                    action,
                    execution,
                    plan.note,
                )
                episode_ids.append(episode.episode_id)

        decision = {
            "decision_id": decision_id,
            "portfolio_id": ledger.portfolio_id,
            "snapshot_id": snapshot.snapshot_id,
            "target_version": snapshot.target_version,
            "taken_at": snapshot.taken_at.isoformat(),
            "data_as_of": snapshot.data_as_of.isoformat(),
            "action": action.value,
            "reason": plan.note,
            "meter_used_after": str(meter.used),
            "meter_cap": None if meter.cap is None else str(meter.cap),
            "episode_ids": episode_ids,
            "episode_id": episode_ids[0] if episode_ids else None,
            "plan": plan.as_dict(),
            "execution": None if execution is None else execution.as_dict(),
        }
        self.decisions.append(decision)
        return decision
