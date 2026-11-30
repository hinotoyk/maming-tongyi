#!/usr/bin/env python3
"""S5 · 导出站点数据 → public/data/

输入  cache/maming.sqlite（事实表 + name + entity_alias）+ cache/jbis.csv（血统）+ 覆盖层
输出
  public/data/manifest.json          版本 / 生成时间 / 计数 / curation 覆盖 / 分片数
  public/data/horses/shard-000.json  每片 500
  public/data/races/shard-000.json
  public/data/persons/shard-000.json
  public/data/search/all.json        名称检索索引（给索引页客户端搜索）
  public/data/search/name-XXXX.json  按词首字符分片（每个首字一片，十六进制码位命名）
  public/data/search/index.json      首字 → 分片文件

口径（SCHEMA.md §4）：
  · 一实体一 URL 不变，但**存储分片**：2 万个碎文件会拖死 Windows 文件系统与 git 索引。
  · 每个文件带 `_meta`（schema / updated / count），裸数组无法判断新旧。
  · `sc` 在这一步现算（不落库），永远跟着 hk 走。
  · `curation` 的覆盖范围必须进 manifest —— 哪些地区校过、哪些没校，公开可查。

用法：python pipeline/s5_export.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import zlib
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as C

SHARD_SIZE = 500
# 分页行的加权轮转顺序：curated 马 / 其他马 / 赛事 / 骑手 / 练马师。
# 与 src/lib/data.ts 的 WEIGHTS 一一对应；两边不一致会导致首屏与第 1 页不是同一批行。
WEIGHTS = (3, 2, 1, 1, 1)
SCHEMA = "names/v3"
ROLE_CN = {"jockey": "骑手", "trainer": "练马师"}
COUNTRY_CN = {
    "JPN": "日本", "USA": "美国", "CAN": "加拿大", "GBR": "英国", "IRL": "爱尔兰",
    "FRA": "法国", "DEU": "德国", "ITA": "意大利", "ESP": "西班牙", "AUS": "澳洲",
    "NZL": "新西兰", "ZAF": "南非", "BRA": "巴西", "ARG": "阿根廷", "CHL": "智利",
    "PER": "秘鲁", "URY": "乌拉圭", "KOR": "韩国", "SGP": "新加坡", "HKG": "中国香港",
    "CHN": "中国内地", "ARE": "阿联酋", "TUR": "土耳其", "SWE": "瑞典", "DNK": "丹麦",
    "NOR": "挪威", "FIN": "芬兰", "POL": "波兰", "CZE": "捷克", "HUN": "匈牙利",
    "AUT": "奥地利", "CHE": "瑞士", "BEL": "比利时", "NLD": "荷兰", "RUS": "俄罗斯",
    "IND": "印度", "MYS": "马来西亚",
}
SEX_CN = {"M": "雄", "F": "雌", "G": "骟"}


def q(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute(sql, args).fetchall()


def _digest(body) -> str:
    """内容的稳定指纹：排序序列化后取前 16 位。
    用来判断「这个文件跟上一次是不是真的同一个东西」，好让 _meta.updated 只在
    内容变化时前进（否则每天固定重写全部产物，git 里全是噪声）。"""
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def shrink_guard(out, db_counts: dict[str, int], floor: float = 0.8) -> str | None:
    """数据集断崖式缩水就拒绝导出。返回错误文案，None = 放行。

    为什么需要这道闸：导出是「按当前库全量重写 public/data」，库里少了它就跟着少，
    没有第二次机会。2026-11-30 的线上事故就是这么发生的——CI 全新 checkout 里
    `cache/` 是空的，s3 只能解析当天 2 篇公告，build_db 于是按「全部数据 = 10 场」
    建库，s5 忠实地把 61 个分片删到 6 个、search/all.json 从 56 万行砍到 9 千行。

    阈值取 0.8：正常去重最狠的一次是 −3.2%（2,883 → 2,791 场），离 20% 还很远；
    真要做大规模删减，用 --allow-shrink 显式放行。
    """
    prev = C.read_json(out / "manifest.json", default=None)
    if not isinstance(prev, dict):
        return None                                  # 首次导出，没有可比基线
    old = prev.get("counts") or {}
    bad = []
    for key, label in (("races", "赛事"), ("horses", "马匹"), ("persons", "人物")):
        before, after = old.get(key), db_counts.get(key)
        if not isinstance(before, int) or before <= 0 or not isinstance(after, int):
            continue
        if after < before * floor:
            bad.append(f"  · {label}：{before:,} → {after:,}（−{100 - after * 100 / before:.0f}%）")
    if not bad:
        return None
    return ("✗ 拒绝导出：本次数据比上次 manifest 少了 20% 以上，像是库里缺了历史数据\n"
            + "\n".join(bad)
            + "\n  排查：cache/docs 是否为空？s3 是否只解析了当天几篇？\n"
              "  确认是有意删减（去重、清洗）再加 --allow-shrink 重跑。")


def build_names(conn: sqlite3.Connection) -> dict[tuple[str, str], dict]:
    """name + entity_alias → { (type, uid): {original,en,hk,sc,own,alias[],variants[]} }

    同一栏可以有多行：主名一行，其余是同一个人的其他写法（归一后并进来的）。
    主名按 is_primary DESC 先取，剩下的进 `variants`——检索要吃全部写法，
    页面只显示主名，人物页把 variants 列成「其他写法」。
    """
    out: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"original": None, "en": None, "hk": None, "sc": None, "own": None,
                 "alias": [], "variants": []}
    )
    for r in q(conn, "SELECT * FROM name ORDER BY is_primary DESC, decided_at DESC"):
        key = (r["entity_type"], r["entity_uid"])
        field = r["field"]
        if field not in ("original", "en", "hk", "own"):
            continue
        if not out[key].get(field):
            out[key][field] = r["value"]
            continue
        if r["value"] != out[key][field]:
            out[key]["variants"].append({"field": field, "value": r["value"]})
    for r in q(conn, "SELECT * FROM entity_alias ORDER BY entity_type, entity_uid, seq"):
        out[(r["entity_type"], r["entity_uid"])]["alias"].append({"text": r["text"], "note": r["note"] or None})
    for names in out.values():
        names["sc"] = C.simplified(names["hk"])
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="S5 · 导出分片 + manifest + 搜索索引")
    ap.add_argument("--quiet", action="store_true", help="只打印结果行")
    ap.add_argument("--char-shards", action="store_true",
                    help="额外生成按首字分片的 search/name-*.json（体积翻倍，默认关）")
    ap.add_argument("--allow-shrink", action="store_true",
                    help="允许数据比上次 manifest 少 20%% 以上（去重/清洗时用）")
    a = ap.parse_args(argv)
    char_shards = a.char_shards
    if not C.SQLITE.exists():
        print(f"缺少 {C.SQLITE}（先跑 python pipeline/build_db.py）")
        return 1

    conn = sqlite3.connect(C.SQLITE)
    # 先查断崖，再动 public/data —— 下面的写入会删旧分片，闸必须在前面
    db_counts = {t: q(conn, f"SELECT COUNT(*) AS c FROM {t}")[0]["c"]
                 for t in ("race", "horse", "person")}
    db_counts = {"races": db_counts["race"], "horses": db_counts["horse"],
                 "persons": db_counts["person"]}
    if not a.allow_shrink:
        err = shrink_guard(C.PUBLIC_DATA, db_counts)
        if err:
            print(err)
            return 1
    names = build_names(conn)

    # 血统：schema 里没有 pedigree 表，JBIS 结果留在 cache/jbis.csv（原件不入库）
    jbis = {r["horse_uid"]: r for r in C.read_csv(C.JBIS_CSV)}

    # 公告页 / 附件的存档地址：archive 表里有就用回放地址，没有就留空
    archive = {r["target_url"]: r["snapshot_url"] for r in q(conn, "SELECT target_url, snapshot_url FROM archive")
               if r["snapshot_url"]}
    doc_meta = {m["race_uid"]: m for m in C.read_csv(C.DOCS / "manifest.csv")}

    entries_by_race: dict[str, list[dict]] = defaultdict(list)
    entries_by_horse: dict[str, list[dict]] = defaultdict(list)
    for e in q(conn, "SELECT * FROM entry ORDER BY race_uid, saddle_no"):
        row = {
            "no": e["saddle_no"], "draw": e["draw"], "gear": e["gear"],
            "horse_uid": e["horse_uid"], "jockey_uid": e["jockey_uid"], "trainer_uid": e["trainer_uid"],
            "lb": e["weight_lb"], "claim": e["claim_lb"],
            "rating": e["intl_rating"], "sex": e["sex"], "age": e["age"],
            "race_uid": e["race_uid"],
        }
        entries_by_race[e["race_uid"]].append(row)
        entries_by_horse[e["horse_uid"]].append(row)

    races = []
    for r in q(conn, "SELECT * FROM race ORDER BY race_date DESC, race_uid"):
        meta = doc_meta.get(r["race_uid"], {})
        src = {
            "article": {"url": meta.get("article_url", ""),
                        "archive_url": archive.get(meta.get("article_url", ""), "")},
            "attachment": {"url": meta.get("attach_url", ""),
                           "archive_url": archive.get(meta.get("attach_url", ""), "")},
        }
        races.append({
            "uid": r["race_uid"],
            "names": names[("race", r["race_uid"])],
            "announce_date": r["announce_date"],
            "race_date": r["race_date"], "race_time": r["race_time"], "session": r["session"],
            "grade": r["grade"], "grade_cn": r["grade_cn"],
            "venue": r["venue"], "venue_country": r["venue_country"], "course": r["course"],
            "distance": r["distance"], "surface": r["surface"],
            "entries": entries_by_race.get(r["race_uid"], []),
            "source": src,
        })

    horses = []
    # 血统：pedigree_node 一行一格 → 每匹一棵 {父:[[..]]×5, 母:[[..]]×5}
    ped_nodes: dict[str, dict[str, dict[int, dict[int, dict]]]] = defaultdict(
        lambda: {"父": defaultdict(dict), "母": defaultdict(dict)}
    )
    for r in q(conn, "SELECT horse_uid, side, depth, idx, name, sex, birth_year, color, jbis_id "
                     "FROM pedigree_node ORDER BY horse_uid, side, depth, idx"):
        node = {"n": r["name"]}
        if r["sex"]:
            node["s"] = r["sex"]
        if r["birth_year"]:
            node["y"] = r["birth_year"]
        # 深代（4-5 代）只留名字与生年：62 格全塞毛色/ID 会让分片从 22 MB 涨到 30 MB 以上
        if r["depth"] <= 3:
            if r["color"]:
                node["c"] = r["color"]
            if r["jbis_id"]:
                node["id"] = r["jbis_id"]
        ped_nodes[r["horse_uid"]][r["side"]][r["depth"]][r["idx"]] = node
    ped_meta = {r["horse_uid"]: r for r in q(conn, "SELECT * FROM pedigree_meta")}

    def pedigree_of(h: sqlite3.Row) -> dict | None:
        uid = h["horse_uid"]
        jb = jbis.get(uid) or {}
        meta = ped_meta.get(uid)
        if not (meta and jb.get("jbis_id")):
            return None
        sides = ped_nodes.get(uid) or {"父": {}, "母": {}}
        if not any(sides.get("父")) and not any(sides.get("母")):
            return None
        tree = {}
        for side in ("父", "母"):
            rows = []
            for depth in range(1, 6):
                slot = sides.get(side, {}).get(depth) or {}
                rows.append([slot.get(i) for i in range(2 ** (depth - 1))] if slot else [])
            tree[side] = rows

        def nm(side: str, depth: int, idx: int) -> str | None:
            rows = tree.get(side) or []
            node = rows[depth - 1][idx] if depth <= len(rows) and idx < len(rows[depth - 1]) else None
            return (node or {}).get("n")

        return {
            "source": "JBIS",
            "jbis_id": jb["jbis_id"],
            "birth_date": h["birth_date"],
            "birth_year": h["birth_year"],
            "color": h["color"],
            "fno": meta["fno"] or None,
            "cross": meta["cross"] or None,
            "sire": nm("父", 1, 0),
            "dam": nm("母", 1, 0),
            "siresire": nm("父", 2, 0),
            "damsire": nm("母", 2, 0),
            "tree": tree,
            "fetched_at": (jb.get("fetched_at") or "")[:10],
        }

    for h in q(conn, "SELECT * FROM horse ORDER BY horse_uid"):
        uid = h["horse_uid"]
        es = sorted(entries_by_horse.get(uid, []), key=lambda e: e["race_uid"])
        first = es[0] if es else {}
        ped = pedigree_of(h)
        horses.append({
            "uid": uid,
            "names": names[("horse", uid)],
            "origin": h["country_code"] or "",
            "country": COUNTRY_CN.get(h["country_code"], h["country_code"] or "—"),
            "sex": h["sex"], "sex_cn": SEX_CN.get(h["sex"] or "", ""),
            "birth_date": h["birth_date"], "birth_year": h["birth_year"], "color": h["color"],
            "age": first.get("age"), "rating": first.get("rating"), "lb": first.get("lb"),
            "no": first.get("no"), "draw": first.get("draw"), "gear": first.get("gear"),
            "pedigree": ped,
            "curation": h["curation"],
            "status": "curated" if h["curation"] == "curated" else "pending",
            "jockey_uid": first.get("jockey_uid"), "trainer_uid": first.get("trainer_uid"),
            "race_uid": first.get("race_uid"),
            "entries": es,
        })

    horses_by_person: dict[str, set[str]] = defaultdict(set)
    for e in q(conn, "SELECT jockey_uid, trainer_uid, horse_uid FROM entry"):
        if e["jockey_uid"]:
            horses_by_person[e["jockey_uid"]].add(e["horse_uid"])
        if e["trainer_uid"]:
            horses_by_person[e["trainer_uid"]].add(e["horse_uid"])
    persons = []
    for p in q(conn, "SELECT * FROM person ORDER BY role, person_uid"):
        persons.append({
            "uid": p["person_uid"], "role": p["role"], "role_cn": ROLE_CN.get(p["role"], p["role"]),
            "nationality": p["country_code"] or "", "nationality_cn": COUNTRY_CN.get(p["country_code"], "—"),
            "names": names[("person", p["person_uid"])],
            "horses": sorted(horses_by_person.get(p["person_uid"], ())),
            # 同名跨角色：一个人可能既是骑手又是练马师（Donnacha O'Brien）。
            # 按 P0 的口径不并成一条（role 是 person 的主键维度），但两页要互链。
            "counterpart": [],
        })

    # 港译 → 角色 → uid：用来给跨角色的同名人物互相指路
    hk_role: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for p in persons:
        hk = p["names"].get("hk")
        if not hk:
            continue
        try:
            k = C.norm_key(C.simplified(hk))
        except Exception:
            k = C.norm_key(hk)
        hk_role[k][p["role"]].append(p["uid"])
    for p in persons:
        hk = p["names"].get("hk")
        if not hk:
            continue
        try:
            k = C.norm_key(C.simplified(hk))
        except Exception:
            k = C.norm_key(hk)
        other = "trainer" if p["role"] == "jockey" else "jockey"
        p["counterpart"] = sorted(u for u in hk_role[k].get(other, []) if u != p["uid"])
    conn.close()

    # ── 落盘 ────────────────────────────────────────────────────────────
    out = C.PUBLIC_DATA
    # 落盘前会把整个目录删掉重建（清陈旧文件最简单可靠），所以先记一份「内容指纹 → updated」。
    # 用途：内容没变的文件沿用旧的 updated，否则 _meta.updated 天天变，git 里就是
    # 「全站 61 个文件全部重写」——每天几十 MB 噪声，跟数据有没有变无关。
    prev: dict[str, tuple[str, str]] = {}
    prev_gen = ""
    if out.exists():
        for f in out.rglob("*.json"):
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(doc, dict):
                continue
            rel = str(f.relative_to(out)).replace("\\", "/")
            if rel == "manifest.json":          # 没有 _meta，时间戳在顶层
                prev_gen = str(doc.get("generated_at") or "")
                body = {k: v for k, v in doc.items() if k not in ("generated_at", "updated")}
                prev[rel] = (_digest(body), str(doc.get("updated") or ""))
                continue
            meta = doc.get("_meta")
            if not isinstance(meta, dict):
                continue
            body = {k: v for k, v in doc.items() if k != "_meta"}
            prev[rel] = (_digest(body), meta.get("updated") or "")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    updated = C.today()

    def stamp(rel: str, body: dict) -> str:
        """内容没变就沿用上次的日期，变了才写今天。"""
        old = prev.get(rel)
        return old[1] if old and old[0] == _digest(body) else updated

    def write_shards(kind: str, items: list[dict]) -> int:
        d = out / kind
        d.mkdir(parents=True, exist_ok=True)
        n = max(1, (len(items) + SHARD_SIZE - 1) // SHARD_SIZE)
        # 按 uid 的稳定哈希分配，而不是按位置切片。位置切片下插入一条实体，它后面的
        # 每个分片都要整体挪一格（实测 +40 匹马/+8 场 → 58 个分片全重写、单次提交
        # 127 万行）。毛病不在「写了多少」，而在「内容没变的文件也变了」。
        # 用 crc32 而不是内置 hash()：后者按进程加盐，同一天跑两次结果都不同。
        buckets: list[list[dict]] = [[] for _ in range(n)]
        for it in items:
            buckets[zlib.crc32(str(it["uid"]).encode("utf-8")) % n].append(it)
        for i, chunk in enumerate(buckets):
            name = f"shard-{i:03d}.json"
            C.write_json(d / name, {
                "_meta": {"schema": SCHEMA, "updated": stamp(f"{kind}/{name}", {"items": chunk}),
                          "count": len(chunk), "kind": kind},
                "items": chunk,
            }, indent=0)
        # 片数变少时把旧的多余分片删掉，否则前端 glob 会把同一实体读两遍
        for stale in d.glob("shard-*.json"):
            if int(re.sub(r"\D", "", stale.stem) or 0) >= n:
                stale.unlink()
        return n

    shards = {
        "horses": write_shards("horses", horses),
        "races": write_shards("races", races),
        "persons": write_shards("persons", persons),
    }

    # 检索索引：键 = 归一化名称（小写去空白 + 繁简双向展开），值 = **列表** [{kind, uid, m}]
    # m 是「这个键命中哪些名栏」的位掩码：o 原文 1 / e 英文 2 / h 港译 4 / s 简体 8 /
    # w 自译 16 / a 简称 32。页面上的「按字段检索」就是拿 m 做与运算，
    # 这样同一个键既能整词命中，也能只命中某一个栏，不必为六个栏各存一份索引。
    #
    # 值必须是列表：同名不同实体是常态（同名赛事、不同年份的同名马、父子同名练马师）。
    # 旧版一个键只留一个实体，28586 个实体里有 2086 个因此完全搜不到。
    MASK = {"o": 1, "e": 2, "h": 4, "s": 8, "w": 16, "a": 32}
    search: dict[str, list[dict]] = {}
    for kind, items in (("horse", horses), ("race", races), ("person", persons)):
        for it in items:
            n = it["names"]
            pairs = [(f, n.get(k)) for f, k in
                     (("o", "original"), ("e", "en"), ("h", "hk"), ("s", "sc"), ("w", "own"))]
            pairs += [("e", v["value"]) for v in (n.get("variants") or []) if v["field"] == "en"]
            pairs += [("h", v["value"]) for v in (n.get("variants") or []) if v["field"] == "hk"]
            pairs += [("a", a["text"]) for a in (n.get("alias") or [])]
            for field, t in pairs:
                for key in C.norm_variants(t or ""):
                    bucket = search.setdefault(key, [])
                    for entry in bucket:
                        if entry["kind"] == kind and entry["uid"] == it["uid"]:
                            entry["m"] |= MASK[field]
                            break
                    else:
                        bucket.append({"kind": kind, "uid": it["uid"], "m": MASK[field]})

    # 索引页 / 改名页的分页行。顺序就是翻页顺序：SSR 首屏是它前 200 条，
    # 客户端第 N 页也按这个数组切片——两边必须同一份顺序，否则翻页会跳行或重复。
    #
    # 排序规则：五条队列加权轮转（curated 马 3、其他马 2、赛事 1、骑手 1、练马师 1）。
    # 等价实现写在 src/lib/data.ts 的 WEIGHTS，改这里要同步那边；check_data 会比对两边首屏。
    queues: list[list[dict]] = [
        [{
            "k": "horse", "uid": h["uid"], "cn": "马匹", "f": "horse",
            "o": h["names"]["original"], "e": h["names"]["en"], "h": h["names"]["hk"],
            "s": h["names"]["sc"], "w": h["names"]["own"],
            "a": [x["text"] for x in h["names"]["alias"]],
            "c": h["country"], "cc": h["origin"] or "",
            "st": "已校订", "cls": "lv-l1",
        } for h in horses if h["curation"] == "curated"],
        [{
            "k": "horse", "uid": h["uid"], "cn": "马匹", "f": "horse",
            "o": h["names"]["original"], "e": h["names"]["en"], "h": h["names"]["hk"],
            "s": h["names"]["sc"], "w": h["names"]["own"],
            "a": [x["text"] for x in h["names"]["alias"]],
            "c": h["country"], "cc": h["origin"] or "",
            "st": "待维护", "cls": "lv-l3",
        } for h in horses if h["curation"] != "curated"],
        [{
            "k": "race", "uid": r["uid"], "cn": "赛事", "f": "race",
            "o": r["names"]["original"], "e": r["names"]["en"], "h": r["names"]["hk"],
            "s": r["names"]["sc"], "w": r["names"]["own"],
            "a": [x["text"] for x in r["names"]["alias"]],
            "c": r["venue_country"] or "—", "cc": "", "st": "公告直取", "cls": "lv-src",
        } for r in races],
        [{
            "k": "person", "uid": p["uid"], "cn": p["role_cn"], "f": p["role"],
            "o": p["names"]["original"], "e": p["names"]["en"], "h": p["names"]["hk"],
            "s": p["names"]["sc"], "w": p["names"]["own"],
            "a": [x["text"] for x in p["names"]["alias"]],
            "c": p["nationality_cn"] or "—", "cc": p["nationality"] or "",
            "st": "公告直取", "cls": "lv-src",
        } for p in persons if p["role"] == "jockey"],
        [{
            "k": "person", "uid": p["uid"], "cn": p["role_cn"], "f": p["role"],
            "o": p["names"]["original"], "e": p["names"]["en"], "h": p["names"]["hk"],
            "s": p["names"]["sc"], "w": p["names"]["own"],
            "a": [x["text"] for x in p["names"]["alias"]],
            "c": p["nationality_cn"] or "—", "cc": p["nationality"] or "",
            "st": "公告直取", "cls": "lv-src",
        } for p in persons if p["role"] != "jockey"],
    ]
    rows = []
    cursor = [0] * len(queues)
    while any(cursor[i] < len(queues[i]) for i in range(len(queues))):
        for i, w in enumerate(WEIGHTS):
            take = queues[i][cursor[i]: cursor[i] + w]
            cursor[i] += len(take)
            rows.extend(take)

    # 血统检索：父 / 母 / 母父 / 父父 各自一张「名字 → 马 uid 列表」。
    # 名称索引是「键 → 单个实体」，一个种马名会挂几百匹产驹，塞不进 items，所以单开一节。
    ped_index: dict[str, dict[str, list[str]]] = {k: defaultdict(list) for k in ("父", "母", "母父", "父父")}
    for h in horses:
        ped = h["pedigree"]
        if not ped:
            continue
        for role, name in (("父", ped.get("sire")), ("母", ped.get("dam")),
                           ("母父", ped.get("damsire")), ("父父", ped.get("siresire"))):
            if name:
                ped_index[role][name].append(h["uid"])
    ped_json = {role: {k: sorted(set(v)) for k, v in names_map.items() if k}
                for role, names_map in ped_index.items()}

    sdir = out / "search"
    sdir.mkdir(parents=True, exist_ok=True)
    C.write_json(sdir / "all.json", {"_meta": {"schema": "search/v3",
                                               "updated": stamp("search/all.json",
                                                                {"items": search, "ped": ped_json}),
                                               "count": len(search),
                                               "fields": ["o", "e", "h", "s", "w", "a"],
                                               "ped": {k: len(v) for k, v in ped_json.items()}},
                                     "items": search, "ped": ped_json}, indent=0)
    C.write_json(sdir / "rows.json", {"_meta": {"schema": "rows/v2",
                                                "updated": stamp("search/rows.json", {"items": rows}),
                                                "count": len(rows), "page": 200,
                                                "weights": list(WEIGHTS)}, "items": rows}, indent=0)

    # 首字分片默认不生成：它是 all.json 的第三份副本（2 万匹马就多出 3000 个文件、
    # 11 MB），而索引页客户端只取 all.json + rows.json。要按首字懒加载时再开 --char-shards。
    if char_shards:
        by_char: dict[str, dict] = defaultdict(dict)
        for key, v in search.items():
            by_char[key[0]].update({key: v})
        index: dict[str, dict] = {}
        for ch, items in by_char.items():
            fname = f"name-{ord(ch):04x}.json"
            C.write_json(sdir / fname, {"_meta": {"schema": "search/v1", "updated": updated,
                                                 "char": ch, "count": len(items)}, "items": items}, indent=0)
            index[ch] = {"file": fname, "count": len(items)}
        C.write_json(sdir / "index.json", {"_meta": {"schema": "search/v1", "updated": updated,
                                                    "count": len(index)}, "chars": index}, indent=0)
    else:
        for stale in sdir.glob("name-*.json"):
            stale.unlink()
        (sdir / "index.json").unlink(missing_ok=True)

    # curation 覆盖范围：哪些地区已校订、哪些只抓不维（公开可查）
    regions: dict[str, int] = defaultdict(int)
    for r in C.read_csv(C.INDEX_CSV):
        regions[r["region"]] += 1
    curated_n = sum(1 for h in horses if h["curation"] == "curated")
    manifest = {
        "v": SCHEMA,
        "generated_at": C.now_iso(),
        "updated": updated,
        "counts": {
            "horses": len(horses), "races": len(races), "persons": len(persons),
            "names": sum(1 for h in horses + races + persons if h["names"].get("hk")),
            "aliases": sum(len(h["names"].get("alias") or []) for h in horses + races + persons),
            "pedigree": sum(1 for h in horses if h["pedigree"]),
        },
        "curation": {
            "curated": curated_n,
            "pending": len(horses) - curated_n,
            "policy": "抓取全量、译名只维护日本籍（horse.curation = curated）",
            "regions": [
                {"region": k, "announcements": v, "status": "curated" if k == "日本" else "pending"}
                for k, v in sorted(regions.items(), key=lambda kv: -kv[1])
            ],
        },
        "shards": shards,
        "shard_size": SHARD_SIZE,
        "search": ({"all": "search/all.json", "rows": "search/rows.json", "index": "search/index.json"}
                   if char_shards else {"all": "search/all.json", "rows": "search/rows.json"}),
        "index_total": sum(regions.values()),
    }
    # 内容一字未变就不该留下一次提交：manifest 带着 generated_at，每次跑都不同。
    # 用「除时间戳外的全部字段」做指纹，没变就沿用旧的 generated_at / updated。
    body = {k: v for k, v in manifest.items() if k not in ("generated_at", "updated")}
    old = prev.get("manifest.json")
    if old and old[0] == _digest(body):
        manifest["updated"] = old[1]
        if prev_gen:
            manifest["generated_at"] = prev_gen
    C.write_json(out / "manifest.json", manifest)

    total = sum(f.stat().st_size for f in out.rglob("*.json"))
    print(f"赛事 {len(races)} · 马匹 {len(horses)} · 人物 {len(persons)}"
          f"（已校订 {curated_n}）")
    print(f"名称检索键 {len(search)} 个"
          + (f"，首字分片 {len(list((out / 'search').glob('name-*.json')))} 片" if char_shards else ""))
    print(f"产物 {total / 1e6:.2f} MB → {out}")
    if total > 60e6:
        # 60 MB 是 P0 期自设的告警线（当时 2,883 场约 55 MB）。数据只会长，
        # 超线说明 search/all.json 该拆了，但不该让整条增量管线卡死在这里——所以降级为告警。
        print("⚠ 产物超过 60 MB 告警线：search/all.json 该按首字懒加载了（见 --char-shards）")
    if total > 100e6:
        print("✖ 产物超过 100 MB 硬上限：先拆检索索引，不要硬推")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
