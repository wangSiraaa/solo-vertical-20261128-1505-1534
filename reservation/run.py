"""Run the whole exercise end-to-end and emit artifacts to ``out/``.

Usage:  python -m reservation.run [fixtures_dir] [out_dir]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .archive import encode_portable, plan_archive
from .decoder import Decoder
from .normalize import normalise
from .scenarios import late_dictionary_demo, raw_subscription_demo
from .wallet import Desk, DeviceCalendar, load_bookings


def main(argv: list[str]) -> int:
    fixtures = Path(argv[1]) if len(argv) > 1 else Path("fixtures")
    out = Path(argv[2]) if len(argv) > 2 else Path("out")
    out.mkdir(parents=True, exist_ok=True)

    decoder = Decoder.from_fixtures(
        fixtures / "index" / "stream.bin",
        fixtures / "index" / "locations.csv",
        fixtures / "index" / "dictionary.json",
    )
    normalised = normalise(decoder.decisions)

    offer = json.loads((fixtures / "wallet" / "archive_offer.json").read_text())
    normal_entitlement_count = len(normalised.entitlements)
    plan = plan_archive(decoder, offer, normal_entitlement_count)
    portable = encode_portable(decoder, offer, normalised)

    calendar = DeviceCalendar.load(fixtures / "wallet" / "slots.csv")
    bookings = load_bookings(fixtures / "wallet" / "bookings.json")
    desk = Desk(decoder, normalised, calendar, bookings)
    report = desk.run()

    artifacts = {
        "decoded": {
            "decisions": [d.as_dict() for d in decoder.decisions],
            "unresolved": [d.as_dict() for d in decoder.unresolved()],
        },
        "normalised": normalised.as_dict(),
        "archive": {"plan": plan.as_dict(), "portable_bundle": portable},
        "scenarios": {
            "late_dictionary": late_dictionary_demo(fixtures),
            "raw_subscription": raw_subscription_demo(fixtures, offer),
        },
        "desk": report.as_dict(),
    }
    (out / "result.json").write_text(json.dumps(artifacts, indent=2))
    print(f"wrote {out / 'result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
