#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""facts · 把 S3 / S4 的 CSV 读成一份内存事实表（取代原来的 sqlite 工作库）

为什么不再要 sqlite
    2026-12 之前链路是 `s3/s4 → cache/*.csv → build_db.py → cache/maming.sqlite → s5_export`。
    那个库从头到尾只被 s5 用来做十几条「全表扫一遍」的查询，却带来三个真实成本：
      · 每次都要重建 90 MB 的二进制库（不入库、不可 diff、跨机器不可比）；
      · s5 的派生逻辑只能写在 SQL 字符串里，改一列要同时动 schema.sql + build_db + s5；
      · 数据真源因此变成了「库」，而库丢了就等于数据丢了（cold start 还要 carry 兜底）。
    P4 之后真源是 `data/`（分桶 JSONL），s5 只负责「把 CSV 组装成实体」。
    CSV 仍然是阶段之间的契约（AGENTS §3：阶段之间只通过文件传递），本模块就是
    **唯一**把 CSV 读成事实的地方 —— 别再在 s5 里零散 read_csv。

口径来源
    装载规则逐条照搬自旧的 build_db.py（表结构见 db/schema.sql 的历史版本），
    包括那些看起来多余的小动作：
      · race.attach_url 不在 races.csv 里，按 article_url 反查 cache/docs/manifest.csv；
      · jbis_profile.csv 比公告更权威（生年月日 / 毛色 / 性别），有就覆盖 horses.csv；
      · pedigree_meta 只登记**真的抓到血统页**（cache/pedigree/{id}.json 里有 tree）的马；
      · 空串一律进 None（as_text），磅重用 float、场次/名次用 int。
    任何一条改了，产物就会跟着变字节 —— 改之前先想清楚为什么。

排序（实体字节的稳定性全靠它）
    · races   ：race_date DESC, race_uid 升序（列表页倒序翻页）
    · horses  ：horse_uid 升序
    · persons ：role 升序, person_uid 升序
    · entries ：race_uid 升序, saddle_no 升序
    · names   ：is_primary DESC, decided_at DESC（主名优先，同日取后定稿的）
    · pedigree：horse_uid, side, depth, idx
    Python 的 sort 是稳定排序，同一份输入连跑两次的字节必须完全一致。

用法
    import facts
    F = facts.load()                 # 一次装载，全部视图都是现成的
    F.races / F.horses / F.persons / F.names / F.entries_by_race / ...
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C
import archive_store as A


# ── 类型转换（与旧 build_db 逐字一致，空串 → None）──────────────────────
def as_text(v: Any) -> str | None:
    v = (v or "").strip() if isinstance(v, str) else v
    return v or None


def as_int(v: Any) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def as_float(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _dedupe(rows: list[dict], key: tuple[str, ...]) -> list[dict]:
    """按主键去重，等价旧库的 `INSERT OR REPLACE`。

    注意 REPLACE 语义：重复键会**先删后插**，所以那条记录跑到最后（rowid 变大）。
    这不是学究气 —— 名单里有几张 (race_uid, horse_uid) 重复的脏行，鞍号又都是空，
    `ORDER BY saddle_no` 拿不到区分度，最终顺序就取决于插入序；用「保留第一次出现」
    的去重会让这些赛事的 entry 顺序整体漂移，产物跟着变字节。
    """
    out: dict[tuple, dict] = {}
    for r in rows:
        k = tuple(r.get(c) for c in key)
        if k in out:
            del out[k]
        out[k] = r
    return list(out.values())


def build_names(name_rows: list[dict], alias_rows: list[dict]) -> dict[tuple[str, str], dict]:
    """name + entity_alias → { (type, uid): {original,en,hk,sc,own,alias[],variants[]} }

    同一栏可以有多行：主名一行，其余是同一个人的其他写法（归一后并进来的）。
    主名按 is_primary DESC 先取，剩下的进 `variants` —— 检索要吃全部写法，
    页面只显示主名，人物页把 variants 列成「其他写法」。
    """
    out: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"original": None, "en": None, "hk": None, "sc": None, "own": None,
                 "alias": [], "variants": []}
    )
    rows = sorted(name_rows, key=lambda r: str(r.get("decided_at") or ""), reverse=True)
    rows.sort(key=lambda r: -(as_int(r.get("is_primary")) or 0))
    for r in rows:
        key = (str(r.get("entity_type") or ""), str(r.get("entity_uid") or ""))
        field = as_text(r.get("field"))
        value = as_text(r.get("value"))
        if field not in ("original", "en", "hk", "own", "ja") or not value:
            continue
        if field == "ja":
            # 日文名只作「其他写法」：不进主名位，不占 names 的顶层栏
            if any(C.fold_name(v["value"]) == C.fold_name(value) for v in out[key]["variants"]):
                continue
            out[key]["variants"].append({"field": "ja", "value": value})
            continue
        if not out[key].get(field):
            out[key][field] = value
            continue
        if value != out[key][field]:
            # 字符级差异（`O’Brien` / `O'Brien`、全角空格）不是「另一种写法」，是同一个名字的
            # 不同码位 —— `fold_name` 已经把它们当同一个（SCHEMA §2.1.1）。只有折不动
            # （`A P O'Brien` ≠ `Aidan O'Brien`）才是真异写，才进 variants。
            fv, fp = C.fold_name(value), C.fold_name(out[key][field])
            if fv == fp or any(C.fold_name(v["value"]) == fv for v in out[key]["variants"]):
                continue
            out[key]["variants"].append({"field": field, "value": value})
    for r in sorted(alias_rows, key=lambda r: (str(r.get("entity_type") or ""),
                                               str(r.get("entity_uid") or ""),
                                               as_int(r.get("seq")) or 0)):
        key = (str(r.get("entity_type") or ""), str(r.get("entity_uid") or ""))
        out[key]["alias"].append({"text": as_text(r.get("text")), "note": as_text(r.get("note"))})
    for names in out.values():
        # 主名（或另一主名栏）已有的写法不再重复列进「其他写法」
        mains = {C.fold_name(names[k]) for k in ("original", "en", "hk", "own") if names.get(k)}
        if mains:
            names["variants"] = [v for v in names["variants"]
                                 if C.fold_name(v["value"]) not in mains]
        names["sc"] = C.simplified(names["hk"])
    return out


def load(with_pedigree: bool = True) -> "Facts":
    """装载全部事实。with_pedigree=False 时跳过血统（调试用，省几秒）。"""
    return Facts(with_pedigree=with_pedigree)


class Facts:
    """一次装载、多次查询。属性都是普通 list / dict，没有隐藏查询。"""

    def __init__(self, with_pedigree: bool = True) -> None:
        # ── 赛事 ──────────────────────────────────────────────────────
        race_rows = _dedupe(C.read_csv(C.RACES_CSV), ("race_uid",))
        for r in race_rows:
            r["race_uid"] = as_text(r.get("race_uid"))
        race_rows = [r for r in race_rows if r["race_uid"]]
        # 附件直链：races.csv 里没有这一列（S3 只管解析，附件地址在 S2 的 manifest 里）。
        # 按 article_url 反查 —— 一篇公告对应一个附件，同一篇公告拆出的每一场都该带上它。
        self.doc_meta = {m["race_uid"]: m for m in C.read_csv(C.DOCS / "manifest.csv")
                         if m.get("race_uid")}
        # article_url → 该篇公告的元数据（一份公告一条 manifest 行，article_url 唯一）
        self.doc_by_url: dict[str, dict] = {}
        for m in sorted(self.doc_meta.values(), key=lambda x: str(x.get("race_uid") or "")):
            u = as_text(m.get("article_url"))
            if u and u not in self.doc_by_url:
                self.doc_by_url[u] = {
                    "title": as_text(m.get("title")) or "",
                    "announce_date": as_text(m.get("announce_date")) or "",
                    "attach_url": as_text(m.get("attach_url")) or "",
                }
        man_attach = {as_text(m.get("article_url")): as_text(m.get("attach_url"))
                      for m in self.doc_meta.values() if m.get("article_url")}
        self.races: list[dict] = []
        for r in race_rows:
            art = as_text(r.get("article_url"))
            self.races.append({
                "race_uid": r["race_uid"],
                "announce_date": as_text(r.get("announce_date")) or "",
                "race_date": as_text(r.get("race_date")),
                "race_time": as_text(r.get("race_time")),
                "session": as_text(r.get("session")),
                "grade": as_text(r.get("grade")),
                "grade_cn": as_text(r.get("grade_cn")),
                "venue": as_text(r.get("venue")),
                "venue_country": as_text(r.get("venue_country")),
                "course": as_text(r.get("course")),
                "distance": as_text(r.get("distance")),
                "surface": as_text(r.get("surface")),
                "article_url": art,
                "attach_url": man_attach.get(art) if art else None,
                "first_seen_at": as_text(r.get("parsed_at")) or C.now_iso(),
            })
        # 列表页倒序：同一天内按 uid 升序定序（稳定排序，同一份 CSV 两次结果一致）
        self.races.sort(key=lambda r: r["race_uid"])
        self.races.sort(key=lambda r: r["race_date"] or "", reverse=True)

        # ── 马匹 ──────────────────────────────────────────────────────
        horse_rows = _dedupe(C.read_csv(C.CACHE / "horses.csv"), ("horse_uid",))
        self.horses: list[dict] = []
        for r in horse_rows:
            uid = as_text(r.get("horse_uid"))
            if not uid:
                continue
            self.horses.append({
                "horse_uid": uid,
                "birth_year": as_int(r.get("birth_year")),
                "birth_date": as_text(r.get("birth_date")),
                "sex": as_text(r.get("sex")),
                "color": as_text(r.get("color")),
                "country_code": as_text(r.get("country_code")),
                "origin_basis": as_text(r.get("origin_basis")),
                "status": as_text(r.get("status")),
                "curation": as_text(r.get("curation")) or "pending",
            })
        # JBIS 基本情報比公告更权威也更细（生年月日 / 毛色 / 性別），有就覆盖公告推出来的
        # 周年级字段 —— 这是数据来源优先级，不是业务判断。
        by_uid = {h["horse_uid"]: h for h in self.horses}
        for p in C.read_csv(C.CACHE / "jbis_profile.csv"):
            h = by_uid.get(as_text(p.get("horse_uid")) or "")
            if not h:
                continue
            # JBIS 基本情報的骟马写作「セ」（セン），与「騸」同义，一并折成 G
            sex = {"牡": "M", "牝": "F", "騸": "G", "セ": "G"}.get((p.get("sex_jp") or "")[:1], "")
            h["birth_date"] = as_text(p.get("birth_date")) or h["birth_date"]
            h["color"] = as_text(p.get("color")) or h["color"]
            h["sex"] = sex or h["sex"]
            h["birth_year"] = as_int((p.get("birth_date") or "")[:4]) or h["birth_year"]
        self.horses.sort(key=lambda h: h["horse_uid"])

        # ── 人物 ──────────────────────────────────────────────────────
        person_rows = _dedupe(C.read_csv(C.CACHE / "persons.csv"), ("person_uid",))
        self.persons: list[dict] = []
        for r in person_rows:
            uid = as_text(r.get("person_uid"))
            if not uid:
                continue
            self.persons.append({
                "person_uid": uid,
                "role": as_text(r.get("role")) or "jockey",
                "country_code": as_text(r.get("country_code")),
                "nationality_basis": as_text(r.get("nationality_basis")),
            })
        self.persons.sort(key=lambda p: p["person_uid"])
        self.persons.sort(key=lambda p: p["role"])

        # ── 名单 ──────────────────────────────────────────────────────
        entry_rows = _dedupe(C.read_csv(C.ENTRIES_CSV), ("race_uid", "horse_uid"))
        entries: list[dict] = []
        for e in entry_rows:
            ruid, huid = as_text(e.get("race_uid")), as_text(e.get("horse_uid"))
            if not (ruid and huid):
                continue
            entries.append({
                "race_uid": ruid,
                "horse_uid": huid,
                "no": as_int(e.get("saddle_no")),
                "draw": as_int(e.get("draw")),
                "gear": as_text(e.get("gear")),
                "jockey_uid": as_text(e.get("jockey_uid")),
                "trainer_uid": as_text(e.get("trainer_uid")),
                "lb": as_float(e.get("lb")),
                "claim": as_float(e.get("claim_lb")),
                "rating": as_int(e.get("rating")),
                "sex": as_text(e.get("sex")),
                "age": as_int(e.get("age")),
                # 这条名单出自哪一篇公告（多篇公告并成同一场时，各条仍记自己的那篇）
                "doc_url": as_text(e.get("doc_url")),
            })
        # (race_uid, saddle_no) 升序；saddle_no 为空的排在后面（None 不能参与比较）
        entries.sort(key=lambda e: (e["race_uid"], e["no"] is None, e["no"] or 0))
        self.entries = entries
        self.entries_by_race: dict[str, list[dict]] = defaultdict(list)
        self.entries_by_horse: dict[str, list[dict]] = defaultdict(list)
        for e in entries:
            self.entries_by_race[e["race_uid"]].append(e)
            self.entries_by_horse[e["horse_uid"]].append(e)

        # 逐篇公告的原始名单（s3 产出，并集前）：同一匹马同时出现在報名表与正式表时，
        # entries.csv 只会留一行（doc_url 只记其中一篇）；赛事页按公告分表展示要靠这份。
        # 旧 cache 没有这个文件时留空，s5/前端各自退回并集单表。
        self.doc_entries: list[dict] = []
        self.doc_entries_by_race: dict[str, list[dict]] = defaultdict(list)
        for e in _dedupe(C.read_csv(C.DOC_ENTRIES_CSV), ("race_uid", "doc_url", "horse_uid")):
            ruid, du, huid = (as_text(e.get("race_uid")), as_text(e.get("doc_url")),
                              as_text(e.get("horse_uid")))
            if not (ruid and du and huid):
                continue
            row = {
                "race_uid": ruid,
                "horse_uid": huid,
                "no": as_int(e.get("saddle_no")),
                "draw": as_int(e.get("draw")),
                "gear": as_text(e.get("gear")),
                "jockey_uid": as_text(e.get("jockey_uid")),
                "trainer_uid": as_text(e.get("trainer_uid")),
                "lb": as_float(e.get("lb")),
                "claim": as_float(e.get("claim_lb")),
                "rating": as_int(e.get("rating")),
                "sex": as_text(e.get("sex")),
                "age": as_int(e.get("age")),
                "doc_url": du,
            }
            self.doc_entries.append(row)
            self.doc_entries_by_race[ruid].append(row)

        # ── 名称 / 简称 ───────────────────────────────────────────────
        self.names = build_names(C.read_csv(C.NAMES_CSV), C.read_csv(C.ALIASES_CSV))

        # ── 存档地址 ──────────────────────────────────────────────────
        # 来源是**两份合表**：本机 `cache/archive.csv`（抓取过程）+ 入库的
        # `data-src/archive.csv`（累积事实）。只读本机那份的话，换机器/CI 就会把
        # 别人的归档地址写成 null —— 2026-12-11 实测 2,057 → 847，见 archive_store.py。
        self.archive: dict[str, str] = A.load()

        # ── 血统 ──────────────────────────────────────────────────────
        self.ped_nodes: dict[str, dict[str, dict[int, dict[int, dict]]]] = defaultdict(
            lambda: {"父": defaultdict(dict), "母": defaultdict(dict)})
        self.ped_meta: dict[str, dict] = {}
        self.jbis: dict[str, dict] = {}
        if with_pedigree:
            self._load_pedigree()

    # ── 血统装载（只有 s5 需要，单独一段免得主流程太长）─────────────────
    def _load_pedigree(self) -> None:
        rows = sorted(C.read_csv(C.CACHE / "pedigree.csv"),
                      key=lambda r: (str(r.get("horse_uid") or ""), str(r.get("side") or ""),
                                     as_int(r.get("depth")) or 0, as_int(r.get("idx")) or 0))
        for r in rows:
            uid, side, depth, idx = (as_text(r.get("horse_uid")), as_text(r.get("side")),
                                     as_int(r.get("depth")), as_int(r.get("idx")))
            if not (uid and side in ("父", "母") and depth and idx is not None):
                continue
            node: dict[str, Any] = {"n": as_text(r.get("name"))}
            if as_text(r.get("sex")):
                node["s"] = as_text(r.get("sex"))
            if as_int(r.get("birth_year")):
                node["y"] = as_int(r.get("birth_year"))
            # 深代（4-5 代）只留名字与生年：62 格全塞毛色/ID 会让分片从 22 MB 涨到 30 MB 以上
            if depth <= 3:
                if as_text(r.get("color")):
                    node["c"] = as_text(r.get("color"))
                if as_text(r.get("jbis_id")):
                    node["id"] = as_text(r.get("jbis_id"))
            self.ped_nodes[uid][side][depth][idx] = node

        self.jbis = {as_text(r.get("horse_uid")) or "": r for r in C.read_csv(C.JBIS_CSV)}
        for jb in C.read_csv(C.JBIS_CSV):
            uid, jid = as_text(jb.get("horse_uid")), as_text(jb.get("jbis_id"))
            if not (uid and jid):
                continue
            ped_json = C.read_json(C.CACHE / "pedigree" / f"{jid}.json", {}) or {}
            # 只登记真的抓到了血统页的马：只有 id 没有格子的不进 meta，
            # 否则页面上会出现「血统已接入但整张图空白」的假象
            if not ped_json.get("tree"):
                continue
            self.ped_meta[uid] = {
                "horse_uid": uid, "jbis_id": jid,
                "fno": as_text(ped_json.get("fno")),
                "cross": as_text(ped_json.get("cross")),
                "fetched_at": as_text(jb.get("fetched_at")) or C.now_iso(),
            }

    # ── 派生视图（s5 反复要用的几个映射，放这里省得它自己再算一遍）───────
    def horses_by_person(self) -> dict[str, set[str]]:
        out: dict[str, set[str]] = defaultdict(set)
        for e in self.entries:
            for k in ("jockey_uid", "trainer_uid"):
                if e[k]:
                    out[e[k]].add(e["horse_uid"])
        return out

    def announce_dates(self) -> list[str]:
        """出现过的公告日（去重升序）。覆盖闸与空洞提示共用这一份，免得各算一遍口径不一。"""
        return sorted({r["announce_date"] for r in self.races if r["announce_date"]})

    def counts(self) -> dict[str, int]:
        return {"races": len(self.races), "horses": len(self.horses),
                "persons": len(self.persons), "entries": len(self.entries)}


def main() -> int:
    """自检：装载一遍并打印计数（不写任何文件）。"""
    F = load()
    c = F.counts()
    print(f"赛事 {c['races']:,} · 马 {c['horses']:,} · 人 {c['persons']:,} · 名单 {c['entries']:,}")
    print(f"名称 {len(F.names):,} 个实体 · 存档 {len(F.archive):,} 条 · "
          f"血统页 {len(F.ped_meta):,} 匹 · 血统格 {sum(len(d) for n in F.ped_nodes.values() for d in n.values()):,}")
    print(f"公告日 {len(F.announce_dates())} 天（{F.announce_dates()[0]} ~ {F.announce_dates()[-1]}）"
          if F.announce_dates() else "公告日：无")
    return 0


if __name__ == "__main__":
    sys.exit(main())
