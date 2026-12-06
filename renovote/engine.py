"""Generic consent matching, ballot tally and package authorization.

The engine never hard-codes the left/right drainage plan ids.  A ballot is
either:

* ``exact_package`` -- a direct signature pinned to one published proposal
  revision (the whole published package); or
* ``scope`` -- a conditional signature carrying an explicit change boundary
  (required roles, per-line caps, package cap, published condition tags).

A candidate package is recognized solely through those generic predicates.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from .crypto import verify_signature

DRAINAGE_ROLE = "drainage"
NIGHT_LIGHT_ROLE = "night_light"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def majority_threshold(valid_ballot_count: int) -> int:
    """Strictly-more-than-half: floor(n/2) + 1.  n=20 -> 11."""
    return math.floor(valid_ballot_count / 2) + 1


def _role_lines(package: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for line in package.get("lines", []):
        out.setdefault(line["role"], []).append(line)
    return out


def consent_matches_package(
    consent: dict[str, Any], package: dict[str, Any]
) -> tuple[bool, list[str]]:
    """Return (matches, human-readable reasons).  Pure and data-driven."""
    mode = consent.get("mode")
    reasons: list[str] = []

    if mode == "exact_package":
        if consent.get("proposal_id") != package.get("proposal_id"):
            return False, [
                f"direct pin proposal {consent.get('proposal_id')!r} != "
                f"candidate {package.get('proposal_id')!r}"
            ]
        if consent.get("revision") != package.get("revision"):
            return False, [
                f"direct signature pins revision {consent.get('revision')!r}; "
                f"candidate is {package.get('revision')!r} (published whole "
                "package only; a changed detail is a different revision)"
            ]
        return True, [f"exact direct signature for {package['proposal_id']}@{package['revision']}"]

    if mode != "scope":
        return False, [f"unknown consent mode {mode!r}"]

    roles = _role_lines(package)

    for role in consent.get("required_roles", []):
        if role not in roles:
            return False, [f"boundary requires role {role!r} but package lacks it (atomic combo)"]
    reasons.append("all required roles present in one package")

    for role in consent.get("exclusive_roles", []):
        if len(roles.get(role, [])) != 1:
            return False, [
                f"exclusive role {role!r} must have exactly one chosen detail, "
                f"package has {len(roles.get(role, []))}"
            ]
    reasons.append("exclusive-plan rule satisfied")

    line_caps = consent.get("line_caps", {})
    for line in package.get("lines", []):
        cap = line_caps.get(line["role"], line_caps.get(line["item_code"]))
        if cap is not None and line["amount_quota"] > cap:
            return False, [
                f"line {line['item_code']}/{line.get('detail_id')} amount "
                f"{line['amount_quota']} exceeds boundary cap {cap} for role {line['role']}"
            ]
    reasons.append("every line within written per-line caps")

    package_cap = consent.get("package_cap")
    if package_cap is not None and package.get("total_quota", 0) > package_cap:
        return False, [
            f"package total {package['total_quota']} exceeds boundary package cap {package_cap}"
        ]
    if package_cap is not None:
        reasons.append(f"package total within cap {package_cap}")

    tag_pool = {tag for line in package.get("lines", []) for tag in line.get("condition_tags", [])}
    for tag in consent.get("must_meet_tags", []):
        if tag not in tag_pool:
            return False, [f"published condition tag {tag!r} not satisfied by candidate detail"]
    if consent.get("must_meet_tags"):
        reasons.append("all published condition tags satisfied")

    if not consent.get("allow_substitution", False):
        # A scope vote without substitution permission only covers the envelope
        # as published; treat any detail variation as out of boundary.  Our
        # fixture scope votes that may carry alternatives set this true.
        pinned = consent.get("pinned_detail_ids")
        if pinned is not None:
            present = {line.get("detail_id") for line in package.get("lines", [])}
            if not set(pinned).issubset(present):
                return False, ["scope does not allow substitution and pinned details differ"]
    reasons.append("boundary match (roles/caps/conditions)")
    return True, reasons


def validate_package_prerequisites(
    package: dict[str, Any], round_cfg: dict[str, Any]
) -> list[dict[str, str]]:
    """Check the published prerequisites (PRE-1..PRE-4 style rules)."""
    checks: list[dict[str, str]] = []
    lines = package.get("lines", [])
    drainage_lines = [ln for ln in lines if ln.get("role") == DRAINAGE_ROLE]
    night_lines = [ln for ln in lines if ln.get("role") == NIGHT_LIGHT_ROLE]

    checks.append(
        {
            "code": "PRE-1",
            "ok": str(len(drainage_lines) <= 1).lower(),
            "detail": f"drainage plans in package: {[ln.get('detail_id') for ln in drainage_lines]} "
            "(left/right alternatives are mutually exclusive, at most one)",
        }
    )
    checks.append(
        {
            "code": "PRE-2",
            "ok": str(not night_lines or bool(drainage_lines)).lower(),
            "detail": "night light may only be applied together with one same-batch drainage line",
        }
    )
    cap = round_cfg["budget_cap"]
    total = package.get("total_quota", sum(ln["amount_quota"] for ln in lines))
    checks.append(
        {
            "code": "PRE-4-CAP",
            "ok": str(total <= cap).lower(),
            "detail": f"package total {total} <= round budget cap {cap}",
        }
    )
    bad_amounts = [ln.get("detail_id") for ln in lines if ln.get("amount_quota", 0) <= 0]
    checks.append(
        {
            "code": "PRE-4-LINES",
            "ok": str(not bad_amounts).lower(),
            "detail": f"every approved line carries an explicit positive quota; bad={bad_amounts}",
        }
    )
    return checks


def verify_ballot_signatures(
    ballots: list[dict[str, Any]], ballot_key: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    valid, invalid = [], []
    for b in ballots:
        payload = {k: v for k, v in b.items() if k != "signature"}
        if verify_signature(ballot_key, payload, b.get("signature", "")):
            valid.append(b)
        else:
            invalid.append({"ballot_id": b.get("ballot_id"), "reason": "bad signature"})
    return valid, invalid


def tally_candidate(
    ballots: list[dict[str, Any]], package: dict[str, Any]
) -> dict[str, Any]:
    matched: list[dict[str, Any]] = []
    trace: list[dict[str, Any]] = []
    for b in ballots:
        ok, reasons = consent_matches_package(b["consent"], package)
        trace.append(
            {
                "ballot_id": b["ballot_id"],
                "group_id": b.get("group_id"),
                "kind": b.get("kind"),
                "matched": ok,
                "reasons": reasons,
            }
        )
        if ok:
            matched.append(b)
    return {
        "proposal_id": package["proposal_id"],
        "revision": package["revision"],
        "title": package.get("title"),
        "count": len(matched),
        "ballot_ids": [b["ballot_id"] for b in matched],
        "trace": trace,
    }


def evaluate_round(
    ballots: list[dict[str, Any]],
    proposals: list[dict[str, Any]],
    round_cfg: dict[str, Any],
    *,
    ballot_key: str | None = None,
    verify_sigs: bool = True,
    threshold_override: int | None = None,
    threshold_basis: str | None = None,
) -> dict[str, Any]:
    """Tally every published candidate and build the package authorization.

    Only a candidate that (a) satisfies the published prerequisites and
    (b) reaches the strict-majority threshold on the ballots whose consent
    actually covers that exact composition is authorized.  There is no
    cross-ballot item stitching anywhere in this path.

    The threshold is normally ``floor(valid/2)+1`` over the supplied ledger.
    When re-checking mutations of one sealed round (a vote withdrawn after
    sealing), pass ``threshold_override`` equal to the threshold fixed by the
    sealed round's published ballot count (20 -> 11): a withdrawn vote lowers
    support but does not quietly shrink the round's majority bar.
    """
    invalid_sigs: list[dict[str, Any]] = []
    if verify_sigs and ballot_key is not None:
        valid_ballots, invalid_sigs = verify_ballot_signatures(ballots, ballot_key)
    else:
        valid_ballots = list(ballots)

    n = len(valid_ballots)
    threshold = threshold_override if threshold_override is not None else majority_threshold(n)
    threshold_source = threshold_basis or (
        f"strict_more_than_half_of_{n}_supplied_ballots" if threshold_override is None
        else "override_fixed_by_sealed_round"
    )

    tallies = [tally_candidate(valid_ballots, p) for p in proposals]
    prereq = {
        f"{p['proposal_id']}@{p['revision']}": validate_package_prerequisites(p, round_cfg)
        for p in proposals
    }

    authorized: list[dict[str, Any]] = []
    for t, p in zip(tallies, proposals):
        checks = prereq[f"{p['proposal_id']}@{p['revision']}"]
        prereq_ok = all(c["ok"] == "true" for c in checks)
        passes = t["count"] >= threshold and prereq_ok
        t["threshold"] = threshold
        t["prerequisite_checks"] = checks
        t["prerequisites_ok"] = prereq_ok
        t["passes"] = passes
        if passes:
            # Pivotal ballots: removing any one drops the coalition below half.
            pivotal = []
            for bid in t["ballot_ids"]:
                if t["count"] - 1 < threshold:
                    pivotal.append(bid)
            auth = build_authorization(round_cfg, p, t, threshold, pivotal, n)
            authorized.append(auth)

    return {
        "round_id": round_cfg["round_id"],
        "evaluated_at": now_iso(),
        "valid_ballot_count": n,
        "withdrawn_or_invalid": invalid_sigs,
        "majority_rule": round_cfg["majority_rule"],
        "majority_threshold": threshold,
        "threshold_basis": threshold_source,
        "tallies": [{k: v for k, v in t.items() if k != "trace"} | {"trace": t["trace"]} for t in tallies],
        "authorizations": authorized,
        "authorized_proposal_keys": [f"{a['proposal_id']}@{a['revision']}" for a in authorized],
    }


def build_authorization(
    round_cfg: dict[str, Any],
    package: dict[str, Any],
    tally: dict[str, Any],
    threshold: int,
    pivotal_ballot_ids: list[str],
    valid_ballot_count: int,
    *,
    authorization_id: str | None = None,
    issued_at: str | None = None,
    extra_basis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    approved_lines = [
        {
            "item_code": ln["item_code"],
            "role": ln["role"],
            "detail_id": ln["detail_id"],
            "detail_name": ln.get("detail_name"),
            "approved_quota": ln["amount_quota"],
            "unit": ln.get("unit"),
            "condition_tags": ln.get("condition_tags", []),
        }
        for ln in package["lines"]
    ]
    approved_total = sum(l["approved_quota"] for l in approved_lines)
    cap = round_cfg["budget_cap"]
    auth = {
        "authorization_id": authorization_id or f"AUTH-{round_cfg['round_id']}-{package['proposal_id']}@{package['revision']}",
        "round_id": round_cfg["round_id"],
        "proposal_id": package["proposal_id"],
        "proposal_no": package["proposal_id"],
        "revision": package["revision"],
        "title": package.get("title"),
        "issued_at": issued_at or now_iso(),
        "status": "authorized",
        "consent_basis": {
            "rule": "atomic whole-package strict majority; no cross-ballot item stitching",
            "valid_ballot_count": valid_ballot_count,
            "majority_threshold": threshold,
            "support_count": tally["count"],
            "support_ballot_ids": tally["ballot_ids"],
            "pivotal_ballot_ids": pivotal_ballot_ids,
        },
        "approved_lines": approved_lines,
        "approved_total": approved_total,
        "round_budget_cap": cap,
        "cap_headroom_not_assigned": cap - approved_total,
        "budget_discipline": (
            "approved quota is allocated per item line; the round cap headroom and "
            "any unspent line balance stay tied to their line and are NOT a "
            "reassignable change pot"
        ),
        "prerequisite_checks": tally.get("prerequisite_checks", []),
    }
    if extra_basis:
        auth["amendment_basis"] = extra_basis
    return auth


def authorization_for_proposal(
    evaluation: dict[str, Any], proposal_id: str, revision: str | None = None
) -> dict[str, Any] | None:
    candidates = evaluation["authorizations"]
    for a in candidates:
        if a["proposal_id"] == proposal_id and (revision is None or a["revision"] == revision):
            return a
    return None
