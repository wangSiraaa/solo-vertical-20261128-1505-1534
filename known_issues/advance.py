"""An authorized score review can advance through its next published beat."""
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paper_review.demo import ALLOC_ISSUED, _add_price_series, _beat_times
from paper_review.domain import Allocation, SeatSpec, Window
from paper_review.errors import BeatFinalizedError
from paper_review.system import PaperReviewSystem


def prepared(first, last, name):
    system = PaperReviewSystem(name)
    allocation = Allocation("trial-1", 1, Fraction(1, 2), Window(1, 3), "值班", "席", ALLOC_ISSUED)
    system.open_session([allocation], [SeatSpec("席", "值班", 1)], ALLOC_ISSUED)
    market = _add_price_series(system, batch_id=name + "-market", prefix=name,
                              prices=[100, 101, 102, 101], description="离线纸面")
    for beat in range(first, last + 1):
        publish(system, beat)
    return system, market


def publish(system, beat):
    before, event, _ = _beat_times(beat)
    system.ledger.submit(trial_id="trial-1", beat=beat, direction="UP", strength="1/2",
                         sealed_at=before, arrived_at=before)
    system.reveal_beat(beat, event)


def check():
    fresh, fresh_market = prepared(1, 3, "ordinary")
    first = fresh.run_signed_route(3, fresh_market)
    assert first.cases[0].assigned_beat == 2
    working, original_market = prepared(1, 2, "carried")
    previous = working.run_signed_route(2, original_market)
    assert previous.cases[0].assigned_beat == 2
    print("Control: fresh complete review and original two-beat review both assign one case at beat 2.", flush=True)
    publish(working, 3)
    try:
        follow = working.run_signed_route(3, original_market)
    except BeatFinalizedError as exc:
        raise AssertionError("D03_ADVANCE: a legitimate next beat cannot follow the settled old case") from exc
    assert [c.assigned_beat for c in follow.cases] == [2]


if __name__ == "__main__":
    check()
