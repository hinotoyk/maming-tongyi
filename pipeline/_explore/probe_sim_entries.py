"""读取指定越洋赛马日的排位表（CMS Entries 节点）。"""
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

Q_NODE = """query($p:String!,$l:String!){ item(path:$p, language:$l){
  name displayName hasChildren template{name}
  field(name:"meetingDate"){ value }
  children{ name displayName hasChildren template{name} }
} }"""

Q_ENTRIES = """query($p:String!,$l:String!){
  item(path:$p, language:$l){
    name displayName template{name}
    kids: children {
      name displayName template{name} hasChildren
      ... on Entries { entries { value } }
    }
  }
}"""


def post(g: Guard, q: str, p: str, lang: str = "zh-HK", quiet: bool = True):
    for i in range(4):
        r = g.post(BASE, json_body={"query": q, "variables": {"p": p, "l": lang}},
                   headers=HDR, timeout=60)
        if r.outcome != "net":
            break
        time.sleep(4 * (i + 1))
    try:
        d = json.loads(r.text)
    except Exception:
        print(f"  ! {p}: {r.status} {r.text[:120]!r}")
        return None
    if d.get("errors") and not quiet:
        print("  err:", json.dumps(d["errors"], ensure_ascii=False)[:200])
    return (d.get("data") or {}).get("item")


def main() -> int:
    g = Guard(verbose=False)
    meeting = sys.argv[1] if len(sys.argv) > 1 else "20261206_1"
    root = f"/sitecore/content/Sites/JCRW/Meetings/Simulcast/26_27/{meeting}"
    it = post(g, Q_NODE, root, quiet=False)
    if not it:
        print(f"{root} -> null")
        return 1
    print(f"[{it['name']}] {it.get('displayName')} tpl={(it.get('template') or {}).get('name')} "
          f"date={(it.get('field') or {}).get('value')}")
    races = [c for c in (it.get("children") or []) if c]
    print(f"子节点 {len(races)}：")
    for c in races:
        print(f"  - {c['name']:24} {(c.get('template') or {}).get('name'):14} {c.get('displayName')}")

    for rc in races:
        tpl = (rc.get("template") or {}).get("name")
        if tpl != "Race":
            continue
        rpath = root + "/" + rc["name"]
        node = post(g, Q_ENTRIES, rpath)
        if not node:
            continue
        kids = [k for k in (node.get("kids") or []) if k]
        ent = next((k for k in kids if (k.get("template") or {}).get("name") == "Entries"), None)
        print(f"\n== {rc['name']} ({rc.get('displayName')}) 子节点: "
              f"{[((k.get('template') or {}).get('name'), k['name']) for k in kids]}")
        if ent:
            val = (ent.get("entries") or {}).get("value")
            print(f"   entries 类型={type(val).__name__} 长度={len(str(val or ''))}")
            print(f"   前 600 字: {str(val)[:600]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
