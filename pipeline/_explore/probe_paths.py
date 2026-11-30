"""暴力试 CMS 内容路径前缀，找出站点根（Sitecore 常见 site collection/site 双段）。"""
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
  children{ name displayName hasChildren }
} }"""

CANDS = [
    "/sitecore/content/Sites/JCRW/Home",
    "/sitecore/content/JCRW/JCRW",
    "/sitecore/content/JCRW/JCRW/Home",
    "/sitecore/content/Sites/JCRW/Meetings",
    "/sitecore/content/Sites/Common",
    "/sitecore/content/Sites",
    "/sitecore/content/JCRW",
    "/sitecore/media library",
]


def main() -> int:
    g = Guard(verbose=False)
    for p in CANDS:
        for lang in ("zh-HK", "en"):
            got = None
            for i in range(3):
                r = g.post(BASE, json_body={"query": Q, "variables": {"p": p, "l": lang}},
                           headers=HDR, timeout=60)
                if r.outcome != "net":
                    break
                time.sleep(4 * (i + 1))
            try:
                d = json.loads(r.text)
            except Exception:
                print(f"{p:42} {lang:6} {r.status} {r.text[:80]!r}")
                continue
            if d.get("errors"):
                print(f"{p:42} {lang:6} ERR {json.dumps(d['errors'], ensure_ascii=False)[:110]}")
                break
            it = (d.get("data") or {}).get("item")
            if it:
                kids = ",".join(c["name"] for c in (it.get("children") or []) if c)[:90]
                print(f"{p:42} {lang:6} OK  {it.get('name')} / {it.get('template',{}) and it['template'].get('name')}"
                      f" hasChildren={it.get('hasChildren')} -> {kids}")
                got = True
            else:
                print(f"{p:42} {lang:6} null")
            if got:
                break
        time.sleep(1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
