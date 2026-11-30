"""确认越洋会议的 venueCode / 日期格式，并试图拿到 2026-12-06 S1 的场次与跑马名单。"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
sys.path.insert(0, str(ROOT / "pipeline/_explore"))
from netguard import Guard  # noqa: E402
from qids import call  # noqa: E402


def show_meetings(tag: str, d) -> None:
    ms = (d.get("data") or {}).get("commonMeetings") if d else None
    if not isinstance(ms, list):
        print(f"  {tag}: commonMeetings={type(ms).__name__}")
        return
    print(f"  {tag}: {len(ms)} 场")
    for m in ms:
        races = m.get("races") or []
        cn = (m.get("country") or {}).get("namech") or ""
        print(f"    {m.get('date')} {m.get('venueCode'):>4} {m.get('status'):>9} "
              f"races={len(races):>2} {cn} id={m.get('id')}")
        for rc in races[:2]:
            print(f"        R{rc.get('no')} {str(rc.get('raceName_ch') or '')[:28]}")


def main() -> int:
    g = Guard(verbose=False)
    for vals, tag in (({"localSim": "SIM", "meetingsOnly": False}, "SIM"),
                      ({"localSim": "LOCAL", "meetingsOnly": False}, "LOCAL")):
        d, note = call(g, "getHomeBasicInfo", vals)
        print(f"== getHomeBasicInfo({tag}) -> {note}")
        show_meetings(tag, d)

    d, note = call(g, "SIM_getUpcomingHVSTMt",
                   {"venueCodes": ["ST", "HV", "S1", "S2"], "dates": ["2026-12-06"]})
    print(f"== SIM_getUpcomingHVSTMt(2026-12-06) -> {note}")
    show_meetings("HVSTM", d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
