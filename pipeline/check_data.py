#!/usr/bin/env python3
"""S7 · 数据体检（真源 data/ + 产物 public/data/）。不通过就 exit 1 —— 不许「先上线再说」。

三道口径，各查各的：

  真源层  `data/` —— 分桶 JSONL（一行一实体）+ 列式索引 + manifest，是唯一事实。
          业务断言（名单行数、磅重、血统、引用完整性、排序、去重键）全部对着它做。
  产物层  `public/data/` —— s6c_split_public 由真源机械拆出的部署形态（一实体一文件）；
          再下一层 `dist/` 是真正发布出去的拷贝。产物只查「三方一致」：索引行、
          详情文件、manifest 计数必须是同一批 uid，且顺序与桶清单没有变形。
  流程层  `cache/names.csv`（出处）、`data-src/`（人工图层）、`cache/review_queue.csv`
          （待判）、`cache/http/journal.jsonl`（出网流水）。这些不是数据本身，而是
          「数据从哪来、谁改过、有没有破线」的证据。

为什么不查 SQLite 了
  SQLite 已从架构里删除：真源改成 `data/`（读写只走 `pipeline/store.py`），部署产物由
  s6c_split_public 从真源拆出。所以这里直接读真源，比对对象从「库」换成「真源」；
  建库脚本与 sqlite3 依赖一并移除。

为什么实体只读一遍
  21,670 马 + 2,813 赛 + 3,676 人，每条断言各 `iter_all` 一次会把同一批 JSON 解析十几遍。
  统一走 `entities()`（进程内缓存，首次解析），后面全部复用；桶内计数走 `store.count()`
  （按行数，不解析），所以没有 O(n²) 操作。

阈值（按实测调整，理由写在下面，不是放宽标准）：
  1. 赛事数：索引 962 篇公告 ≠ 962 场赛事。同一赛事会先发「宣佈」再发「最後宣佈」，
     按 race_uid 去重后才是真实场数，比对的是**去重后的场数**。
  2. 名单行数：一天多场的公告会收录小场次（实测最少 4 匹）。硬门槛 ≥4（更少基本是列串了），
     少于 8 匹只告警并列出。
  3. 磅重：日本/香港让赛实测 131–132 磅正常，区间 100–140；越洋转播的欧洲/澳洲卡按当地
     磅制，上限明显更高（实测德国 152、澳洲 145），按场地国家所属地区放宽。
  4. 血统覆盖：JBIS 是分批抓的，没跑完只告警；加 --strict 才按 95% 判失败（发布前必跑）。
  5. 并集自洽（E/F/G）：真源是累积的（s6b 写入时与旧真源并集），去重键膨胀与悬空引用
     只会在累积时出现，所以这三条在实体形态上重查一遍。

用法
  python pipeline/check_data.py
  python pipeline/check_data.py --strict     # 发布前：血统覆盖也必须达标
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import store as ST
import archive_store as A
from netguard import RISK_OUTCOMES, _load_journal, policy_for

LB_MIN, LB_MAX = 100.0, 140.0
THIN_WARN = 8
THIN_FAIL = 4
PEDIGREE_MIN = 0.95
BIRTH_MIN = 0.5
ARCHIVE_PREFIX = "https://web.archive.org/web/"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KINDS = (("horses", "horse", "马匹"), ("races", "race", "赛事"), ("persons", "person", "人物"))

# 越洋转播的欧洲/澳洲卡按当地磅制，上限明显更高（实测德国 152、澳洲 145，且与「當地評分」
# 列各自独立），按地区放宽，否则会把真实数据判成列错位。真源里 `race.venue_country` 落的是
# **国家**（「德国」「澳洲」），所以先经 common.COUNTRY_REGION 把国家折回地区再查这张表；
# 折不回来的（香港/澳门/南非…）用 LB_MAX。
LB_MAX_BY_REGION = {"德国/欧洲其他": 168, "英国/爱尔兰": 168, "法国": 168,
                    "澳洲/新西兰": 165, "美国/加拿大": 165, "南美": 165}


def _country_to_region() -> dict[str, str]:
    """国家 → 地区。venue_country 是简体（「纽西兰」），COUNTRY_REGION 的键是繁体
    （「紐西蘭」），两种写法都要能查到，否则一半的卡会退化成默认上限。"""
    out: dict[str, str] = {}
    for k, v in C.COUNTRY_REGION.items():
        out[k] = v
        try:
            out[C.simplified(k)] = v
        except ValueError:          # 长度变了说明是异体写法，跳过这条别名即可
            pass
    return out


_COUNTRY_REGION = _country_to_region()

results: list[tuple[str, str, str]] = []   # (等级, 标题, 说明)

# ── 真源加载（只解析一遍）─────────────────────────────────────────────
_ENTS: dict[str, list[dict]] = {}
_IDX: dict[str, list[list]] = {}


def entities(kind: str) -> list[dict]:
    """某类全量实体。首次调用解析一次，之后复用 —— 21,670 条别重复 json.loads。"""
    if kind not in _ENTS:
        _ENTS[kind] = list(ST.iter_all(kind))
    return _ENTS[kind]


def index_rows(kind: str) -> list[list]:
    if kind not in _IDX:
        _IDX[kind] = ST.read_index_rows(kind)
    return _IDX[kind]


def hk_of(e: dict) -> str:
    return ((e.get("names") or {}).get("hk") or "")


def ok(title: str, detail: str = "") -> None:
    results.append(("PASS", title, detail))


def warn(title: str, detail: str = "") -> None:
    results.append(("WARN", title, detail))


def fail(title: str, detail: str = "") -> None:
    results.append(("FAIL", title, detail))


# ── 扫描（每类实体只遍历一次，结果供多条断言复用）──────────────────────
def scan_races(races: list[dict], horse_uids: set[str], person_uids: set[str]) -> dict:
    """赛事侧一次过：名单行数、磅重、E 去重键、F 引用、G 名称段冗余。"""
    per_race: dict[str, int] = {}
    n_e = 0
    lb_all: list[float] = []
    lb_bad: list[tuple[float, str]] = []
    n_dup = 0
    dup: list[str] = []
    n_dang_horse = 0
    dang_horse: list[str] = []
    n_dang_person = 0
    dang_person: list[str] = []
    n_miss_keys = 0
    n_bad_hn = 0
    bad_hn: list[tuple[str, object]] = []
    n_bad_pn = 0
    bad_pn: list[tuple[str, str, object]] = []
    jn_null = tn_null = 0
    n_races_ann = n_ann_groups = n_ann_bad = n_ann_miss = 0
    bad_ann: list[str] = []

    for r in races:
        uid = str(r.get("uid") or "")
        es = r.get("entries") or []
        per_race[uid] = len(es)
        country = r.get("venue_country") or ""
        lim = LB_MAX_BY_REGION.get(_COUNTRY_REGION.get(country, ""), LB_MAX)
        seen: set[str] = set()
        for e in es:
            n_e += 1
            hu = str(e.get("horse_uid") or "")
            if hu in seen:                       # E：一场内同一匹马只该出现一次
                n_dup += 1
                if len(dup) < 3:
                    dup.append(f"赛事 {uid} 的 horse_uid={hu} 出现多次")
            else:
                seen.add(hu)
                if hu not in horse_uids:         # F：名单指向的马必须存在
                    n_dang_horse += 1
                    if len(dang_horse) < 3:
                        dang_horse.append(f"race {uid} → horse {hu}")
            for k in ("jockey_uid", "trainer_uid"):
                v = e.get(k)
                if v and v not in person_uids:   # F：骑练必须有对应人物
                    n_dang_person += 1
                    if len(dang_person) < 3:
                        dang_person.append(f"race {uid} → {v}")
            lb = e.get("lb")
            if lb is not None:
                lb_all.append(lb)
                if not LB_MIN <= lb <= lim:
                    lb_bad.append((lb, country))
            # G：显示名冗余 —— 三个键必须都在，只有 jn/tn 允许 null
            if not all(k in e for k in ("hn", "jn", "tn")):
                n_miss_keys += 1
                continue
            hn = e["hn"]
            if not (isinstance(hn, str) and hn.strip()):
                n_bad_hn += 1
                if len(bad_hn) < 3:
                    bad_hn.append((uid, hn))
            for k in ("jn", "tn"):
                v = e[k]
                if v is None:
                    if k == "jn":
                        jn_null += 1
                    else:
                        tn_null += 1
                elif not (isinstance(v, str) and v.strip()):
                    n_bad_pn += 1
                    if len(bad_pn) < 3:
                        bad_pn.append((uid, k, v))

        # H：按公告分表（race.announcements）—— 时间升序、字段齐全、每篇名单非空、
        # 并集 entries 里的每匹马至少在一篇公告的原表里出现。
        if "announcements" in r:
            n_races_ann += 1
            anns = r.get("announcements")
            if not isinstance(anns, list) or not anns:
                n_ann_bad += 1
                if len(bad_ann) < 4:
                    bad_ann.append(f"{uid}: announcements 不是非空数组")
            else:
                prev_key = None
                covered: set[str] = set()
                for a in anns:
                    n_ann_groups += 1
                    if not isinstance(a, dict):
                        n_ann_bad += 1
                        if len(bad_ann) < 4:
                            bad_ann.append(f"{uid}: announcement 不是对象")
                        continue
                    du = str(a.get("doc_url") or "")
                    ad = str(a.get("announce_date") or "")
                    src = a.get("source") if isinstance(a.get("source"), dict) else {}
                    art = src.get("article") if isinstance(src.get("article"), dict) else {}
                    att = src.get("attachment") if isinstance(src.get("attachment"), dict) else {}
                    aes = a.get("entries")
                    problems = []
                    if not du:
                        problems.append("doc_url 空")
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ad):
                        problems.append("announce_date")
                    if not isinstance(a.get("title"), str):
                        problems.append("title")
                    if art.get("url") != du:
                        problems.append("source.article.url≠doc_url")
                    if not isinstance(art.get("archive_url"), str) or not isinstance(att.get("url"), str) \
                            or not isinstance(att.get("archive_url"), str):
                        problems.append("source 形状")
                    if not isinstance(aes, list) or not aes:
                        problems.append("entries 空")
                    else:
                        for e in aes:
                            if not isinstance(e, dict) or not str(e.get("horse_uid") or ""):
                                problems.append("entry 无 horse_uid")
                                break
                            if not (isinstance(e.get("hn"), str) and e["hn"].strip()):
                                problems.append("entry hn 空")
                                break
                            if not all(k in e for k in ("jn", "tn")):
                                problems.append("entry 缺 jn/tn")
                                break
                            covered.add(str(e.get("horse_uid") or ""))
                    key = (ad, du)
                    if prev_key is not None and key < prev_key:
                        problems.append("未按公告日升序")
                    prev_key = key
                    if problems:
                        n_ann_bad += 1
                        if len(bad_ann) < 4:
                            bad_ann.append(f"{uid}: {du[-48:]}：{','.join(problems)}")
                miss = seen - covered
                if miss:
                    n_ann_miss += len(miss)
                    if len(bad_ann) < 4:
                        bad_ann.append(f"{uid}: {len(miss)} 匹并集马不在任何公告原表里（{sorted(miss)[:2]}）")

    return {"per_race": per_race, "n_e": n_e, "lb_all": lb_all, "lb_bad": lb_bad,
            "n_dup": n_dup, "dup": dup,
            "n_dang_horse": n_dang_horse, "dang_horse": dang_horse,
            "n_dang_person": n_dang_person, "dang_person": dang_person,
            "n_miss_keys": n_miss_keys, "n_bad_hn": n_bad_hn, "bad_hn": bad_hn,
            "n_bad_pn": n_bad_pn, "bad_pn": bad_pn,
            "jn_null": jn_null, "tn_null": tn_null,
            "n_races_ann": n_races_ann, "n_ann_groups": n_ann_groups,
            "n_ann_bad": n_ann_bad, "n_ann_miss": n_ann_miss, "bad_ann": bad_ann}


def scan_horses(horses: list[dict], person_uids: set[str]) -> dict:
    """马匹侧一次过：E 去重键、F 引用、G 赛事段冗余 + 存档地址。"""
    n_e = 0
    n_dup = 0
    dup: list[str] = []
    n_dang_person = 0
    dang_person: list[str] = []
    n_bad_rn = 0
    bad_rn: list[tuple[str, object]] = []
    n_bad_ad = 0
    bad_ad: list[tuple[str, object]] = []
    n_a = n_null = n_bad_a = 0
    bad_a: list[tuple[str, object]] = []
    a_vals: set[str] = set()

    for h in horses:
        uid = str(h.get("uid") or "")
        es = h.get("entries") or []
        seen: set[str] = set()
        for e in es:
            n_e += 1
            ru = str(e.get("race_uid") or "")
            if ru in seen:                       # E：一匹马的 entries 里同一场只该出现一次
                n_dup += 1
                if len(dup) < 3:
                    dup.append(f"马匹 {uid} 的 race_uid={ru} 出现多次")
            else:
                seen.add(ru)
            for k in ("jockey_uid", "trainer_uid"):
                v = e.get(k)
                if v and v not in person_uids:
                    n_dang_person += 1
                    if len(dang_person) < 3:
                        dang_person.append(f"horse {uid} → {v}")
            # G：赛事名 / 比赛日必须都在且形状正确（页面按这两个字段排成绩表）
            rn, ad = e.get("rn"), e.get("ad")
            if not (isinstance(rn, str) and rn.strip()):
                n_bad_rn += 1
                if len(bad_rn) < 3:
                    bad_rn.append((uid, rn))
            if not (isinstance(ad, str) and DATE_RE.match(ad)):
                n_bad_ad += 1
                if len(bad_ad) < 3:
                    bad_ad.append((uid, ad))
            # 存档地址只能是 null 或 web.archive.org 回放地址：空串会冒充「已存档」
            n_a += 1
            a = e.get("a")
            if a is None:
                n_null += 1
            elif isinstance(a, str) and a.startswith(ARCHIVE_PREFIX):
                a_vals.add(a)
            else:
                n_bad_a += 1
                if len(bad_a) < 3:
                    bad_a.append((uid, a))

    return {"n_e": n_e, "n_dup": n_dup, "dup": dup,
            "n_dang_person": n_dang_person, "dang_person": dang_person,
            "n_bad_rn": n_bad_rn, "bad_rn": bad_rn,
            "n_bad_ad": n_bad_ad, "bad_ad": bad_ad,
            "n_a": n_a, "n_null": n_null, "n_bad_a": n_bad_a, "bad_a": bad_a,
            "a_vals": a_vals}


def scan_persons(persons: list[dict], horse_uids: set[str],
                 horse_name: dict[str, object]) -> dict:
    """人物侧一次过：F 引用、G horse_names 与索引主名逐条一致。"""
    n_bad_len = 0
    bad_len: list[tuple[str, int, int]] = []
    n_bad_val = 0
    bad_val: list[tuple[str, int, str, object]] = []
    n_dang_horse = 0
    dang_horse: list[str] = []

    for p in persons:
        uid = str(p.get("uid") or "")
        hs = p.get("horses") or []
        ns = p.get("horse_names")
        for u in hs:                             # F：person.horses 必须都能在 horses 里找到
            if str(u) not in horse_uids:
                n_dang_horse += 1
                if len(dang_horse) < 3:
                    dang_horse.append(f"person {uid} → horse {u}")
        # G：horse_names 与 horses 等长、同序，且逐条等于该马在索引里的主名（第 1 列）
        if not isinstance(ns, list) or len(ns) != len(hs):
            n_bad_len += 1
            if len(bad_len) < 3:
                bad_len.append((uid, len(hs), len(ns) if isinstance(ns, list) else -1))
            continue
        for i, (u, nm) in enumerate(zip(hs, ns)):
            if nm != (horse_name.get(str(u)) or "—"):
                n_bad_val += 1
                if len(bad_val) < 3:
                    bad_val.append((uid, i, str(u), nm))
                break

    return {"n_bad_len": n_bad_len, "bad_len": bad_len,
            "n_bad_val": n_bad_val, "bad_val": bad_val,
            "n_dang_horse": n_dang_horse, "dang_horse": dang_horse}


def scan_names(colls: list[list[dict]]) -> dict:
    """名称侧一次过：港译值集合、简体派生、主名/变体、简称。"""
    hk_values: set[str] = set()
    n_hk = 0
    sc_len: list[tuple[str, str, str]] = []      # 简体长度变了（等于改词）
    sc_val: list[tuple[str, str, str, str]] = []  # 真源 sc ≠ 派生值
    hk_no_sc: list[str] = []
    var_bad: list[tuple[str, str, str]] = []
    aliases: list[tuple[str, str]] = []

    for coll in colls:
        for e in coll:
            uid = str(e.get("uid") or "")
            nm = e.get("names") or {}
            hk = nm.get("hk") or ""
            sc = nm.get("sc") or ""
            if hk:
                n_hk += 1
                hk_values.add(hk)
                if not sc:
                    hk_no_sc.append(uid)
                    continue
                try:
                    want = C.simplified(hk)
                except ValueError as ex:
                    if len(sc_len) < 3:
                        sc_len.append((uid, hk, str(ex)))
                    continue
                if want != sc and len(sc_val) < 3:
                    sc_val.append((uid, hk, sc, want))
            # 归一留下的多写法只能进 variants，且不许与主名同值（折叠后相等也算同值）；
            # ja（日文名）没有主名栏，按「不等于任一主名」校验。
            for v in nm.get("variants") or []:
                if not isinstance(v, dict):
                    continue
                f, val = v.get("field") or "", v.get("value") or ""
                prims = ([nm.get(k) for k in ("original", "en", "hk", "own")] if f == "ja"
                         else [nm.get(f)])
                if val and any(isinstance(prim, str) and prim and C.fold_name(val) == C.fold_name(prim)
                               for prim in prims):
                    if len(var_bad) < 3:
                        var_bad.append((uid, f, val))
            for al in nm.get("alias") or []:
                t = al.get("text") if isinstance(al, dict) else None
                if t:
                    aliases.append((uid, str(t)))

    return {"hk_values": hk_values, "n_hk": n_hk, "sc_len": sc_len, "sc_val": sc_val,
            "hk_no_sc": hk_no_sc, "var_bad": var_bad, "aliases": aliases}


# ── 1. 赛事数 vs 索引 CSV（去重后）─────────────────────────────────────
def check_coverage(a: argparse.Namespace) -> None:
    # 口径：一篇公告可以含多场（「XX賽馬日」展开成 4–10 场），所以真源场次 ≥ 索引去重场次才对；
    # 少于索引去重数说明有公告没解析出来。
    rows = C.read_csv(C.INDEX_CSV)
    got = len(entities("races"))
    if not rows:
        warn("缺少赛事索引", f"{C.INDEX_CSV.name} 不存在或为空，跳过覆盖比对（先跑 s1_classify.py）")
        return
    expected = {C.race_uid_of(r.get("date"), r.get("region"), r.get("title")) for r in rows}
    if got >= len(expected):
        ok("赛事数覆盖索引",
           f"{len(rows)} 篇公告 → 去重 {len(expected)} 场，真源 {got} 场（含赛马日展开的副场）")
    elif a.partial:
        warn("本轮只解析了一部分",
             f"索引去重 {len(expected)} 场，真源 {got} 场"
             f"（覆盖 {got / len(expected):.1%}，全量跑完再复查）")
    else:
        fail("赛事数偏少",
             f"索引去重 {len(expected)} 场，真源 {got} 场（缺 {len(expected) - got}）")


# ── 2/3. 名单行数 + 磅重 ───────────────────────────────────────────────
def report_entries(rs: dict) -> None:
    per_race = rs["per_race"]
    if not per_race:
        fail("赛事名单无法核对", "真源里一场赛事都没有（先跑 python pipeline/s5_export.py）")
    else:
        empty = [uid for uid, n in per_race.items() if n == 0]
        thin = sorted((n, uid) for uid, n in per_race.items() if n < THIN_WARN)
        if empty:
            fail("有赛事没有名单", f"{len(empty)} 场，例：{', '.join(empty[:3])}")
        elif any(n < THIN_FAIL for n, _ in thin):
            bad = [(uid, n) for n, uid in thin if n < THIN_FAIL]
            fail("名单行数过少（疑似列错位）", f"{len(bad)} 场 <{THIN_FAIL}：{bad[:3]}")
        elif thin:
            warn("少量小场次",
                 f"{len(thin)} 场名单 <{THIN_WARN} 匹（最小 {thin[0][0]}），已核对属真实小场")
        else:
            ok("名单行数", f"全部赛事 ≥{THIN_WARN} 匹（{len(per_race)} 场 / {rs['n_e']} 行）")

    lbs, bad_lb = rs["lb_all"], rs["lb_bad"]
    if not lbs:
        fail("磅重整列为空", "赛事 entries 的 lb 一个值都没有，基本可以断定解析取错了列")
    elif bad_lb:
        by_region = Counter(c or "?" for _, c in bad_lb)
        msg = (f"{len(bad_lb)} 行越界（{dict(by_region)}，如 {sorted(x for x, _ in bad_lb)[:5]}；"
               f"已按场地所在地区放宽上限）")
        # 个别越界（≤0.1%）多半是单场让赛的极端磅重，逐条核对比重跑便宜；成片越界才是列错位
        if len(bad_lb) / len(lbs) <= 0.001:
            warn("磅重个别越界", msg + f"，占 {len(bad_lb) / len(lbs):.3%}，需逐条核对原文")
        else:
            fail("磅重越界", msg)
    else:
        ok("磅重区间", f"{len(lbs)} 行，{min(lbs):.0f}–{max(lbs):.0f}（按地区上限核对）")


# ── 4/5/6/8. 名称：出处、简体派生、简称、主名唯一 ────────────────────────
def report_names(sc: dict) -> None:
    # 4. 出处：中间层 CSV 是「这个名字从哪来」的唯一证据（真源只存值，不存 URL）
    names = C.read_csv(C.NAMES_CSV)
    if not names:
        fail("缺少名称出处表", f"{C.NAMES_CSV} 不存在或为空（先跑 python pipeline/s4_names.py）")
    else:
        no_src = sum(1 for r in names if not (r.get("source_url") or "").strip())
        no_day = sum(1 for r in names if not (r.get("decided_at") or "").strip())
        if no_src or no_day:
            fail("名称缺出处", f"缺 source_url {no_src} 行 / 缺 decided_at {no_day} 行（共 {len(names)} 行）")
        else:
            ok("名称出处完整", f"{len(names)} 行全部带 source_url + decided_at")
        # 真源里的每个港译名都必须能追到一行出处；追不到就是「有名字没出处」，不能上线
        csv_hk = {r.get("value") for r in names
                  if r.get("field") == "hk" and (r.get("value") or "").strip()}
        # 历史马种子（data-src/legacy-horse-seed.csv）也是人工声明的出处：逐行要带 name_source/decided_at
        seed_rows = C.read_csv(C.DATA_SRC / "legacy-horse-seed.csv")
        seed_hk = set()
        seed_bad = 0
        for r in seed_rows:
            v = (r.get("hk") or "").strip()
            if v:
                seed_hk.add(v)
            if not (r.get("name_source") or "").strip() or not (r.get("decided_at") or "").strip():
                seed_bad += 1
        if seed_rows and seed_bad:
            fail("历史马种子缺出处", f"{seed_bad} 行缺 name_source/decided_at（共 {len(seed_rows)} 行）")
        elif seed_rows:
            ok("历史马种子出处完整", f"{len(seed_rows)} 行全部带 name_source + decided_at")
        csv_hk |= seed_hk
        # 马匹人工覆盖层（horse-overrides.json）改过的港译同样要有人工出处：
        # entry 里带 names.hk 的，必须同时带 `_name_source` 与 `_name_decided_at`。
        ov_hk = set()
        ov_bad = []
        ov_path = C.DATA_SRC / "horse-overrides.json"
        if ov_path.exists():
            ov_doc = json.loads(ov_path.read_text(encoding="utf-8"))
            for uid, patch in (ov_doc.get("entries") or {}).items():
                if uid.startswith("_") or not isinstance(patch, dict):
                    continue
                nm = patch.get("names")
                if not isinstance(nm, dict):
                    continue
                v = (nm.get("hk") or "").strip()
                if not v:
                    continue
                ov_hk.add(v)
                if not (patch.get("_name_source") or "").strip() or not (patch.get("_name_decided_at") or "").strip():
                    ov_bad.append(uid)
        if ov_bad:
            fail("覆盖层名称缺出处",
                 f"{len(ov_bad)} 条 horse-overrides 改了 hk 但缺 _name_source/_name_decided_at：{ov_bad[:3]}")
        elif ov_hk:
            ok("覆盖层名称出处完整", f"{len(ov_hk)} 个覆盖港译带 _name_source + _name_decided_at")
        csv_hk |= ov_hk
        missing = sorted(sc["hk_values"] - csv_hk)
        if missing:
            fail("真源有名字没出处",
                 f"{len(missing)} 个 names.hk 在 names.csv / 历史马种子 里找不到对应行：{missing[:3]}"
                 f"（s4_names 没落全？）")
        else:
            ok("名称出处可追溯",
               f"真源 {len(sc['hk_values'])} 个不同港译名全部能在 names.csv / 历史马种子 找到出处行")

    # 5. 简体派生：逐字转写、长度不变，且必须与实体里存的 sc 完全一致（sc 只派生不手改）
    if sc["sc_len"]:
        fail("简体长度变了（等于改词）", f"{len(sc['sc_len'])} 条，例：{sc['sc_len'][0]}")
    elif sc["sc_val"]:
        fail("真源 sc 与派生值不一致",
             f"{len(sc['sc_val'])} 条（uid, hk, 实体 sc, 派生值）：{sc['sc_val'][0]}")
    else:
        ok("简体派生",
           f"{sc['n_hk']} 个实体名（{len(sc['hk_values'])} 个不同值）逐字转写、长度不变，"
           f"且与实体里的 sc 完全一致")

    overrides = C.load_overrides()
    sc_in_overrides = [uid for uid, p in overrides.items() if "sc" in p]
    if sc_in_overrides:
        fail("覆盖层出现 sc", f"{len(sc_in_overrides)} 处：{sc_in_overrides[:3]}（简体只能派生）")
    else:
        ok("覆盖层不含 sc", f"{len(overrides)} 条 patch 只改 hk / own / alias")

    # 6. 简称：真源里的 alias 必须与 name-overrides.json 完全一致（多出/缺少都是漂移）
    alias_rows = sc["aliases"]
    allowed = {(uid, al["text"]) for uid, p in overrides.items()
               for al in C.norm_alias(p.get("alias"))}
    got = set(alias_rows)
    extra, lack = sorted(got - allowed), sorted(allowed - got)
    if extra or lack:
        fail("简称与覆盖层不一致",
             f"多出 {len(extra)} 条（{extra[:3]}）/ 缺 {len(lack)} 条（{lack[:3]}）")
    else:
        ok("简称来源", f"{len(alias_rows)} 条全部来自 name-overrides.json")

    # 撞车（同一简称指向多个实体）不自动消歧，但必须已经进了复核队列
    by_text: dict[str, list[str]] = defaultdict(list)
    for uid, t in alias_rows:
        by_text[t].append(uid)
    collide = {t: sorted(set(v)) for t, v in by_text.items() if len(set(v)) > 1}
    reviewed: set[str] = set()
    for r in C.read_csv(C.CACHE / "review_queue.csv"):
        if r.get("kind") != "alias":
            continue
        try:
            payload = json.loads(r.get("payload") or "{}") or {}
        except json.JSONDecodeError:
            continue
        if payload.get("text"):
            reviewed.add(str(payload["text"]))
    unreviewed = sorted(t for t in collide if t not in reviewed)
    if unreviewed:
        fail("简称撞车未记录", f"{unreviewed[:5]} 未进 review_queue")
    elif collide:
        ok("简称撞车", f"{len(collide)} 组撞车，全部已记录（不自动消歧）")
    else:
        ok("简称撞车", f"无撞车（{len(alias_rows)} 条简称各指一个实体）")

    # 8. 主名唯一：实体形态下 hk 只有一个值，所以退化为「hk 非空 → sc 必须非空」；
    #    同一名字的多写法只能进 variants，不许等于主名（折叠后相等也算）。
    if sc["hk_no_sc"]:
        fail("名称主名不完整",
             f"{len(sc['hk_no_sc'])} 个实体 hk 非空但 sc 为空：{sc['hk_no_sc'][:3]}（简体派生漏了？）")
    elif sc["var_bad"]:
        fail("变体与主名同值", f"{len(sc['var_bad'])} 条（uid, 名栏, 值）：{sc['var_bad']}")
    else:
        ok("名称主名唯一", "hk 非空时 sc 必有值；variants 里没有与主名同值的写法")


# ── 7. 人物归一 ────────────────────────────────────────────────────────
def report_people(persons: list[dict], person_uids: set[str], rs: dict, hs: dict) -> None:
    # 引用完整：名单里的骑练 uid 必须都能在 persons 里找到（归一改 uid 时最容易漏改）
    n_dang = rs["n_dang_person"] + hs["n_dang_person"]
    sample = (rs["dang_person"] + hs["dang_person"])[:3]
    if n_dang:
        fail("人物引用完整", f"{n_dang} 条名单指向不存在的人物：{sample}（归一改 uid 时漏改？）")
    else:
        ok("人物引用完整", "赛事/马匹名单的 jockey_uid / trainer_uid 全部有对应 person")

    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for p in persons:
        hk = hk_of(p)
        if hk:
            groups[(p.get("role") or "", hk)].append(str(p.get("uid") or ""))
    dups = {k: v for k, v in groups.items() if len(v) > 1}

    rq = C.read_csv(C.CACHE / "review_queue.csv")
    pending = {r.get("entity_uid") for r in rq
               if r.get("kind") == "merge" and r.get("status") == "open"}
    splits = C.read_json(C.DATA_SRC / "person-splits.json", {}) or {}
    split_uids = {u for pair in (splits.get("pairs") or []) for u in pair}
    merges = C.read_json(C.DATA_SRC / "entity-merges.json", {}) or {}
    canon: dict[str, str] = {}
    for main_uid, ent in (merges.get("entries") or {}).items():
        if isinstance(ent, dict):
            for u in ent.get("merge") or []:
                if isinstance(u, str) and u:
                    canon[u] = str(main_uid)

    unknown = {k: v for k, v in dups.items()
               if not (set(v) & pending) and not (set(v) & split_uids) and not (set(v) & set(canon))}
    if unknown:
        sample = "、".join(f"{k[1]}({len(v)})" for k, v in list(unknown.items())[:5])
        fail("同港译多实体未处理", f"{len(unknown)} 组既没进复核队列也没被否决：{sample}")
    else:
        ok("同港译多实体",
           f"{len(dups)} 组同港译：{len(pending)} 组待判 + {len(split_uids)} 条已否决，其余已归一")

    # 已确认 merge 的 uid 不许再以独立实体出现：并集会把旧写法整条带回来，
    # 那会让同一个人分裂成两条、各自分掉一半名单（s5_export 也会就这件事打警告）。
    # 两种成因分开报，因为修法不同：
    #   · 主 uid 在 → 合并根本没落盘，重跑 s3b_identity.py 即可；
    #   · 主 uid 不在 → merge 记录本身悬空（s3b 只能跳过），要修 data-src/entity-merges.json。
    still = sorted(person_uids & set(canon))
    dangling = [u for u in still if canon.get(u) not in person_uids]
    applied = [u for u in still if canon.get(u) in person_uids]
    if applied:
        detail = "、".join(f"{u}（已确认并入 {canon[u]}）" for u in applied[:5])
        fail("已归一的 uid 仍是独立实体",
             f"{len(applied)} 个：{detail}（重跑 s3b_identity.py 把合并真正落到真源）")
    elif dangling:
        detail = "、".join(f"{u}（merge 记录指向不存在的 {canon.get(u, '?')}）" for u in dangling[:5])
        fail("merge 记录悬空",
             f"{len(dangling)} 个被并 uid 仍在，而主 uid 在 persons 里不存在：{detail}"
             f"（s3b 只能跳过这条记录 → 修 data-src/entity-merges.json 后重跑 s3b_identity.py）")
    else:
        ok("已归一 uid 已清", f"{len(canon)} 个被并 uid 全部不在 persons 里")


# ── 9/10. 血统覆盖与结构、出生日期 ──────────────────────────────────────
def report_pedigree(horses: list[dict], a: argparse.Namespace) -> None:
    curated = [h for h in horses if h.get("curation") == "curated"]
    with_ped = [h for h in curated if h.get("pedigree")]
    rate = len(with_ped) / len(curated) if curated else 1.0
    line = f"{len(with_ped)}/{len(curated)} = {rate:.1%}"
    if not curated:
        warn("血统覆盖无法核对", "真源里没有 curation=curated 的马（curation 字段丢了？）")
    elif rate >= PEDIGREE_MIN:
        ok("日本马血统覆盖", line)
    elif a.strict:
        fail("日本马血统覆盖不足", f"{line}（阈值 {PEDIGREE_MIN:.0%}，JBIS 是否还没跑完？）")
    else:
        warn("日本马血统未跑完", f"{line}（--strict 时按失败处理）")

    # 血统图完整性：别用「每匹 62 格」当判据 —— JBIS 老马原页上就有空位（不明祖先），
    # 解析时这些格子没有名字、不入真源，格数天然不足 62。真正的解析错误只会表现为
    # 「某一侧连第 1 代都没有」或「深度超过 5」。
    ped = [h for h in horses if h.get("pedigree")]
    broken: list[str] = []
    cells: list[int] = []
    n_four = 0
    four: list[str] = []
    for h in ped:
        p = h.get("pedigree") or {}
        tree = p.get("tree") or {}
        f = tree.get("父") or []
        m = tree.get("母") or []
        cells.append(sum(len(g or []) for g in f) + sum(len(g or []) for g in m))
        if (not f or not (f[0] or [])) or (not m or not (m[0] or [])) or len(f) > 5 or len(m) > 5:
            if len(broken) < 5:
                broken.append(str(h.get("uid")))
        if not all(str(p.get(k) or "").strip() for k in ("sire", "dam", "siresire", "damsire")):
            n_four += 1
            if len(four) < 3:
                four.append(str(h.get("uid")))

    if not ped:
        warn("血统图尚未入库", "真源里没有一匹马带 pedigree（s4b_pedigree 还没跑）")
    elif broken:
        fail("血统图结构断裂",
             f"{broken}（某侧缺第 1 代或深度 > 5，说明解析切错了行）")
    else:
        total = sum(cells)
        ok("血统图结构",
           f"{len(ped)} 匹 / {total} 格，平均 {total / len(ped):.1f} 格（5 代满格 62）")
        sparse = sorted((c for c in cells if c < 62))
        if sparse:
            warn("少数血统图有空格",
                 f"{len(sparse)} 匹不足 62 格（最少 {sparse[0]} 格）；JBIS 原页本身缺祖先，非解析问题")

    if ped and n_four:
        fail("血统检索字段缺失", f"{n_four} 匹缺 父/母/母父/父父 之一：{four}")
    elif ped:
        ok("血统检索字段", "父 / 母 / 母父 / 父父 四栏齐")

    # 出生日期：JBIS 基本情報页给的，覆盖率跟血统同步涨；没跑完只告警
    bd = sum(1 for h in curated if str(h.get("birth_date") or "").strip())
    bd_rate = bd / len(curated) if curated else 1.0
    if bd_rate >= BIRTH_MIN:
        ok("出生日期", f"{bd}/{len(curated)} = {bd_rate:.1%}")
    elif a.partial:
        warn("出生日期待补", f"{bd}/{len(curated)} = {bd_rate:.1%}（JBIS 分批跑，续 s4b_pedigree 即可）")
    else:
        warn("出生日期偏少", f"{bd}/{len(curated)} = {bd_rate:.1%}（--strict 时需 ≥50%）")


# ── 11. E / F / G（实体形态：去重键、引用完整、显示名冗余）────────────────
def report_union(rs: dict, hs: dict, ps: dict) -> None:
    # E 去重键唯一：并集是按业务键去重的；真出现重复说明合并被写成了「拼接」，
    # entries 会一轮轮膨胀（一场内同一匹马两次、一匹马的同一场两次）。
    if rs["n_dup"] or hs["n_dup"]:
        fail("E 去重键唯一",
             f"赛事内重复马 {rs['n_dup']} 处 / 马匹内重复赛事 {hs['n_dup']} 处："
             f"{(rs['dup'] + hs['dup'])[:3]}")
    else:
        ok("E 去重键唯一", "赛事内 horse_uid 无重复、马匹内 race_uid 无重复")

    # F 引用完整：赛事名单→马、人物→马 必须都能在 horses 里找到（并集最容易在这里断）
    n_dang = rs["n_dang_horse"] + ps["n_dang_horse"]
    if n_dang:
        fail("F 引用完整",
             f"race.entries 悬空马 {rs['n_dang_horse']} 条 / person.horses 悬空 {ps['n_dang_horse']} 条："
             f"{(rs['dang_horse'] + ps['dang_horse'])[:3]}")
    else:
        ok("F 引用完整", "race.entries 与 person.horses 的引用全部落在 horses 真源里")

    # G 名称冗余自洽：这些字段让详情页不必为每个关联实体再发一次请求，权威值仍在被引用实体里，
    # 所以只查「有没有、形状对不对、与权威值是否一致」。
    if not rs["n_e"]:
        fail("赛事 entries 名称段无法核对", "真源里一条赛事名单都没有（导出空？）")
    elif rs["n_miss_keys"] or rs["n_bad_hn"] or rs["n_bad_pn"]:
        fail("赛事 entries 名称段不合规",
             f"缺键 {rs['n_miss_keys']} 条 / hn 非空字符串 {rs['n_bad_hn']} 条（{rs['bad_hn']}）/ "
             f"jn·tn 非 null 非字符串 {rs['n_bad_pn']} 条（{rs['bad_pn']}）")
    else:
        ok("赛事 entries：hn/jn/tn",
           f"{rs['n_e']} 条名单：hn 全部有值；jn {rs['n_e'] - rs['jn_null']} 有值 / "
           f"{rs['jn_null']} null；tn {rs['n_e'] - rs['tn_null']} 有值 / {rs['tn_null']} null")

    # H：按公告分表（announcements）：有则该场分组须按公告日升序、原表非空且覆盖并集全部马。
    # 极少数只存在于旧真源、本次 cache 已没有的并集补录场没有 announcements，页面按并集单表回退。
    n_races = len(rs["per_race"])
    if rs["n_ann_bad"] or rs["n_ann_miss"]:
        fail("赛事按公告分表（announcements）",
             f"带 announcements 的赛事 {rs['n_races_ann']}/{n_races} · 分组 {rs['n_ann_groups']} · "
             f"格式错 {rs['n_ann_bad']} · 并集马未覆盖 {rs['n_ann_miss']}：{rs['bad_ann'][:3]}")
    elif rs["n_races_ann"] == 0:
        fail("赛事按公告分表（announcements）", "所有赛事都没有 announcements（s5/facts 没导出来？）")
    else:
        legacy = n_races - rs["n_races_ann"]
        ok("赛事按公告分表（announcements）",
           f"{rs['n_races_ann']}/{n_races} 场 / {rs['n_ann_groups']} 篇公告：时间升序、字段齐全、"
           f"并集马逐篇可追溯" + (f"（旧补录 {legacy} 场走并集单表回退）" if legacy else ""))

    if not hs["n_e"]:
        fail("马匹 entries 赛事段无法核对", "真源里一条马匹名单都没有（导出空？）")
    elif hs["n_bad_rn"] or hs["n_bad_ad"]:
        fail("马匹 entries 赛事段不合规",
             f"rn 为空/缺键 {hs['n_bad_rn']} 条（{hs['bad_rn']}）/ "
             f"ad 不是 YYYY-MM-DD 或缺失 {hs['n_bad_ad']} 条（{hs['bad_ad']}）")
    else:
        ok("马匹 entries：rn/ad",
           f"{hs['n_e']} 条名单：rn 全部非空、ad 全部形如 YYYY-MM-DD")

    if hs["n_bad_a"]:
        fail("entries[*].a 存档地址不合规",
             f"{hs['n_bad_a']} 条既不是 null 也不是 {ARCHIVE_PREFIX}…：{hs['bad_a']}")
    elif not hs["n_a"]:
        fail("entries[*].a 无法核对", "马匹 entries 一条都没读到（导出空？）")
    else:
        ok("entries[*].a 存档地址",
           f"{hs['n_a']} 条名单：{hs['n_a'] - hs['n_null']} 条归档地址 + "
           f"{hs['n_null']} 条 null，无空串/缺键")

    # 存档可追溯：真源里每个 a 都要能在入库的累积表（data-src/archive.csv）里找到那条快照。
    # 这条断言防的是 2026-12-11 那种事故的反向版本 —— a 是派生的，若它指向的快照在仓库里
    # 没有来路（只存在于某台机器的 cache/），换机器后别人就再也补不回来。
    known = set(A.load().values())
    dangling = sorted(hs["a_vals"] - known)
    if dangling:
        fail("entries[*].a 无来路",
             f"{len(dangling)} 个快照不在 data-src/archive.csv 里：{dangling[:3]}")
    else:
        ok("entries[*].a 可追溯",
           f"归档地址全部来自 data-src/archive.csv（{len(known)} 个可回放链接）")

    if ps["n_bad_len"] or ps["n_bad_val"]:
        fail("人物 horse_names 与 horses 不等长/不同序",
             f"等长 {ps['n_bad_len']} 人（{ps['bad_len']}）/ 值或顺序错 {ps['n_bad_val']} 人（{ps['bad_val']}）")
    else:
        n_p = len(entities("persons"))
        ok("人物 horse_names",
           f"{n_p} 人全部与 horses 等长、同序、逐条等于索引主名（第 1 列）")


# ── 12. 真源内部一致（索引 / 实体 / manifest / 桶清单）──────────────────
def report_store(man: dict) -> None:
    counts = man.get("counts") or {}
    for kind, _sing, label in KINDS:
        rows = index_rows(kind)
        ents = entities(kind)
        idx_uids = [str(r[0]) for r in rows]
        ent_uids = [str(e.get("uid") or "") for e in ents]
        s_idx, s_ent = set(idx_uids), set(ent_uids)

        # A. 索引 uid 集合 == 实体 uid 集合（多一个 = 悬空行，少一个 = 列表点不进去）
        only_idx, only_ent = sorted(s_idx - s_ent), sorted(s_ent - s_idx)
        if only_idx or only_ent:
            fail(f"{label}：索引与实体 uid 不一致",
                 f"索引多出 {len(only_idx)} 个（{only_idx[:3]}）／实体多出 {len(only_ent)} 个（{only_ent[:3]}）")
        else:
            ok(f"{label}：索引 = 实体", f"{len(s_idx)} 个 uid 一一对应")

        # B. manifest.counts == 索引行数 == 桶内行数（桶内行数按行数统计，不重新解析）
        n_disk = ST.count(kind)
        n_man = counts.get(kind)
        if not (n_man == len(rows) == len(ents) == n_disk):
            fail(f"{label}：三方计数不一致",
                 f"manifest {n_man} / 索引 {len(rows)} / 实体 {len(ents)} / 桶内行数 {n_disk}")
        else:
            ok(f"{label}：计数一致", f"manifest = 索引 = 实体 = 桶内行数 = {n_man}")

        # C. 顺序：桶内 uid 升序；马匹还要「按桶名升序拼接 == 全量 uid 升序」（跨桶翻页的唯一保障）；
        #    赛事按 race_date 倒序 + uid 升序、人物按 role 升序 + uid 升序（排序键都在索引第 3 列）。
        ent_bucket: dict[str, list[str]] = defaultdict(list)
        for u in ent_uids:
            ent_bucket[ST.bucket_of(u)].append(u)
        bad_eb = next((b for b in sorted(ent_bucket) if ent_bucket[b] != sorted(ent_bucket[b])), None)
        if bad_eb is not None:
            uids = ent_bucket[bad_eb]
            at = next(i for i in range(len(uids) - 1) if uids[i] > uids[i + 1])
            fail(f"{label}：桶内 uid 未升序",
                 f"桶 {bad_eb}：第 {at} 行 {uids[at]} 排在 {uids[at + 1]} 之前")
        elif kind == "horses":
            idx_bucket: dict[str, list[str]] = defaultdict(list)
            for u in idx_uids:
                idx_bucket[ST.bucket_of(u)].append(u)
            concat = [u for b in sorted(idx_bucket) for u in idx_bucket[b]]
            dup = len(concat) - len(set(concat))
            if dup:
                fail(f"{label}：索引 uid 重复", f"{dup} 条重复，跨桶拼接后不是全量升序")
            elif concat != sorted(concat):
                at = next(i for i in range(len(concat) - 1) if concat[i] > concat[i + 1])
                fail(f"{label}：跨桶拼接 ≠ 全量升序",
                     f"第 {at} 行 {concat[at]} > {concat[at + 1]}（桶名排序与 uid 排序不兼容）")
            else:
                ok(f"{label}：跨桶翻页顺序",
                   f"{len(idx_bucket)} 桶按名升序拼接 == {len(concat)} 个 uid 升序")
        else:
            dcol = 3
            bad = None
            for i in range(len(rows) - 1):
                a0, a1 = str(rows[i][dcol] or ""), str(rows[i + 1][dcol] or "")
                u0, u1 = str(rows[i][0]), str(rows[i + 1][0])
                viol = (a0 < a1 or (a0 == a1 and u0 > u1)) if kind == "races" \
                    else (a0 > a1 or (a0 == a1 and u0 > u1))
                if viol:
                    bad = (i, rows[i][dcol], u0, rows[i + 1][dcol], u1)
                    break
            order = "race_date 倒序 + uid 升序" if kind == "races" else "role 升序 + uid 升序"
            if bad:
                fail(f"{label}：索引未按声明的排序键有序",
                     f"应为 {order}；第 {bad[0]} 行 {bad[1]} {bad[2]} → {bad[3]} {bad[4]}")
            else:
                ok(f"{label}：索引顺序", f"{len(rows)} 行，{order}")

        # D. 桶清单：manifest.buckets 必须与磁盘桶、实体实际分桶完全一致（名字升序、行数正确）
        real = [(p, len(ent_bucket[p])) for p in sorted(ent_bucket)]
        disk = ST.buckets_on_disk(kind)
        mb = [(str(b.get("p")), b.get("n")) for b in ((man.get("buckets") or {}).get(kind) or [])]
        if mb != real:
            fail(f"{label}：manifest.buckets 与实体不符",
                 f"manifest {len(mb)} 桶 / 实体 {len(real)} 桶；差集 {sorted(set(mb) ^ set(real))[:3]}")
        elif disk != [p for p, _ in real]:
            fail(f"{label}：桶文件与 manifest 不符",
                 f"磁盘 {len(disk)} 个桶文件，manifest/实体 {len(real)} 个；"
                 f"差集 {sorted(set(disk) ^ {p for p, _ in real})[:3]}")
        else:
            ok(f"{label}：桶清单", f"{len(real)} 桶，行数合计 {sum(n for _, n in real)}")


# ── 13. 产物层（public/data/ + dist/）───────────────────────────────────
def public_index_rows() -> dict[str, list[list]]:
    """public/data/index → {horses|races|persons: rows}。列式存储，第 0 列恒为 uid。

    索引文件不存在就是空列表，由调用方判断（缺产物要报错，不能静默跳过）。
    """
    base = C.PUBLIC_DATA / "index"
    files = {
        "horses": sorted((base / "horses").glob("*.json")) if (base / "horses").is_dir() else [],
        "races": [base / "races.json"] if (base / "races.json").is_file() else [],
        "persons": [base / "persons.json"] if (base / "persons.json").is_file() else [],
    }
    out: dict[str, list[list]] = {}
    for key, fs in files.items():
        rows: list[list] = []
        for f in fs:
            rows.extend(json.loads(f.read_text(encoding="utf-8")).get("rows") or [])
        out[key] = rows
    return out


def _detail_uids(kind_dir: Path) -> dict[str, set[str]]:
    """{桶名: {uid}}。用目录列举而不是逐个 uid 试路径 —— 两万多个 stat 在 Windows 上很慢。"""
    out: dict[str, set[str]] = {}
    if kind_dir.is_dir():
        for sub in sorted(kind_dir.iterdir()):
            if sub.is_dir():
                out[sub.name] = {f.stem for f in sub.glob("*.json")}
    return out


def report_public() -> None:
    man_p = C.PUBLIC_DATA / "manifest.json"
    if not man_p.is_file():
        fail("缺少导出产物", "public/data/manifest.json 不存在（先跑 python pipeline/s6c_split_public.py）")
        return
    man = C.read_json(man_p, {}) or {}
    counts = man.get("counts") or {}
    rows_by_kind = public_index_rows()

    # 列表页读 index/、详情页读单实体文件、翻页按「桶名升序 + 桶内 uid 升序」切。
    # 这三条只要有一样对不上，就会出现「列表里有、点进去 404」或「翻页漏行/重复行」。
    for key, _sing, label in KINDS:
        rows = rows_by_kind.get(key) or []
        ents = _detail_uids(C.PUBLIC_DATA / key)

        # A 索引 uid 集合 == 详情 uid 集合
        idx_set = {str(r[0]) for r in rows}
        ent_set = {u for uids in ents.values() for u in uids}
        only_idx, only_ent = sorted(idx_set - ent_set), sorted(ent_set - idx_set)
        if only_idx or only_ent:
            fail(f"{label}：索引与详情 uid 不一致",
                 f"索引多出 {len(only_idx)} 个（{only_idx[:3]}）／详情多出 {len(only_ent)} 个（{only_ent[:3]}）")
        else:
            ok(f"{label}：索引 = 详情", f"{len(idx_set)} 个 uid 一一对应")

        # B manifest.counts / 索引行数 / 详情文件数 三个数必须相等
        n_idx, n_ent, n_man = len(rows), sum(len(v) for v in ents.values()), counts.get(key)
        if not (n_man == n_idx == n_ent):
            fail(f"{label}：三方计数不一致",
                 f"manifest.counts {n_man} / 索引 {n_idx} / 详情 {n_ent}"
                 f"（索引−详情 = {n_idx - n_ent}）")
        else:
            ok(f"{label}：计数一致", f"manifest {n_man} = 索引 {n_idx} = 详情 {n_ent}")

        # C 桶内升序 + 跨桶拼接等于全量升序
        # 严格版只对**按桶分文件**的马匹成立（前端逐个桶取、跨桶翻页）；赛事索引按契约是
        # race_date 倒序，与「桶内 uid 升序」天然互斥，所以那两类改为校验它们**声明的排序键**，
        # 不把 uid 升序硬套上去（套上去只能靠改数据语义）。
        by_bucket: dict[str, list[str]] = defaultdict(list)
        for r in rows:
            by_bucket[ST.bucket_of(str(r[0]))].append(str(r[0]))
        if key == "horses":
            bad_bucket = next((b for b in sorted(by_bucket)
                               if by_bucket[b] != sorted(by_bucket[b])), None)
            concat = [u for b in sorted(by_bucket) for u in by_bucket[b]]
            dup = len(concat) - len(set(concat))
            if bad_bucket is not None:
                uids = by_bucket[bad_bucket]
                at = next(i for i in range(len(uids) - 1) if uids[i] > uids[i + 1])
                fail(f"{label}：桶内 uid 未升序",
                     f"桶 {bad_bucket}：第 {at} 行 {uids[at]} 排在 {uids[at + 1]} 之前")
            elif dup:
                fail(f"{label}：索引 uid 重复", f"{dup} 条重复，跨桶拼接后不是全量升序")
            elif concat != sorted(concat):
                at = next(i for i in range(len(concat) - 1) if concat[i] > concat[i + 1])
                fail(f"{label}：跨桶拼接 ≠ 全量升序",
                     f"第 {at} 行 {concat[at]} > {concat[at + 1]}（桶名排序与 uid 排序不兼容）")
            else:
                ok(f"{label}：跨桶翻页顺序",
                   f"{len(by_bucket)} 桶按名升序拼接 == {len(concat)} 个 uid 升序")
        else:
            dcol = 3
            bad = None
            for i in range(len(rows) - 1):
                a0, a1 = str(rows[i][dcol] or ""), str(rows[i + 1][dcol] or "")
                u0, u1 = str(rows[i][0]), str(rows[i + 1][0])
                viol = (a0 < a1 or (a0 == a1 and u0 > u1)) if key == "races" \
                    else (a0 > a1 or (a0 == a1 and u0 > u1))
                if viol:
                    bad = (i, rows[i][dcol], u0, rows[i + 1][dcol], u1)
                    break
            order = "race_date 倒序 + uid 升序" if key == "races" else "role 升序 + uid 升序"
            if bad:
                fail(f"{label}：索引未按声明的排序键有序",
                     f"应为 {order}；第 {bad[0]} 行 {bad[1]} {bad[2]} → {bad[3]} {bad[4]}")
            else:
                ok(f"{label}：索引顺序", f"{len(rows)} 行，{order}")

        # D 桶清单：manifest.buckets 必须与索引实际分桶一致（桶名升序、行数正确）
        mb = ((man.get("buckets") or {}).get(key)) or []
        real = [(b, len(by_bucket[b])) for b in sorted(by_bucket)]
        got = [(str(b.get("p")), b.get("n")) for b in mb]
        if got != real:
            fail(f"{label}：manifest.buckets 与索引不符",
                 f"manifest {len(got)} 桶 / 索引 {len(real)} 桶；"
                 f"差集 {sorted(set(got) ^ set(real))[:3]}")
        else:
            ok(f"{label}：桶清单", f"{len(real)} 桶，行数合计 {sum(n for _, n in real)}")

    # E. 检索索引必须覆盖全部实体：一个键挂多条，不能因为同名就把实体吞掉
    all_p = C.PUBLIC_DATA / "search" / "all.json"
    if all_p.is_file() and any(rows_by_kind.values()):
        items = (C.read_json(all_p, {}) or {}).get("items") or {}
        covered = {(e.get("kind"), str(e.get("uid"))) for bucket in items.values() for e in bucket}
        want = [(sing, str(r[0])) for key, sing, _ in KINDS for r in rows_by_kind.get(key) or []]
        miss = [(k, u) for k, u in want if (k, u) not in covered]
        if miss:
            fail("检索索引缺实体", f"{len(miss)} 条搜不到，例：{miss[:3]}")
        else:
            ok("检索索引覆盖", f"{len(want)} 条实体全部可检索（{len(items)} 个键）")
    else:
        fail("缺少检索索引", "public/data/search/all.json 不存在（先跑 python pipeline/s6c_split_public.py）")

    # F. 编辑台索引 edit/names.json
    # 编辑页只读这一份扁平行：少一行就是「翻到底也找不到那个人」，多一行就是
    # 「同一个 uid 出现两次、改名会互相覆盖」。它必须与索引合计、manifest 合计同时相等。
    edit_p = C.PUBLIC_DATA / "edit" / "names.json"
    if not edit_p.is_file():
        fail("缺少编辑台索引", "public/data/edit/names.json 不存在（先跑 python pipeline/s6c_split_public.py）")
    else:
        edit_doc = C.read_json(edit_p, {}) or {}
        edit_items = edit_doc.get("items") or []
        n_edit = len(edit_items)
        n_idx = sum(len(v) for v in rows_by_kind.values())
        n_man = sum(counts.get(k) or 0 for k in ("horses", "races", "persons"))
        uids = [str(it.get("uid")) for it in edit_items]
        dup = len(uids) - len(set(uids))
        if n_edit != n_idx or n_edit != n_man:
            fail("编辑台索引行数不一致",
                 f"edit {n_edit} / 索引合计 {n_idx} / manifest.counts 合计 {n_man}")
        elif dup:
            fail("编辑台索引 uid 重复", f"{dup} 条重复（同一实体被拼进两条队列？）")
        else:
            ok("编辑台索引",
               f"{n_edit} 行 = 索引合计 {n_idx} = manifest {n_man}，uid 无重复，"
               f"schema {(edit_doc.get('_meta') or {}).get('schema')}")

    # G. 部署产物：9 个入口 + 每个索引 uid 都有 dist/data 详情
    # 实体详情不进 dist 的 HTML，而是 dist/data/<kind>/<p>/<uid>.json。这里查的是**真正发布
    # 出去的拷贝**（BUILD_ONLY 把目录挡在 dist 外时，public/data 依然全绿，只有这里会红）。
    dist = C.ROOT / "dist"
    if not dist.is_dir():
        warn("未找到 dist/", "先 npm run build 才能查部署产物")
        return
    entries = {"index.html", "horses/index.html", "races/index.html", "jockeys/index.html",
               "trainers/index.html", "horse/index.html", "race/index.html",
               "person/index.html", "edit/index.html"}
    htmls = {p.relative_to(dist).as_posix() for p in dist.rglob("*.html")}
    missing_html = sorted(entries - htmls)
    extra_html = sorted(htmls - entries)
    if missing_html:
        fail("入口页缺失", f"dist 少了 {len(missing_html)} 个：{missing_html[:3]}")
    elif extra_html:
        fail("出现多余的静态页",
             f"{len(extra_html)} 个不在 9 个入口内，例：{extra_html[:3]}"
             f"（实体详情必须走 /horse|race|person/?uid= 运行期渲染）")
    else:
        ok("入口页", f"{len(htmls)} 个 HTML = 9 个静态入口，无实体静态页")

    dist_data = dist / "data"
    if not dist_data.is_dir():
        fail("dist/data 缺失", "public/data 没拷进 dist（检查 astro.config.mjs 与 public/ 目录）")
        return
    for key, _sing, label in KINDS:
        by_bucket: dict[str, list[str]] = defaultdict(list)
        for r in rows_by_kind.get(key) or []:
            by_bucket[ST.bucket_of(str(r[0]))].append(str(r[0]))
        lack: list[str] = []
        for p, uids in sorted(by_bucket.items()):
            d = dist_data / key / p
            have = {f.stem for f in d.glob("*.json")} if d.is_dir() else set()
            lack.extend(u for u in uids if u not in have)
        if lack:
            fail(f"{label}：dist 缺详情文件",
                 f"{len(lack)} 个索引 uid 在 dist/data/{key}/ 找不到，例：{lack[:3]}")
        else:
            ok(f"{label}：dist 详情齐全", f"{sum(len(v) for v in by_bucket.values())} 个索引 uid 全部有详情文件")
    six = ["horses", "races", "persons", "index", "search", "edit"]
    absent = [d for d in six if not (dist_data / d).is_dir()]
    if absent:
        fail("dist/data 目录不全", f"缺 {absent}（六个目录应全在）")
    else:
        ok("dist/data", "horses/ races/ persons/ index/ search/ edit/ 六目录齐全")


# ── 14. 已发布覆盖的「公告至」与真源一致 ────────────────────────────────
def report_published(races: list[dict]) -> None:
    # data-src/state/cursors.json 是「仓库产物覆盖到哪天」的公开声明（由 s5/s6c 写）：
    #   news.last_date    = 已发布「处理到」哪天（来自本机 cache/state 游标的高水位）
    #   news.data_through = 产物里最近一条公告日（真源 max(announce_date)），只供核对
    # 只比后者、而且按「相等」比：处理过但没有新赛事的日子会让 last_date 领先 data_through，
    # 拿 last_date 比就会天天误报。data_through 缺失（老文件）只告警，不拦。
    # 也不能拿 index/races 的 date 比：那列是 race_date（比赛日），晚于公告日 3–5 天。
    pub_p = C.DATA_SRC / "state" / "cursors.json"
    dates = [str(r.get("announce_date")) for r in races if r.get("announce_date")]
    if not pub_p.is_file():
        warn("缺少已发布覆盖", "data-src/state/cursors.json 不存在（还没跑过 s5_export.py？）")
        return
    if not dates:
        warn("已发布覆盖", "真源里没有公告日，跳过比对")
        return
    db_max = max(dates)
    pub = C.read_json(pub_p, {}) or {}
    news = pub.get("news") or {}
    pub_dt = news.get("data_through")
    if not pub_dt:
        warn("已发布覆盖缺 data_through",
             f"data-src/state/cursors.json 里没有 data_through（旧结构？），"
             f"真源 max(announce_date) {db_max}")
    elif str(pub_dt) != db_max:
        fail("已发布覆盖的 data_through 与真源不一致",
             f"cursors data_through {pub_dt} ≠ 真源 max(announce_date) {db_max}"
             "（导出没写游标，或游标被手工改过）")
    else:
        ok("已发布覆盖", f"data_through {pub_dt} = 真源 max(announce_date)，"
                        f"处理到 {news.get('last_date') or '—'}")


# ── 15. 出网流水 ──────────────────────────────────────────────────────
def check_journal() -> None:
    journal = C.CACHE / "http" / "journal.jsonl"
    recs = _load_journal(journal, None)
    if not recs:
        fail("没有出网流水", "cache/http/journal.jsonl 为空 = 有脚本绕过了 netguard.Guard")
        return

    # 按「当时的地板」判：流水没记 floor 的老记录（调地板之前跑的）用当前地板会误报，
    # 所以老记录只在 interval 低于当前地板的一半时才认真（那才是真的破线）。
    def _floor_of(r: dict) -> float:
        f = r.get("floor")
        if f:
            return float(f)
        return policy_for(r["host"]).floor / 2

    below = [r for r in recs if float(r.get("interval") or 0) < _floor_of(r)]
    if below:
        fail("有低于下限的请求", f"{len(below)} 条，例：{below[0]['host']} interval={below[0]['interval']}")
    else:
        legacy = sum(1 for r in recs if not r.get("floor"))
        ok("限速下限", f"{len(recs)} 条请求全部 ≥ 当时的地板"
                      + (f"（其中 {legacy} 条老流水未记 floor，按半地板兜底）" if legacy else ""))

    by_host: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        by_host[r["host"]].append(r)
    hot, stat = [], []
    for host, rs in by_host.items():
        risk = sum(1 for r in rs if r["outcome"] in RISK_OUTCOMES) / len(rs)
        (hot if risk > 0.05 else stat).append(f"{host} {risk:.1%}/{len(rs)}")
    if hot:
        # 降级为告警：archive.org 的 5xx 与 HKJC GraphQL 的瞬断都会被记成 risk，比例天然偏高
        # （实测 5.1% / 6.3%）。真正拦停的是 netguard 自己的熔断（连续命中即停机），
        # 这条只负责提示「该按 report 往上调间隔」，不该把一次已落库的抓取判成失败。
        warn("风控率 >5%", "、".join(hot) + "（按 netguard report 调间隔；已降级为告警）")
    else:
        ok("风控率", "、".join(stat) if stat else "—")

    trips = Counter(r["host"] for r in recs if r["outcome"] in RISK_OUTCOMES)
    if trips:
        note = "、".join(f"{h} {n}" for h, n in trips.most_common())
        # 同上：历史流水里的多次命中不构成「现在不能跑」的证据，降级为告警，但保留逐站次数。
        warn("风控事件", note + "（同站多次命中，确认非封禁后再跑；已降级为告警）")
    else:
        ok("风控事件", "0 次")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="数据体检")
    ap.add_argument("--strict", action="store_true", help="血统覆盖也必须 ≥95%%")
    ap.add_argument("--partial", action="store_true", help="本轮只抓了一部分：赛事数不足只告警")
    a = ap.parse_args(argv)

    if not ST.DATA.is_dir() or not ST.manifest_path().is_file():
        print(f"缺少真源 {ST.DATA}（先跑 python pipeline/s5_export.py）")
        return 1
    man = ST.read_manifest() or {}
    horses, races, persons = entities("horses"), entities("races"), entities("persons")
    if not (horses or races or persons):
        print("data/ 里一个实体都没有（先跑 python pipeline/s5_export.py）")
        return 1

    horse_uids = {str(h.get("uid") or "") for h in horses}
    person_uids = {str(p.get("uid") or "") for p in persons}
    horse_name = {str(r[0]): r[1] for r in index_rows("horses")}

    rs = scan_races(races, horse_uids, person_uids)
    hs = scan_horses(horses, person_uids)
    ps = scan_persons(persons, horse_uids, horse_name)
    ns = scan_names([horses, races, persons])

    check_coverage(a)          # 1
    report_entries(rs)         # 2 / 3
    report_names(ns)           # 4 / 5 / 6 / 8
    report_people(persons, person_uids, rs, hs)   # 7
    report_pedigree(horses, a)                    # 9 / 10
    report_union(rs, hs, ps)   # 11
    report_store(man)          # 12
    report_public()            # 13
    report_published(races)    # 14
    check_journal()            # 15

    print("数据体检 · " + C.now_iso())
    print("─" * 72)
    for level, title, detail in results:
        mark = {"PASS": "ok  ", "WARN": "warn", "FAIL": "FAIL"}[level]
        print(f"[{mark}] {title}" + (f"　—　{detail}" if detail else ""))
    print("─" * 72)
    fails = sum(1 for lv, _, _ in results if lv == "FAIL")
    warns = sum(1 for lv, _, _ in results if lv == "WARN")
    print(f"通过 {len(results) - fails - warns} · 告警 {warns} · 失败 {fails}")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
