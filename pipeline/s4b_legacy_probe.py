#!/usr/bin/env python3
"""S4b · 325 匹日本历史马 JBIS 血统「双向检索」只读探测

风险背景：JBIS 用英文名检索时可能命中同名外国马（Snow Fall 曾被抓成美国那匹），
或命中与种子不同的另一匹马。本脚本不自动挑一条、不写真源，只把全部候选与判定依据
交给用户裁定。

对每匹马做：
  1. 用 original（日文原名）检索 JBIS 検索結果 → 真值锚点 ja_hits
  2. 用 en（英文名）检索 JBIS 検索結果 → 复现「重名」路径，保留全部 en_hits
  3. 对两次检索的全部候选 jbis_id 并集，逐个抓 /horse/{id}/pedigree/（**不抓基本情報页**）
  4. 逐匹原子写 cache/legacy_probe/{uid}.json，已有且 status=done 则跳过

所有出网请求只走 netguard.Guard.get()，单线程、串行、不调速、不改 POLICIES；
撞上 RiskControlStop 立即保存进度并停机（不冷却重试）。

另外做一件纯离线的事（0 请求）：把 cache/jbis.csv 与 data/horses/jp.jsonl、
cache/pedigree/{jbis_id}.json 交叉比对，输出 59 匹英文名不一致清单
cache/legacy_probe/name_mismatch_59.csv。

用法
  python pipeline/s4b_legacy_probe.py              # 探测（断点续跑）
  python pipeline/s4b_legacy_probe.py --offline    # 只做离线比对 + 生成报告
  python pipeline/s4b_legacy_probe.py --append-report  # netguard report 后刷新 REPORT.md
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import jbis
from netguard import Guard, RiskControlStop

ROOT = C.ROOT
SEED = C.DATA_SRC / "legacy-horse-seed.csv"
OUT = C.CACHE / "legacy_probe"
MISMATCH_CSV = OUT / "name_mismatch_59.csv"
REPORT_MD = OUT / "REPORT.md"
SUMMARY_JSON = OUT / "summary.json"
NETGUARD_REPORT = C.CACHE / "http" / "ratelimit-report.md"
NETGUARD_STATE = C.CACHE / "http" / "state.json"
COUNTRY_SUFFIX = re.compile(r"\s*\([A-Z]{2,3}\)\s*$")

MISMATCH_FIELDS = ["uid", "en", "hk", "orig", "jbis_id", "name_jp", "name_en", "birth_year"]


def norm_en(s: str | None) -> str:
    """去国家后缀 + 折撇号 + 大小写/空白/点号连字符归一（仅用于提示，不改数据）。"""
    s = COUNTRY_SUFFIX.sub("", s or "").strip()
    s = C.fold_name(s).casefold()
    s = re.sub(r"[.\-]", "", s)
    return re.sub(r"\s+", "", s)


def atomic_write_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    C.write_json(tmp, obj, indent=0)
    os.replace(tmp, path)


def load_done() -> dict[str, dict]:
    out = {}
    if not OUT.exists():
        return out
    for p in sorted(OUT.glob("*.json")):
        if p.name in ("summary.json",):
            continue
        try:
            d = C.read_json(p)
        except Exception:
            continue
        if isinstance(d, dict) and d.get("uid"):
            out[d["uid"]] = d
    return out


def write_offline_mismatch() -> list[dict]:
    """纯离线：cache/jbis.csv × data/horses/jp.jsonl × cache/pedigree/{jbis_id}.json。"""
    horses = {}
    for line in (ROOT / "data" / "horses" / "jp.jsonl").open("r", encoding="utf-8"):
        o = json.loads(line)
        horses[o["uid"]] = o
    peds = {}
    for p in (C.CACHE / "pedigree").glob("*.json"):
        d = C.read_json(p)
        if isinstance(d, dict) and d.get("jbis_id"):
            peds[d["jbis_id"]] = d
    rows = []
    for r in C.read_csv(C.JBIS_CSV):
        uid, jid = r["horse_uid"], r["jbis_id"]
        h, p = horses.get(uid), peds.get(jid)
        if not h or not p:
            continue
        en_sys = (h.get("names") or {}).get("en") or ""
        name_en = p.get("name_en") or ""
        if norm_en(name_en) != norm_en(en_sys):
            rows.append({
                "uid": uid,
                "en": en_sys,
                "hk": (h.get("names") or {}).get("hk") or "",
                "orig": (h.get("names") or {}).get("original") or "",
                "jbis_id": jid,
                "name_jp": p.get("name_jp") or "",
                "name_en": name_en,
                "birth_year": r.get("birth_year") or "",
            })
    C.write_csv(MISMATCH_CSV, rows, MISMATCH_FIELDS)
    return rows


def search_all(g: Guard, kw: str) -> tuple[str, list[dict]]:
    """返回 (status, 全部候选)；只走 Guard.get()。"""
    if not kw:
        return "empty-query", []
    url = jbis.SEARCH_URL.format(kw=quote(kw))
    r = g.get(url, accept_language="ja")
    if not r.ok:
        return f"fetch-{r.outcome}", []
    hits = jbis.parse_search(r.text)
    return ("ok" if hits else "no-match"), hits


def judge(seed: dict, ja_hits: list[dict], en_hits: list[dict],
          ja_status: str, en_status: str, candidates: list[dict]) -> dict:
    ja_ids = [h["jbis_id"] for h in ja_hits]
    en_ids = [h["jbis_id"] for h in en_hits]
    ja_set, en_set = set(ja_ids), set(en_ids)
    union = list(dict.fromkeys(ja_ids + en_ids))
    seed_en = seed.get("en") or ""
    seed_orig = seed.get("original") or ""
    try:
        seed_year = int(seed.get("birth_year") or 0) or None
    except ValueError:
        seed_year = None

    reasons: list[str] = []
    sets_equal = bool(ja_set) and bool(en_set) and ja_set == en_set
    if ja_status != "ok" or en_status != "ok":
        reasons.append(f"检索失败(日:{ja_status}/英:{en_status})")
    if not sets_equal:
        reasons.append("两检索不一致" if ja_set and en_set else "检索无结果")
    multi = len(ja_hits) > 1 or len(en_hits) > 1 or len(union) > 1
    if multi:
        reasons.append(f"多候选(日{len(ja_hits)}/英{len(en_hits)}/并{len(union)})")

    name_bad = year_bad = jp_bad = ped_bad = False
    for c in candidates:
        c["en_name_match"] = None
        c["name_jp_match"] = None
        c["birth_year_diff"] = None
        c["candidate_hints"] = []
        if c["fetch_status"] != "ok":
            ped_bad = True
            c["candidate_hints"].append(f"血统抓取失败:{c['fetch_status']}")
        # 名字：优先血统页 name_en，缺省看检索页 jp
        ne = c.get("name_en") or ""
        if ne:
            c["en_name_match"] = norm_en(ne) == norm_en(seed_en)
            if not c["en_name_match"]:
                name_bad = True
                c["candidate_hints"].append("英文名不符")
        nj = c.get("name_jp") or c.get("search_jp") or ""
        if nj:
            c["name_jp_match"] = nj == seed_orig
            if not c["name_jp_match"]:
                jp_bad = True
                c["candidate_hints"].append("日文名不符")
        by = c.get("birth_year")
        if by is not None and seed_year is not None:
            c["birth_year_diff"] = int(by) - seed_year
            if c["birth_year_diff"] != 0:
                year_bad = True
                c["candidate_hints"].append(f"生年差{c['birth_year_diff']:+d}")
        elif by is None:
            c["candidate_hints"].append("生年未知")
        where = ("日+英" if c["in_ja"] and c["in_en"] else "仅日" if c["in_ja"] else "仅英")
        c["candidate_hints"].insert(0, where)
    if name_bad:
        reasons.append("英文名对不上")
    if year_bad:
        reasons.append("生年对不上")
    if jp_bad:
        reasons.append("日文名对不上")
    if ped_bad:
        reasons.append("血统页抓取失败")

    return {
        "ja_id_set": ja_ids,
        "en_id_set": en_ids,
        "union_id_set": union,
        "flags": {
            "sets_equal": sets_equal,
            "ja_unique": len(ja_hits) == 1,
            "en_unique": len(en_hits) == 1,
            "union_unique": len(union) == 1,
            "multi_candidate": multi,
            "name_mismatch": name_bad,
            "year_mismatch": year_bad,
            "jp_name_mismatch": jp_bad,
            "pedigree_failed": ped_bad,
            "reasons": reasons,
        },
        "needs_review": bool(reasons),
    }


def probe_one(g: Guard, seed: dict) -> dict:
    uid = seed["uid"]
    rec = {
        "uid": uid, "en": seed.get("en") or "", "original": seed.get("original") or "",
        "hk": seed.get("hk") or "", "sc": seed.get("sc") or "",
        "birth_year": seed.get("birth_year") or "", "sex": seed.get("sex") or "",
        "country": seed.get("country") or "", "status": "interrupted",
        "ja_query": seed.get("original") or "", "en_query": seed.get("en") or "",
        "ja_search_status": "", "en_search_status": "",
        "ja_hits": [], "en_hits": [], "candidates": [],
        "ja_id_set": [], "en_id_set": [], "union_id_set": [],
        "flags": {}, "needs_review": True, "fetched_at": C.now_iso(),
    }

    def save() -> None:
        rec["fetched_at"] = C.now_iso()
        atomic_write_json(OUT / f"{uid}.json", rec)

    try:
        ja_status, ja_hits = search_all(g, seed.get("original") or "")
        rec["ja_search_status"], rec["ja_hits"] = ja_status, ja_hits
        en_status, en_hits = search_all(g, seed.get("en") or "")
        rec["en_search_status"], rec["en_hits"] = en_status, en_hits

        by_id: dict[str, dict] = {}
        for side, hits in (("ja", ja_hits), ("en", en_hits)):
            for h in hits:
                c = by_id.setdefault(h["jbis_id"], {
                    "jbis_id": h["jbis_id"], "name_jp": "", "name_en": "", "fno": "",
                    "cross": "", "sire": "", "dam": "", "siresire": "", "damsire": "",
                    "tree": {}, "fetch_status": "not-attempted",
                    "birth_year": h.get("birth_year"), "search_jp": h.get("jp") or "",
                    "in_ja": False, "in_en": False, "trainer_jp": "",
                    "search_sire": h.get("sire") or "", "search_dam": h.get("dam") or "",
                })
                c["in_ja" if side == "ja" else "in_en"] = True
                if c.get("birth_year") is None:
                    c["birth_year"] = h.get("birth_year")
                if not c.get("trainer_jp") and h.get("trainer_jp"):
                    c["trainer_jp"] = h["trainer_jp"]
                if not c.get("search_jp") and h.get("jp"):
                    c["search_jp"] = h["jp"]

        union = list(by_id)
        for jid in union:
            c = by_id[jid]
            p = jbis.pedigree(g, jid)
            c["fetch_status"] = p.get("status", "unknown")
            if p.get("status") == "ok":
                for k in ("name_jp", "name_en", "fno", "cross", "sire", "dam",
                          "siresire", "damsire", "tree"):
                    c[k] = p.get(k) or ({} if k == "tree" else "")
            # 每抓完一个候选就落一次盘，风控突停也能保住已抓结果
            rec["candidates"] = list(by_id.values())
            save()

        rec.update(judge(seed, ja_hits, en_hits, ja_status, en_status, list(by_id.values())))
        rec["status"] = "done"
        save()
    except RiskControlStop:
        rec.update(judge(seed, rec["ja_hits"], rec["en_hits"],
                         rec["ja_search_status"] or "not-run",
                         rec["en_search_status"] or "not-run", rec["candidates"]))
        rec["status"] = "interrupted"
        save()
        raise
    return rec


def esc(s) -> str:
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


def build_report(append_netguard: bool = False, mismatch_count: int | None = None) -> dict:
    seed = [s for s in C.read_csv(SEED) if (s.get("origin") or "").upper() == "JPN"]
    done = load_done()
    total = len(seed)
    finished = [d for d in done.values() if d.get("status") == "done"]
    interrupted = [d for d in done.values() if d.get("status") != "done"]
    nr = [d for d in finished if d.get("needs_review")]
    eq = [d for d in finished if (d.get("flags") or {}).get("sets_equal")]
    multi = [d for d in finished if (d.get("flags") or {}).get("multi_candidate")]
    cands = [c for d in finished for c in d.get("candidates", [])]
    ped_ok = [c for c in cands if c.get("fetch_status") == "ok"]
    ped_fail = [c for c in cands if c.get("fetch_status") not in ("ok", "not-attempted")]
    fail_search = [d for d in finished
                   if d.get("ja_search_status") != "ok" or d.get("en_search_status") != "ok"]
    search_req = sum(1 for d in done.values() if d.get("ja_search_status")) + \
                 sum(1 for d in done.values() if d.get("en_search_status"))
    ped_req = sum(1 for d in done.values() for c in d.get("candidates", [])
                  if c.get("fetch_status") not in ("not-attempted", ""))

    if mismatch_count is None:
        mismatch_count = 59 if MISMATCH_CSV.exists() else 0
        if MISMATCH_CSV.exists():
            mismatch_count = sum(1 for _ in MISMATCH_CSV.open("r", encoding="utf-8")) - 1

    summary = {
        "total": total,
        "done": len(finished),
        "interrupted": len(interrupted),
        "unstarted": total - len(done),
        "bidirectional_equal": len(eq),
        "needs_review": len(nr),
        "multi_candidate": len(multi),
        "candidate_total": len(cands),
        "pedigree_requests": ped_req,
        "pedigree_pages_fetched": len(ped_ok),
        "pedigree_failed": len(ped_fail),
        "search_requests": search_req,
        "failed_searches": len(fail_search),
        "offline_name_mismatch": mismatch_count,
        "risk_control_stop": bool(interrupted),
        "generated_at": C.now_iso(),
    }

    lines = [
        "# 325 匹日本历史马 · JBIS 双向检索探测报告",
        "",
        f"生成时间 {summary['generated_at']}　数据源 `data-src/legacy-horse-seed.csv`",
        "",
        "## 口径（只读探测，不自动入库）",
        "",
        "- 每匹先用 `original`（日文原名）检索 JBIS 検索結果作真值锚点，再用 `en`（英文名）检索复现重名路径，保留**全部候选**。",
        "- 对两次检索的 `jbis_id` 并集逐个抓 `/horse/{id}/pedigree/`，**不抓基本情報页**。",
        "- 所有请求经 `netguard.Guard.get()` 单线程串行，10.0s 地板，`accept_language=ja`；不调速、不换 UA/IP。",
        "- `needs_review` 只是自动提示（两检索不一致 / 任一检索多候选 / 名字或生年对不上 / 抓取失败），**不是结论**；全部候选留给用户裁定。",
        "- 英文名归一提示：去 `(JPN)` 等国家后缀 + `C.fold_name` + 大小写/空白/点号连字符归一。",
        "",
        "## 统计",
        "",
        "| 指标 | 数值 |",
        "| --- | ---: |",
    ]
    for k, v in summary.items():
        if k in ("generated_at", "risk_control_stop"):
            continue
        lines.append(f"| {k} | {v} |")
    lines += [
        f"| risk_control_stop | {'是' if summary['risk_control_stop'] else '否'} |",
        "",
        f"离线比对：`cache/jbis.csv`(4,041) × `data/horses/jp.jsonl` × `cache/pedigree/{{jbis_id}}.json` → "
        f"**{mismatch_count}** 匹 JBIS `name_en` 去国家后缀归一后 != 系统 `names.en`，见 `name_mismatch_59.csv`。",
        "",
    ]
    if summary["unstarted"] or interrupted:
        lines += [
            f"> 未完成：{summary['unstarted']} 匹未开始，{len(interrupted)} 匹中断"
            + (f"（{', '.join(d['uid'] for d in interrupted[:10])}）" if interrupted else "")
            + "；重跑同一命令即可断点续跑。",
            "",
        ]

    lines += [
        "## needs_review 候选对照表",
        "",
        "| uid | 种子名(en / original) | 生年 | jbis_id | name_jp | name_en | 生年 | 父 | 母 | fno | 判定提示 |",
        "| --- | --- | ---: | --- | --- | --- | ---: | --- | --- | --- | --- |",
    ]
    for d in sorted(nr, key=lambda x: x["uid"]):
        seed_name = f"{esc(d.get('en'))} / {esc(d.get('original'))}"
        cands_d = d.get("candidates") or []
        if not cands_d:
            lines.append(f"| {esc(d['uid'])} | {seed_name} | {esc(d.get('birth_year'))} "
                         f"| — | — | — | — | — | — | — | "
                         f"{esc('; '.join((d.get('flags') or {}).get('reasons', [])))} |")
        for c in cands_d:
            hints = "; ".join((d.get("flags") or {}).get("reasons", []) + (c.get("candidate_hints") or []))
            lines.append(
                f"| {esc(d['uid'])} | {seed_name} | {esc(d.get('birth_year'))} "
                f"| {esc(c.get('jbis_id'))} | {esc(c.get('name_jp'))} | {esc(c.get('name_en'))} "
                f"| {esc(c.get('birth_year'))} | {esc(c.get('sire'))} | {esc(c.get('dam'))} "
                f"| {esc(c.get('fno'))} | {esc(hints)} |"
            )

    if append_netguard:
        lines += ["", "## 附：netguard.py report 复核", ""]
        if NETGUARD_REPORT.exists():
            lines += ["```text", NETGUARD_REPORT.read_text(encoding="utf-8").rstrip(), "```"]
        if NETGUARD_STATE.exists():
            st = C.read_json(NETGUARD_STATE) or {}
            jb = (st.get("hosts") or {}).get("www.jbis.or.jp") or {}
            lines += ["", "JBIS 自适应状态：" + json.dumps(jb, ensure_ascii=False)]

    REPORT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    C.write_json(SUMMARY_JSON, summary, indent=1)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="S4b · 325 匹日本历史马 JBIS 双向检索探测")
    ap.add_argument("--offline", action="store_true", help="只做离线比对并生成报告（0 请求）")
    ap.add_argument("--append-report", action="store_true", help="重新生成 REPORT.md 并附 netguard report 结论")
    ap.add_argument("--retry-empty", action="store_true",
                    help="重抓已完成但无候选（双侧检索失败）的马，覆盖其探测记录")
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)

    if a.append_report:
        s = build_report(append_netguard=True)
        print(f"REPORT.md 已刷新并附 netguard report：done={s['done']}/{s['total']} "
              f"needs_review={s['needs_review']}")
        return 0

    mismatch = write_offline_mismatch()
    print(f"离线比对完成：{len(mismatch)} 匹英文名不一致 → {MISMATCH_CSV}", flush=True)
    if a.offline:
        s = build_report(append_netguard=False, mismatch_count=len(mismatch))
        print(f"离线报告：{REPORT_MD} / {SUMMARY_JSON}")
        return 0

    # 种子文件后续并入了非日本历史马（共 1,287 行）；本探测只针对日本籍 325 匹
    seed = [s for s in C.read_csv(SEED) if (s.get("origin") or "").upper() == "JPN"]
    done = load_done()
    todo = [s for s in seed if (done.get(s["uid"]) or {}).get("status") != "done"
            or (a.retry_empty and not (done.get(s["uid"]) or {}).get("candidates"))]
    print(f"种子 {len(seed)} 匹，已完成 {len(seed) - len(todo)} 匹，本轮待探测 {len(todo)} 匹", flush=True)
    if not todo:
        s = build_report(append_netguard=False, mismatch_count=len(mismatch))
        print(f"全部完成：{REPORT_MD} / {SUMMARY_JSON}")
        return 0

    g = Guard()
    stopped = False
    for i, s in enumerate(todo, 1):
        try:
            probe_one(g, s)
        except RiskControlStop as e:
            print(str(e), file=sys.stderr, flush=True)
            stopped = True
            break
        if i % 10 == 0:
            cur = load_done()
            fin = [d for d in cur.values() if d.get("status") == "done"]
            n_cand = sum(len(d.get("candidates", [])) for d in fin)
            n_ped = sum(1 for d in fin for c in d.get("candidates", []) if c.get("fetch_status") == "ok")
            n_rev = sum(1 for d in fin if d.get("needs_review"))
            print(f"  … {i}/{len(todo)}（累计候选 {n_cand} / 血统页 {n_ped} / needs_review {n_rev}）",
                  flush=True)

    summary = build_report(append_netguard=False, mismatch_count=len(mismatch))
    print(f"结束：done={summary['done']}/{summary['total']} "
          f"needs_review={summary['needs_review']} "
          f"双向一致={summary['bidirectional_equal']} "
          f"血统页={summary['pedigree_pages_fetched']} "
          f"风险停机={'是' if stopped else '否'}")
    print(f"→ {OUT}")
    return 2 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
