"""探测 CMS（Sitecore content-api）是否可用，以及越洋内容树的路径。"""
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
TRIVIAL = 'query { item(path:"/sitecore/content/Sites/JCRW", language:"zh-HK") { name } }'


def run(g: Guard, tag: str, method: str, url: str, body=None):
    for i in range(4):
        if method == "POST":
            r = g.post(url, json_body=body, headers={"Origin": "https://racing.hkjc.com",
                                                     "Referer": "https://racing.hkjc.com/"},
                       timeout=60)
        else:
            r = g.get(url, timeout=60)
        if r.outcome != "net":
            break
        time.sleep(4 * (i + 1))
    print(f"  {tag:34} {method:4} {r.status:>3} {r.outcome:11} {len(r.body):>7}B  {r.text[:140]!r}")
    return r


def main() -> int:
    g = Guard(verbose=False)
    print("== GET ==")
    run(g, "base?query=trivial", "GET", BASE + "&query=" + TRIVIAL)
    print("== POST JSON ==")
    run(g, "base", "POST", BASE, {"query": TRIVIAL})
    run(g, "base(无 apikey)", "POST",
        "https://consvc.hkjc.com/content-api/JCRW/api/graph", {"query": TRIVIAL})
    run(g, "sitecore edge", "POST", "https://consvc.hkjc.com/sitecore/api/graph/edge",
        {"query": TRIVIAL})
    run(g, "racing.hkjc edge", "POST", "https://racing.hkjc.com/sitecore/api/graph/edge",
        {"query": TRIVIAL})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
