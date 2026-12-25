#!/usr/bin/env python3
"""S4b · 旧 59 匹误配马：按 COMPARE.csv 锁定的新 jbis_id 补抓 JBIS 基本情報

输出 `cache/recheck59_exact/profile/{uid}.json`（gitignore，断点续跑）。
只走 `netguard.Guard.get()`，10s 地板，单线程串行；撞风控即停机保存进度。
"""
from __future__ import annotations

import csv
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import jbis
from netguard import Guard, RiskControlStop

ROOT = C.ROOT
OUT = C.CACHE / "recheck59_exact" / "profile"
COMPARE = C.CACHE / "recheck59_exact" / "COMPARE.csv"


def atomic_write(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    C.write_json(tmp, obj, indent=0)
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(COMPARE.open(encoding="utf-8-sig")))
    todo = []
    for r in rows:
        if r.get("status") != "已锁定" or not r.get("new_jbis_id"):
            continue
        p = OUT / f"{r['uid']}.json"
        if p.exists():
            try:
                d = C.read_json(p)
                if isinstance(d, dict) and d.get("status") == "ok":
                    continue
            except Exception:
                pass
        todo.append(r)
    print(f"基本情報待补 {len(todo)} / {len(rows)} 匹，地板 10s", flush=True)
    if not todo:
        return 0

    g = Guard()
    stopped = False
    for i, r in enumerate(todo, 1):
        uid, jid = r["uid"], r["new_jbis_id"]
        rec = {"uid": uid, "jbis_id": jid, "en": r.get("en") or "",
               "fetched_at": C.now_iso()}
        try:
            pr = jbis.profile(g, jid)
            rec.update(pr)
            rec["fetched_at"] = C.now_iso()
            atomic_write(OUT / f"{uid}.json", rec)
        except RiskControlStop as e:
            print(str(e), file=sys.stderr, flush=True)
            stopped = True
            break
        if i % 5 == 0 or i == len(todo):
            print(f"  … {i}/{len(todo)}（{uid} {rec.get('status')} "
                  f"{rec.get('name_jp')} {rec.get('birth_date')} {rec.get('sex_jp')} {rec.get('color')}）",
                  flush=True)
    if stopped:
        print("风控停机，进度已保存；冷却后重跑同一命令续跑。", flush=True)
        return 2
    print("完成", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
