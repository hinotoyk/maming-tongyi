"""从全部前端 chunk 里抽取 GraphQL 查询文本（按模板字符串整体切分，避免被内层引号截断）。

只读本地文件，不出网。
"""
from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
JS = ROOT / "cache/_probe_new/js"
OUT = ROOT / "cache/_probe_new/graphql_queries_all.json"

# 模板字符串：反引号包裹，允许转义
TPL = re.compile(r"`((?:[^`\\]|\\.)*)`", re.S)
HEAD = re.compile(r"^\s*(query|mutation)\s+([A-Za-z0-9_]+)", re.S)

found: dict[str, dict] = {}
truncated: list[str] = []

for p in sorted(JS.glob("*.js")):
    txt = p.read_text("utf-8", "ignore")
    for m in TPL.finditer(txt):
        body = m.group(1)
        h = HEAD.match(body)
        if not h:
            continue
        name = h.group(2)
        text = body.strip()
        # 记录是否含运行时插值（${...}），这类查询不能原样复用
        interp = "${" in text
        rec = {"name": name, "kind": h.group(1), "chunk": p.name,
               "interp": interp, "text": text}
        if name not in found or len(found[name]["text"]) < len(text):
            found[name] = rec
    # 单引号/双引号包裹的短查询（少见），仅在模板没抓到时兜底
    for m in re.finditer(r"[\"']\s*(query|mutation)\s+([A-Za-z0-9_]+)", txt):
        name = m.group(2)
        if name in found:
            continue
        seg = txt[m.start(1): m.start(1) + 12000]
        end = min([i for i in (seg.find('"', 1), seg.find("'", 1)) if i > 0] or [2000])
        found[name] = {"name": name, "kind": m.group(1), "chunk": p.name,
                       "interp": "${" in seg[:end], "text": seg[:end].strip()}

OUT.write_text(json.dumps(list(found.values()), ensure_ascii=False, indent=1), encoding="utf-8")
print(f"chunks={len(list(JS.glob('*.js')))} queries={len(found)} -> {OUT.relative_to(ROOT)}")
for n in sorted(found):
    r = found[n]
    flag = " [含插值]" if r["interp"] else ""
    print(f"  {n:32} {len(r['text']):>5}B{flag}")
