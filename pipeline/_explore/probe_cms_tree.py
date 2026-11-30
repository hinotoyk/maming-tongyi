"""逐层遍历 CMS 内容树，定位越洋（Simulcast）赛事的排位表节点。"""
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


def q(g: Guard, path: str, depth: int = 1):
    fields = "name\n displayName\n hasChildren"
    if depth:
        fields += "\n children { name\n displayName\n hasChildren }"
    query = ('query($p:String!){ item(path:$p, language:"zh-HK"){ %s } }' % fields)
    for i in range(4):
        r = g.post(BASE, json_body={"query": query, "variables": {"p": path}}, headers=HDR, timeout=60)
        if r.outcome != "net":
            break
        time.sleep(4 * (i + 1))
    try:
        return json.loads(r.text).get("data", {}).get("item")
    except Exception:
        print(f"  {path}: {r.status} {r.text[:120]!r}")
        return None


def walk(g: Guard, path: str, level: int = 0, max_level: int = 2) -> None:
    it = q(g, path)
    pad = "  " * level
    if not it:
        print(f"{pad}{path} -> null")
        return
    kids = [c for c in (it.get("children") or []) if c]
    print(f"{pad}{path.split('/')[-1] or '/'} (children={len(kids)})")
    print(f"{pad}   " + ", ".join(f"{c['name']}[{'d' if c['hasChildren'] else '-'}]" for c in kids[:24]))
    if level >= max_level:
        return
    for c in kids[:8]:
        if c["hasChildren"]:
            walk(g, path.rstrip("/") + "/" + c["name"], level + 1, max_level)


def main() -> int:
    g = Guard(verbose=False)
    for p in ("/sitecore/content", "/sitecore/content/Sites", "/sitecore/content/JCRW"):
        walk(g, p, max_level=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
