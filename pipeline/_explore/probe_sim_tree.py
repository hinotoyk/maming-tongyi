"""沿 CMS 内容树从 Meetings/Simulcast 下探，定位 2026-12-06 越洋赛马日与排位表节点。"""
from __future__ import annotations

import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
from netguard import Guard  # noqa: E402

KEY = "%7bCF83F525-0B06-44FE-B643-3258BCDA089A%7d"
BASE = f"https://consvc.hkjc.com/content-api/JCRW/api/graph?sc_apikey={KEY}"
HDR = {"Origin": "https://racing.hkjc.com", "Referer": "https://racing.hkjc.com/"}
Q = """query($p:String!,$l:String!){ item(path:$p, language:$l){
  name displayName hasChildren template{name}
  children{ name displayName hasChildren template{name} }
} }"""


def get(g: Guard, path: str, lang: str = "zh-HK"):
    for i in range(3):
        r = g.post(BASE, json_body={"query": Q, "variables": {"p": path, "l": lang}},
                   headers=HDR, timeout=60)
        if r.outcome != "net":
            break
        time.sleep(4 * (i + 1))
    try:
        return json.loads(r.text).get("data", {}).get("item")
    except Exception:
        print(f"  ! {path}: {r.status} {r.text[:100]!r}")
        return None


def show(path: str, it) -> list[dict]:
    if not it:
        print(f"{path} -> null")
        return []
    kids = [c for c in (it.get("children") or []) if c]
    tpl = (it.get("template") or {}).get("name")
    print(f"\n[{it.get('name')}] tpl={tpl} kids={len(kids)}  {path}")
    for c in kids:
        print(f"   - {c['name']:26} tpl={(c.get('template') or {}).get('name')}")
    return kids


def main() -> int:
    g = Guard(verbose=False)
    base = "/sitecore/content/Sites/JCRW/Meetings/Simulcast"
    it = get(g, base)
    kids = show(base, it)
    # 只下探名字像年份/月份的分支
    for c in kids:
        if c["name"].isdigit() and len(c["name"]) == 4:
            p2 = base + "/" + c["name"]
            kids2 = show(p2, get(g, p2))
            for c2 in kids2[:3]:
                p3 = p2 + "/" + c2["name"]
                kids3 = show(p3, get(g, p3))
                for c3 in kids3[:2]:
                    p4 = p3 + "/" + c3["name"]
                    show(p4, get(g, p4))
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
