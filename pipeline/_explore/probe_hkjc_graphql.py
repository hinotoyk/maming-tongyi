# -*- coding: utf-8 -*-
"""探索 · HKJC GraphQL：先探 schema，再找排位表查询。

出网走 netguard.Guard.post()（新增），与 GET 共用限速/风控/流水。
产物：cache/_probe_new/graphql_schema.json
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))

from netguard import Guard, RiskControlStop  # noqa: E402

URL = "https://info.cld.hkjc.com/graphql/base/"
OUT = ROOT / "cache" / "_probe_new" / "graphql_schema.json"

Q = "{__schema{queryType{fields{name args{name type{name kind ofType{name}}}}}}}"


def main() -> int:
    g = Guard(verbose=True)
    r = g.post(URL, json_body={"query": Q}, timeout=60)
    print(f"\nstatus={r.status} outcome={r.outcome} signal={r.signal} bytes={len(r.body)}")
    if not r.ok:
        print(r.text[:400])
        return 1
    data = json.loads(r.text)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    if "errors" in data:
        print("errors:", json.dumps(data["errors"], ensure_ascii=False)[:400])
    fields = (((data.get("data") or {}).get("__schema") or {}).get("queryType") or {}).get("fields") or []
    print(f"\nquery 字段 {len(fields)} 个：")
    for f in fields:
        args = ",".join(a["name"] for a in (f.get("args") or []))
        print(f"  {f['name']}({args})")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RiskControlStop as e:
        print(e, file=sys.stderr)
        sys.exit(2)
