#!/usr/bin/env python3
"""S4b · 59 匹旧模糊命中：用「英文名 exact 检索 + 练马师/生年消歧」重新定位 JBIS 血统

根因（2026-12-25 复盘）：早期 `jbis.search()` 取「is_kana(jp) + 生年吻合」的第一个候选，
不校验血统页 `name_en` 是否等于 HKJC 英文名 / 不校验练马师，于是：
  · 英文名 `Emma` 命中了 `Emma Diamond(JPN)` (0001355502)，而不是 `エンマ/Emma(JPN)`；
  · 同时把错马的日文名、生年、生日、毛色写进了真源（names.original / birth_year / birth_date / color），
    所以**生年与原名都被污染**，不能用它们做检索条件，也不能靠原生日文名检索。

校正口径：
  1. 用 HKJC 英文名 `names.en` 调 JBIS 检索页 `match=exact`（精确名匹配，不是前缀）；
  2. 候选消歧优先用「练马师」（HKJC 公告练马师 → 人物表 hk 名，折叠繁简/々 后与检索页 trainer_jp 比对），
     其次用「赛期年 − 年龄」推导的生年（aus 赛按南半球 +1），两者都没有且命中 ≤4 时全抓血统页；
  3. 血统页 `name_en` 去国家后缀归一后必须完全等于 HKJC 英文名，才算锁定真身；
  4. 只写入 `cache/recheck59_exact/`，**不写真源**，结果交用户裁定后才入库。

所有出网请求只走 netguard.Guard.get()，单线程串行，不动 POLICIES，10s 地板；
撞上 RiskControlStop 保存进度并停机。断点续跑：已有 status=done 的记录跳过。

用法
  python pipeline/s4b_recheck59.py            # 探测（断点续跑）
  python pipeline/s4b_recheck59.py --report   # 只重算 COMPARE.csv / REPORT.md
"""
from __future__ import annotations

import argparse
import csv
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
OUT = C.CACHE / "recheck59_exact"
SEED_CSV = C.CACHE / "legacy_probe" / "name_mismatch_59.csv"
HORSES_JP = ROOT / "data" / "horses" / "jp.jsonl"
COUNTRY_SUFFIX = re.compile(r"\s*\([A-Z]{2,3}\)\s*$")

# HKJC 用繁体/旧字形，JBIS 用日本新字体；两边都折叠后再比（只用于消歧提示，不改数据）
_TRAD = str.maketrans({
    "壽": "寿", "澤": "沢", "邊": "辺", "廣": "広", "國": "国", "櫻": "桜", "內": "内",
    "黑": "黒", "戶": "戸", "鄉": "郷", "齊": "斉", "齋": "斎", "嶋": "島", "髙": "高",
    "濱": "浜", "瀨": "瀬", "藏": "蔵", "豐": "豊", "龍": "竜", "亞": "亜", "堯": "尭",
    "惠": "恵", "德": "徳", "權": "権", "鹽": "塩", "曾": "曽", "橫": "横", "增": "増",
    "島": "島", "井": "井", "原": "原", "田": "田", "藤": "藤", "岡": "岡", "橋": "橋",
})


def fold_ja(s: str | None) -> str:
    s = re.sub(r"[\s　・]", "", s or "")
    s = s.translate(_TRAD)
    return s.replace("佐佐木", "佐々木")


def norm_en(s: str | None) -> str:
    s = COUNTRY_SUFFIX.sub("", s or "").strip().casefold()
    return re.sub(r"[\s\.\-'’]", "", s)


def atomic_write(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    C.write_json(tmp, obj, indent=0)
    os.replace(tmp, path)


def load_persons() -> dict[str, set[str]]:
    """uid → 折叠后的所有写法（练马师消歧用）。"""
    out: dict[str, set[str]] = {}
    for fn in (ROOT / "data" / "persons").glob("*.jsonl"):
        for line in fn.open(encoding="utf-8"):
            p = json.loads(line)
            n = p.get("names") or {}
            vals = {fold_ja(n.get(k)) for k in ("hk", "sc", "original", "en") if n.get(k)}
            out[p["uid"]] = vals
    return out


def load_pedigree_cache() -> dict[str, dict]:
    """已有血统页缓存（cache/pedigree/{jbis_id}.json，长键 tree），直接复用不重复请求。"""
    ped = {}
    for p in (C.CACHE / "pedigree").glob("*.json"):
        try:
            d = C.read_json(p)
        except Exception:
            continue
        if isinstance(d, dict) and d.get("jbis_id") and d.get("tree"):
            ped[d["jbis_id"]] = {
                "jbis_id": d["jbis_id"], "name_jp": d.get("name_jp") or "",
                "name_en": d.get("name_en") or "", "fno": d.get("fno") or "",
                "cross": d.get("cross") or "", "tree": d.get("tree") or {},
                "fetch_status": "cached",
            }
    return ped


def expected_years(h: dict) -> list[int]:
    """赛期年 − 年龄 推生年；aus 赛按南半球口径 +1。"""
    yrs = set()
    for e in h.get("entries") or []:
        ad, ag, ru = e.get("ad") or "", e.get("age"), e.get("race_uid") or ""
        if ag is None or not ad:
            continue
        y = int(ad[:4]) - int(ag) + (1 if ru.startswith("aus") else 0)
        yrs.add(y)
    return sorted(yrs)


def trainer_set(h: dict, persons: dict[str, set[str]]) -> set[str]:
    out = set()
    for e in h.get("entries") or []:
        t = e.get("trainer_uid")
        if t and t in persons:
            out |= persons[t]
    return out


def pick_candidates(hits: list[dict], trainers: set[str], years: list[int]):
    """返回 (待抓候选 hits, 消歧依据)。"""
    t_hit = [x for x in hits if x.get("trainer_jp") and fold_ja(x["trainer_jp"]) in trainers]
    y_hit = [x for x in hits if x.get("birth_year") is not None and int(x["birth_year"]) in set(years)]
    if t_hit:
        via = "trainer"
        sel = list({x["jbis_id"]: x for x in t_hit + y_hit}.values())
        return sel, via
    if y_hit:
        return list({x["jbis_id"]: x for x in y_hit}.values()), "birth_year"
    if len(hits) <= 4:
        return list(hits), "all-hits(<=4)"
    return [], f"ambiguous({len(hits)} hits)"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true", help="只重算 COMPARE.csv / REPORT.md（0 请求）")
    ap.add_argument("--refine", action="store_true",
                    help="对未锁定的歧义马：按赛期年龄窗口(2~10 岁)+日本产地把命中收窄后补抓血统页")
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)

    rows = list(csv.DictReader(SEED_CSV.open(encoding="utf-8-sig")))
    horses = {json.loads(l)["uid"]: json.loads(l) for l in HORSES_JP.open(encoding="utf-8")}
    persons = load_persons()
    ped_cache = load_pedigree_cache()
    done: dict[str, dict] = {}
    for p in OUT.glob("jp-*.json"):
        try:
            d = C.read_json(p)
            if isinstance(d, dict) and d.get("uid"):
                done[d["uid"]] = d
        except Exception:
            pass

    if not a.report:
        todo = [r for r in rows if (done.get(r["uid"]) or {}).get("status") != "done"]
        print(f"59 匹重查：已完成 {len(rows) - len(todo)}，本轮 {len(todo)} 匹（血统缓存 {len(ped_cache)} 条可复用）",
              flush=True)
        if todo:
            g = Guard()
            stopped = False
            for i, row in enumerate(todo, 1):
                uid = row["uid"]
                h = horses.get(uid) or {}
                names = h.get("names") or {}
                en = names.get("en") or ""
                tr = trainer_set(h, persons)
                yrs = expected_years(h)
                rec = {
                    "uid": uid, "en": en, "hk": names.get("hk") or "",
                    "old_orig": names.get("original") or "",
                    "old_jbis_id": row["jbis_id"], "old_name_jp": row["name_jp"],
                    "old_name_en": row["name_en"],
                    "sys_birth_year": h.get("birth_year"),
                    "trainers": sorted(tr), "expected_years": yrs,
                    "query": en, "search_status": "", "hits": [], "via": "",
                    "candidates": [], "status": "interrupted", "fetched_at": C.now_iso(),
                }

                def save() -> None:
                    rec["fetched_at"] = C.now_iso()
                    atomic_write(OUT / f"{uid}.json", rec)

                try:
                    if not en:
                        rec["search_status"] = "empty-query"
                        rec["status"] = "done"
                        save()
                        continue
                    url = jbis.SEARCH_URL.format(kw=quote(en)) + "&match=exact"
                    r = g.get(url, accept_language="ja")
                    if not r.ok:
                        rec["search_status"] = f"fetch-{r.outcome}"
                        save()
                        continue
                    hits = jbis.parse_search(r.text)
                    rec["search_status"] = "ok" if hits else "no-match"
                    rec["hits"] = hits
                    sel, via = pick_candidates(hits, tr, yrs)
                    rec["via"] = via
                    for hit in sel:
                        jid = hit["jbis_id"]
                        if jid in ped_cache:
                            c = dict(ped_cache[jid])
                        else:
                            p = jbis.pedigree(g, jid)
                            c = {
                                "jbis_id": jid, "name_jp": p.get("name_jp") or "",
                                "name_en": p.get("name_en") or "", "fno": p.get("fno") or "",
                                "cross": p.get("cross") or "", "tree": p.get("tree") or {},
                                "fetch_status": p.get("status", "unknown"),
                            }
                            if c["fetch_status"] == "ok":
                                ped_cache[jid] = c
                        c = {**c, "hit_jp": hit.get("jp") or "",
                             "hit_birth_year": hit.get("birth_year"),
                             "hit_trainer": hit.get("trainer_jp") or "",
                             "hit_sire": hit.get("sire") or "",
                             "hit_dam": hit.get("dam") or ""}
                        c["exact_name"] = bool(c.get("name_en")) and \
                            norm_en(c["name_en"]) == norm_en(en)
                        rec["candidates"].append(c)
                        save()  # 每抓一个候选项落盘一次
                    rec["status"] = "done"
                    save()
                except RiskControlStop as e:
                    print(str(e), file=sys.stderr, flush=True)
                    stopped = True
                    save()
                    break
                if i % 5 == 0 or i == len(todo):
                    print(f"  … {i}/{len(todo)}（{uid} hits={len(rec['hits'])} "
                          f"via={rec['via']} cands={len(rec['candidates'])}）", flush=True)
            if stopped:
                print("风控停机，已保存进度；冷却后重跑同一命令续跑。", flush=True)
                return 2

    # ── refine：歧义马按「赛期年龄窗口(2~10 岁) + 日本产地」收窄 ─────────────
    if a.refine:
        g = Guard()
        stopped = False

        def unique_exact(d: dict) -> bool:
            cs = d.get("candidates") or []
            ex = [c for c in cs if c.get("exact_name") and c.get("fetch_status") in ("ok", "cached")]
            return len(ex) == 1

        for row in rows:
            uid = row["uid"]
            p = OUT / f"{uid}.json"
            if not p.exists():
                continue
            d = C.read_json(p)
            if d.get("status") == "done" and unique_exact(d):
                continue
            h = horses.get(uid) or {}
            ys = [int((e.get("ad") or "")[:4]) for e in (h.get("entries") or []) if e.get("ad")]
            if not ys:
                continue
            lo, hi = min(ys) - 10, max(ys) - 2
            hits = d.get("hits") or []
            sel = [x for x in hits if x.get("birth_year") is not None and lo <= int(x["birth_year"]) <= hi]
            jp_sel = [x for x in sel if "(" not in (x.get("jp") or "") or (x.get("jp") or "").endswith("(JPN)")]
            if jp_sel:
                sel = jp_sel
            fetched = {c["jbis_id"] for c in d.get("candidates") or []}
            new_sel = [x for x in sel if x["jbis_id"] not in fetched]
            print(f"  refine {uid} {d['en']}：窗口 {lo}-{hi} 命中 {len(sel)} 待补抓 {len(new_sel)}", flush=True)
            try:
                for hit in new_sel:
                    jid = hit["jbis_id"]
                    if jid in ped_cache:
                        c = dict(ped_cache[jid])
                    else:
                        pp = jbis.pedigree(g, jid)
                        c = {
                            "jbis_id": jid, "name_jp": pp.get("name_jp") or "",
                            "name_en": pp.get("name_en") or "", "fno": pp.get("fno") or "",
                            "cross": pp.get("cross") or "", "tree": pp.get("tree") or {},
                            "fetch_status": pp.get("status", "unknown"),
                        }
                        if c["fetch_status"] == "ok":
                            ped_cache[jid] = c
                    c = {**c, "hit_jp": hit.get("jp") or "",
                         "hit_birth_year": hit.get("birth_year"),
                         "hit_trainer": hit.get("trainer_jp") or "",
                         "hit_sire": hit.get("sire") or "", "hit_dam": hit.get("dam") or ""}
                    c["exact_name"] = bool(c.get("name_en")) and \
                        norm_en(c["name_en"]) == norm_en(d["en"])
                    d.setdefault("candidates", []).append(c)
                    d["fetched_at"] = C.now_iso()
                    atomic_write(p, d)
            except RiskControlStop as e:
                print(str(e), file=sys.stderr, flush=True)
                stopped = True
                break
        if stopped:
            print("风控停机，已保存进度；冷却后重跑同一命令续跑。", flush=True)
            return 2

    # ── 汇总 ────────────────────────────────────────────────────────────
    recs = []
    for r in rows:
        p = OUT / f"{r['uid']}.json"
        if p.exists():
            recs.append(C.read_json(p))
    fields = ["uid", "en", "hk", "old_orig", "old_jbis_id", "old_name_jp", "old_name_en",
              "sys_birth_year", "expected_years", "trainers", "n_hits", "via",
              "new_jbis_id", "new_name_jp", "new_name_en", "new_birth_year", "new_sire",
              "new_dam", "new_trainer", "status"]
    out_rows = []
    stat = {"已锁定": 0, "多精确候选": 0, "无精确候选": 0, "检索失败": 0, "未完成": 0}
    for d in recs:
        cs = d.get("candidates") or []
        exact = [c for c in cs if c.get("exact_name") and c.get("fetch_status") in ("ok", "cached")]
        rec = None
        multi = False
        if len(exact) == 1:
            rec = exact[0]
        elif len(exact) > 1:
            # 先按日本产地筛，再按赛期年龄窗口(2~10 岁)筛
            jp = [c for c in exact
                  if "(" not in (c.get("hit_jp") or "") or (c.get("hit_jp") or "").endswith("(JPN)")]
            pool = jp or exact
            hh = horses.get(d["uid"]) or {}
            ys = [int((e.get("ad") or "")[:4]) for e in (hh.get("entries") or []) if e.get("ad")]
            if ys:
                lo, hi = min(ys) - 10, max(ys) - 2
                win = [c for c in pool
                       if c.get("hit_birth_year") and lo <= int(c["hit_birth_year"]) <= hi]
                if len(win) == 1:
                    rec = win[0]
                else:
                    pool = win
            if rec is None:
                multi = True
        if d.get("status") != "done":
            st = "未完成"
        elif not d.get("search_status") == "ok":
            st = "检索失败"
        elif rec:
            st = "已锁定"
        elif multi:
            st = "多精确候选"
        else:
            st = "无精确候选"
        stat[st] = stat.get(st, 0) + 1
        out_rows.append({
            "uid": d["uid"], "en": d["en"], "hk": d.get("hk", ""),
            "old_orig": d.get("old_orig", ""),
            "old_jbis_id": d["old_jbis_id"], "old_name_jp": d["old_name_jp"],
            "old_name_en": d["old_name_en"],
            "sys_birth_year": d.get("sys_birth_year") or "",
            "expected_years": "/".join(str(x) for x in (d.get("expected_years") or [])),
            "trainers": "/".join(d.get("trainers") or []),
            "n_hits": len(d.get("hits") or []), "via": d.get("via", ""),
            "new_jbis_id": rec["jbis_id"] if rec else "",
            "new_name_jp": rec.get("name_jp", "") if rec else "",
            "new_name_en": rec.get("name_en", "") if rec else "",
            "new_birth_year": rec.get("hit_birth_year", "") if rec else "",
            "new_sire": rec.get("hit_sire", "") if rec else "",
            "new_dam": rec.get("hit_dam", "") if rec else "",
            "new_trainer": rec.get("hit_trainer", "") if rec else "",
            "status": st,
        })
    C.write_csv(OUT / "COMPARE.csv", out_rows, fields)

    md = ["# 59 匹旧模糊命中 · 重查对照表", "",
          f"生成时间 {C.now_iso()}　数据源 `cache/legacy_probe/name_mismatch_59.csv`", "",
          "口径：HKJC 英文名 exact 检索 → 练马师/生年消歧 → 血统页 `name_en` 去国家后缀须完全相等。", "",
          "统计：" + "　".join(f"{k} {v}" for k, v in stat.items()), "",
          "| uid | 系统英文名 | 原错误 jbis_id（name_en） | 新 jbis_id | 新 name_jp | 新 name_en | 生年 | 父 | 母 | 练马师 | 依据 | 状态 |",
          "| --- | --- | --- | --- | --- | --- | ---: | --- | --- | --- | --- | --- |"]
    for r in out_rows:
        md.append(
            f"| {r['uid']} | {r['en']} | {r['old_jbis_id']} {r['old_name_en']} | {r['new_jbis_id']} "
            f"| {r['new_name_jp']} | {r['new_name_en']} | {r['new_birth_year']} | {r['new_sire']} "
            f"| {r['new_dam']} | {r['new_trainer']} | {r['via']} | {r['status']} |")
    (OUT / "REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")
    print("汇总：" + "　".join(f"{k} {v}" for k, v in stat.items()), flush=True)
    print(f"→ {OUT / 'COMPARE.csv'}\n→ {OUT / 'REPORT.md'}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
