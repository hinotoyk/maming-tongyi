"""越洋（S1/S2）排位表查询探测。

目的：找出「哪条 GraphQL 查询 + 哪组变量」能拿到 2026-12-06 S1 的出赛马匹表。
所有请求走 netguard.Guard.post()，与正式管线同一套限速与流水。
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))

from netguard import Guard  # noqa: E402

QS = {q["name"]: q["text"] for q in
      json.loads((ROOT / "cache/_probe_new/graphql_queries.json").read_text(encoding="utf-8"))}

U = "https://info.cld.hkjc.com/graphql/base/"
H = {"Origin": "https://racing.hkjc.com",
     "Referer": "https://racing.hkjc.com/zh-hk/overseas/entries?RaceDate=20261206&Racecourse=S1&RaceNo=1"}


def call(g: Guard, name: str, variables: dict, tag: str = "") -> dict | None:
    r = g.post(U, json_body={"query": QS[name], "variables": variables}, headers=H, timeout=60)
    raw = r.text
    try:
        d = json.loads(raw)
    except Exception:
        print(f"  {name:26} {tag:16} {r.status} 非JSON {len(r.body)}B {raw[:120]!r}")
        return None
    err = d.get("errors")
    data = d.get("data") or {}
    root = next(iter(data.values()), None) if data else None
    n = len(root) if isinstance(root, list) else ("null" if root is None else "obj")
    flag = "ERR" if err else "ok "
    print(f"  {name:26} {tag:16} {flag} {r.status} n={n} {len(r.body)}B")
    if err:
        print("      err:", json.dumps(err, ensure_ascii=False)[:200])
    return d


def main() -> int:
    g = Guard(verbose=True)
    print("=== 1. SimulcastRaceInfo（越洋单场马匹）===")
    for date in ("2026-12-06", "20261206"):
        for ven in ("S1", "S2"):
            call(g, "SimulcastRaceInfo",
                 {"ids": None, "raceNumber": "1", "meetingDate": date, "venCode": ven},
                 f"{date} {ven} R1")

    print("\n=== 2. MeetingCountryHorseStatus（会议国别马匹状态）===")
    for date in ("2026-12-06",):
        for ven in ("S1", "ST"):
            call(g, "MeetingCountryHorseStatus", {"date": date, "venueCode": ven}, f"{date} {ven}")

    print("\n=== 3. RaceMeetingProfile 重新对照（含本地）===")
    for date, ven in (("2026-12-06", "S1"), ("2026-12-02", "HV"), ("2026-12-06", "ST")):
        d = call(g, "RaceMeetingProfile", {"date": date, "venueCode": ven}, f"{date} {ven}")
        if d:
            p = (d.get("data") or {}).get("raceMeetingProfile")
            if isinstance(p, list) and p:
                m = p[0]
                print(f"      venue={m.get('venueCode')} status={m.get('status')} races={len(m.get('races') or [])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
