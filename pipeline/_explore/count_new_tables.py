# -*- coding: utf-8 -*-
"""探索 · 数新增公告里的名单表张数（一张表 = 一场）。

复用 S1/S2/S3 的公开口径函数，不写任何正式产物：
  · S1 的 region()            —— 地区判定
  · S2 的 build_plan()        —— 同 race_uid 去重（留最新一条）
  · S2 的 find_attachments()  —— 附件识别（协议相对 + 撇号 + 白名单）
  · C.docx_tables_with_ctx / C.html_tables_with_ctx + C.parse_entry_rows
                              —— 与 S3 相同的「有 recs 才算名单表」判定

抓取落 cache/_probe/{id}/，不进 cache/docs，不碰 manifest。
用法：python pipeline/_explore/count_new_tables.py
产物：cache/_new_tables_probe.json
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))

import common as C  # noqa: E402
import s1_classify as S1  # noqa: E402
import s2_fetch_docs as S2  # noqa: E402
import s3_parse as S3  # noqa: E402
from netguard import Guard, RiskControlStop  # noqa: E402

CACHE = ROOT / "cache"
PROBE = CACHE / "_new_entries_probe.json"
OUT = CACHE / "_new_tables_probe.json"
PROBE_DIR = CACHE / "_probe_new"


def count_tables(html: str, attach: pathlib.Path | None, kind: str) -> tuple[list[dict], int]:
    if attach is not None:
        blocks = C.docx_tables_with_ctx(attach)
    else:
        blocks = C.html_tables_with_ctx(html)
    named = []
    for i, (ctx, table) in enumerate(blocks):
        info, recs = C.parse_entry_rows(table, ctx)
        if recs:
            named.append({
                "index": i,
                "info": S3.clean_info(info),
                "rows": len(recs),
                "horses": [r.get("name_zh") or r.get("name_en") or "?" for r in recs[:3]],
            })
    return named, len(blocks)


def main() -> int:
    rows = json.loads(PROBE.read_text(encoding="utf-8"))
    ents = [r for r in rows if r["is_entries"]]

    for r in ents:
        r["region"] = S1.region(r["title"])
    plan, dups = S2.build_plan(ents)

    print(f"新增名单类公告 {len(ents)} 篇 → 按 race_uid 去重后 {len(plan)} 个赛事/赛马日\n")
    for d in dups:
        print(f"  [覆盖] {d['announce_date']}  {d['title'][:46]}  ({d['reason']})")
    print()

    g = Guard(verbose=False)
    report = []
    total_tables = 0
    total_rows = 0
    for p in sorted(plan, key=lambda x: x["announce_date"], reverse=True):
        uid, url = p["race_uid"], p["url"]
        d = PROBE_DIR / str(dict((r["url"], r["id"]) for r in ents)[url])
        d.mkdir(parents=True, exist_ok=True)

        r = g.get(url, timeout=60)
        if not r.ok:
            print(f"[FAIL] {uid} 正文 {r.outcome}/{r.status}")
            report.append({"uid": uid, "title": p["title"], "error": r.outcome})
            continue
        html = r.text
        (d / "article.html").write_text(html, encoding="utf-8")

        found, skipped = S2.find_attachments(html, url)
        attach = None
        kind = "inline"
        if found:
            a = found[0]
            dest = d / ("attach." + a["ext"])
            dr = g.download(a["url"], dest)
            if dr.ok:
                head = dest.read_bytes()[:8]
                k = C.sniff_attach_kind(head)
                if k == "doc":
                    conv = S3.convert_doc(dest, S3.find_soffice(None))
                    if conv is None:
                        print(f"[WARN] {uid} .doc 无法转换（缺 LibreOffice/Word）")
                    else:
                        dest, k = conv, "docx"
                if k in ("docx", "doc"):
                    attach, kind = dest, k
            else:
                print(f"[WARN] {uid} 附件下载失败 {dr.outcome}/{dr.status}")

        named, nblocks = count_tables(html, attach, kind)
        total_tables += len(named)
        total_rows += sum(t["rows"] for t in named)
        print(f"[{kind:6}] {uid}")
        print(f"         标题 {p['title'][:60]}")
        print(f"         总表 {nblocks}，名单表 {len(named)}")
        for t in named:
            print(f"           #{t['index']} {t['rows']:>3} 行  {t['info'][:52]}")
        report.append({
            "uid": uid, "title": p["title"], "kind": kind,
            "tables_total": nblocks, "tables_named": len(named),
            "entries": sum(t["rows"] for t in named), "detail": named,
        })

    print("\n" + "=" * 60)
    print(f"合计：名单表 {total_tables} 张，赛事行 {total_rows} 行，覆盖 {len(report)} 个公告")
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"明细已写 {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RiskControlStop as e:
        print(e, file=sys.stderr)
        sys.exit(2)
