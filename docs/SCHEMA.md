# 字段契约 · v3（结构已定稿）

> 这份文件是**唯一口径**。实现细节（阶段划分、函数、命令、验收）见 [`IMPL.md`](IMPL.md)。
> 数据真源是 `data/` 的分桶 JSONL（§4.2）；[`db/schema.sql`](../db/schema.sql) 只作**历史关系模型存档**，
> 用来查 `cache/*.csv` 这一列是什么意思，不再用于建库。本文件解释「为什么这么定」。
> v2 及以前的「首页 / 赛果 / 生涯 / 译名对照 / 赛历 / 地区页」等设计**已作废**，不要再加回来。

---

## 0. 一页速览

| 维度 | 定稿 |
| --- | --- |
| 实体 | 只有三种：马匹 `horse`、赛事 `race`、人物 `person`（`jockey` / `trainer`） |
| 名称 | 四栏可写 + 一栏派生 + 一栏人工简写：`original` / `en` / `hk` / `own` / **`sc`（派生）** / **`alias[]`（简写）** |
| 记什么 | 抓到的**比赛页**（赛期、马场、途程、名单）+ **名称**；不记生涯、赛果、名次、赔率 |
| 抓多少 | 全量 956 篇公告，全地区；**译名只人工维护日本籍**（`curation`） |
| 人名 / 马名出处 | 一律 HKJC 公告；日本马血统补 JBIS |
| 原件 | 不入库、不对外分发；对外只给 `web.archive.org` 回放地址 |
| 人工判断 | 只落在 `data-src/name-overrides.json`，脚本只读不写 |
| 站点 | Vite 多页静态 9 个入口（`/` `/horses/` `/races/` `/jockeys/` `/trainers/` `/horse/` `/race/` `/person/` `/edit/`），实体详情运行期按 `?uid=` 渲染 |

一句话：**名称是带出处的声明，简称是人的省略，简体是字的转换——三件事互不冒充。**

---

## 1. 实体与关系

```
race ──< entry >── horse
        │           │
        └── person  └── name(1:N)  entity_alias(1:N)
                        ↑ 三张实体表共用 name / entity_alias（entity_type 区分）
xid          任意实体的外部 ID 映射（jbis / netkeiba / racingpost / hkjc）
archive      对外引用的存档快照（Internet Archive 回放地址）
review_queue 待人工确认：合并、译名、简称撞车
```

### 1.1 三条不能改的设计

1. **名称是行，不是列。** 一个实体天然有原文、英文、港译、自译，且每一栏都要单独记出处与定稿日。
   用字段存就只能记一条 `source`，`(JPN)` 后缀来的港译和 JBIS 来的假名会共用一个出处，等于没出处。
   `horse` / `race` / `person` 三张表里**不许再出现** `cn_name` / `local_name` 这类名称列。
2. **简体不落库。** `sc` 是 `hk` 的纯函数（逐字繁转简）。落库必然出现「hk 改了、sc 还是旧的」，
   而这正是本项目最怕的那类脏数据。组装时现算，一次构建一份，永远不会不一致。
3. **简称不进名称表。** 简称是**多对一**的简写（傲登龍門 → `M.傲`、`S.门`），没有语种、没有置信度、
   不能当主名。塞进 `name` 表会让「一匹马几个名字」和「一个名字几种写法」混成一件事。

### 1.2 `curation`：抓取范围 ≠ 维护范围

| 维度 | 范围 | 决定它的是 |
| --- | --- | --- |
| 抓取 / 解析 | 全部 956 篇公告、全部地区 | `data-src/hkjc_entries_index.csv`，**禁止按地区过滤** |
| 名称维护 | **仅日本籍马** | `horse.curation = curated` |
| 对外发布 | 全量（含 `pending`） | 部署产物 |

| 值 | 含义 | 名称数据 | 进人工队列 |
| --- | --- | --- | :---: |
| `curated` | 日本籍，已核对 | 港译 + 日文原名 + 自译（人工，可为空）+ 简称（人工，可为空） | ✓ |
| `pending` | 其他地区，**只落不维** | 只有公告自带的港译 + 原文名；不生成自译、不接血统 | ✗ |

两个常被误解的点：

- **非日本马不是「没有中文名」**。HKJC 附件本身是双语对照（实测 `Embroidery (JPN) | 巧繡生花`），
  港译免费获得。`pending` 只是「没做交叉核对」。
- **扩区只是翻一个字段**：把某地区 `curation` 从 `pending` 改成 `curated`，它就进维护队列，
  不用重抓、不用改管线。

---

## 2. 名称六栏

### 2.1 栏位定义

| key | 页面标签 | 内容 | 来源 | 可编辑 | 进检索 | 进分级 |
| --- | --- | --- | :---: | :---: | :---: |
| `original` | 原文 | 所属语区的原始书写（日文片假名 / 拉丁名本身） | 公告附件；日本马取 JBIS 馬名 | 覆盖层 | ✓ | 否（基准） |
| `en` | 英文 | 拉丁拼写 | 公告附件 `Name (JPN)` 去后缀 | 覆盖层 | ✓ | 否（基准） |
| `hk` | 港译 | 香港赛马会公告译名 | HKJC 公告 / 排位表 | **页面可改** | ✓ | L1 · 0.95 |
| `sc` | 简体 | 港译**逐字**转简体，`f(hk)` | 派生，不入库 | ✗ 永不 | ✓ | 否（派生） |
| `own` | 自译 | 本站 / 社区通译，人工拟名 | 人工 | **页面可改** | ✓ | L3 · 0.30 |
| `alias[]` | 简称 | 稿中简写 / 缩写，多对一 | **人工，机器不生成** | **页面可改** | ✓ | 否（不是名称） |
| `ja` | 日文名（其他写法） | 日本赛马表记：外来骑手/练马师的片假名（如 `Ｃ．ルメール`）或日本骑手/练马师的日文汉字字形（如 `川田将雅`） | `data-src/person-name-variants.csv`（人工种子，带 `source_url`/`decided_at`，来源 netkeiba 骑手/调教师档案） | ✗（人工种子文件） | ✓ | 否（只作其他写法） |

页面上的「几栏名称」永远指前五栏里的四栏（原文/英文/港译/自译）+ 派生的简体；
简称单独一行，不占名称栏位置。`ja` 只以非主名行存在（`is_primary = 0`），不占
`names` 顶层栏、不争主名，仅在人物页与人物列表的「其他写法」及检索里出现；
其他写法（`variants`）在人物上收 `en` / `hk` / `ja` 三栏。

### 2.1.1 同栏多写法（`is_primary = 0`）

`name` 表的主键是 `(entity_type, entity_uid, field, value)`，**同一栏允许多行**。第一行是主名
（`is_primary = 1`），其余是同一实体的其他写法，由人物归一（§2.1.2）并进来：

| 处理 | 规则 |
| --- | --- |
| 落库 | 每行独立带 `source_url` / `decided_at`，不合并出处、不改写原文 |
| 页面 | 只显示主名；人物页在名称栏下方列「其他写法」，不进分级、不争主名 |
| 检索 | 全部写法都进索引——搜 `A P O'Brien` 要能落到「Aidan O'Brien」那一页 |
| 禁止 | 不塞 `entity_alias`（那是简称，不是名称）；`sc` 仍只由主名 `hk` 派生 |

字符级与实体级是两件事：`O’Brien` 与 `O'Brien` 是同一字符串的两种码位，属于**字符归一**
（`common.fold_name`，全自动、不改名字）；`A P O'Brien` 与 `Aidan O'Brien` 是同一实体的两种写法，
属于**实体归一**（需要判据 + 人工确认，见 §2.1.2）。

### 2.1.2 人物实体归一

公告里同一个人会有多种写法（`A P O'Brien` / `Aidan O'Brien`、`J O'Brien` / `J P O'Brien` / `Joseph O'Brien`）。
归一只发生在 `s3b_identity.py`，规则与落点：

| 项 | 规则 |
| --- | --- |
| 分桶 | 角色 + 港译（繁简归一）。港译是 HKJC 人工分配的，是最强分桶键，但**不是判定** |
| 判定 | 拉丁姓氏相同 + 名字首字母兼容 + 非缩写部分一致 → 自动合并；判不了进复核队列 |
| 否决 | 同场共现（骑手）、Jnr/Jr 后缀、Mr/Mrs/Mme 称谓、人工否决表，一律不自动并 |
| 主名 | 全名 > 无世代后缀 > 场次多 > 出现早 > uid 字典序（确定性规则，重跑不漂移） |
| 人工层 | `data-src/entity-merges.json`（确认合并）/ `data-src/person-splits.json`（确认不合并），脚本只读 |
| 跨角色 | 同一人既骑且练时**不合并**（`role` 是 person 的主键维度），两页互链 |
| 复核 | `/edit/?tab=merge` 把待判组摊开，判定结果贴回上面两个文件，重跑 s3b 生效（原 `/edit/merge/` 路由 2026-12 并入编辑台 tab） |

### 2.2 分级（只对中文译名）

| 级别 | 值 | 含义 | 置信起点 | 页面标识 |
| --- | --- | --- | --- | --- |
| L1 | `hk` | 港译 | 0.95 | 港译 |
| L2 | —（**P0 不落字段**） | 民间通译（媒体、社区、出版物） | 0.60 | 通行译名 |
| L3 | `own` | 自译（人工拟名） | 0.30 | 自译 · 待确认 |

- **L2 暂不实现**：没有稳定、可指回原件的中文来源时不单开字段，避免「用 `own` 冒充 L2」。
  将来若接入，新增 `name.field = 'folk'`，与 `hk` / `own` 平级，不动现有数据。
- L3 永不覆盖 L1：`hk` 存在时，`own` 只作为并列的另一套译名展示，不替换主名。
- `curation = pending` 是**维护状态**，不是名称级别。页面表现为「待确认」虚线徽章，
  不新增 `l0` 之类级别，分级只有三档。

### 2.3 简体 `sc`：派生规则（禁止变动）

**定义**：`sc = T2S(hk)`，逐字繁→简，只换字形。

硬约束：

1. **长度不变**：`len(sc) == len(hk)`。不等就是「改了词」（`一哩 → 一英里`），直接抛错、不入库。
2. **不做词汇替换**：用字形级转换表（`zhconv` 的 `zh-hans`），**不用** `zh-cn`（那是大陆用词替换）。
3. **不做人工修润**：`sc` 不允许出现在覆盖层、不允许在编辑页修改。
   `hk` 一改，`sc` 下次重建自动跟着改。
4. **空就是空**：没有 `hk` 就没有 `sc`，不拿 `original` 或 `en` 代填。

实现（`pipeline/_explore/make_demo_json.py`，全量阶段移到 `pipeline/s4_names.py`）：

```python
def simplified(text):                       # text = hk
    if not text:
        return None
    out = zhconv.convert(text, "zh-hans")
    if len(out) != len(text):               # 长度变了 → 视为改词
        raise ValueError(f"简体转换改变了长度（{text!r} → {out!r}）")
    return out
```

验收：现有 55 条名称，27 条字形有变（`巧繡生花 → 巧绣生花`）、28 条同形（`三浦皇成`）。
同形的在页面上转灰（`.dim`），表示「没有新信息」，与「英文同形转灰」同一套约定。

### 2.4 简称 `alias`：人工简写（多对一）

**是什么**：写稿、检索、口播时用的省略式，例如：

| 实体 | 简称 |
| --- | --- |
| 傲登龍門 `fr-erdenali` | `M.傲`、`S.门` |
| 巧繡生花 `jp-embroidery` | （待人工填） |

**规则**：

1. **多对一**：一个实体 0..n 个简称，n 个简称都指回同一条 `uid`；展示顺序 = 人工录入顺序（`seq`）。
2. **人工维护，机器不生成**。不截取港译、不取英文首字母、不按规则推导——推导出来的叫「猜」。
3. **不是名称**：不进分级、不参与主名选择、不参与 `curation`、不覆盖 `hk`。
4. **格式**：1–8 个字符；同一实体内去重；不要求与港译不同（`M.傲` 这种本来就只是省略）。
5. **全局唯一性不强制，但冲突要记**：两个实体撞同一个简称时，两边照常展示，
   同时往 `review_queue`（`kind = alias`）写一条，因为简称的主要用途是检索，歧义必须可查。
6. **展示**：索引表一列（最多 3 条，余下折 `+N`）；详情页名称栏下方一行胶囊标签；
   检索串里与四栏名称平级（搜 `M.傲` 直接命中该马）。

**存储**：人工层只写 `data-src/name-overrides.json` 的 `entries[uid].alias`；
组装进实体时变成 `names.alias: [{ "text": "M.傲", "note": null }]`。
`note` 是「为什么这么简写」，可空，不展示成正文、只做 `title`。

### 2.5 名称的「同形转灰」

页面只有一处视觉降级，两条规则：

| 情况 | 处理 | 理由 |
| --- | --- | --- |
| `original === en`（拉丁马名、海外骑练） | 英文栏转灰 `.dim` | 两栏同值不是两条信息 |
| `hk === sc`（本来就是简体字） | 简体栏转灰 `.dim` | 转换没有产生新字形 |

---

## 3. 人工图层 `data-src/name-overrides.json`

**这是全站唯一的人工改名义入口**，进 git、可 review、可回溯。抓取与解析可以天天重跑，
人的判断必须落在独立文件里，构建时最后套用，否则下一次重建就被抹掉。

```json
{
  "_meta": { "schema": "name-overrides/v2", "updated": "2026-11-24" },
  "entries": {
    "fr-erdenali": {
      "hk": "傲登龍門",
      "alias": ["M.傲", "S.门"],
      "_note": "示例：用户举例的两种简写"
    },
    "jp-embroidery": {
      "own": "巧绣生花",
      "alias": [{ "text": "巧绣", "note": "稿件常用" }]
    }
  }
}
```

| 键 | 类型 | 含义 |
| --- | --- | --- |
| 顶层 `entries` | `{ uid: patch }` | `uid` 可以是 `horse` / `race` / `person` 任一实体的 uid |
| `hk` | `string` | 改港译；**改完必须重算 `sc`**（管线自动做） |
| `own` | `string` | 写自译 |
| `alias` | `string[]` / `{text, note}[]` | 简称，**全量替换**（不是追加）；顺序 = 展示顺序 |
| `_note` / `_*` | 任意 | 人工备注，`_` 前缀一律不参与套用 |

规则：

1. **脚本只读，永不写**。编辑页只生成要合并进去的 `entries` 片段，落盘由人确认。
2. **空值不清空**：`""` / `null` = 「不覆盖」，要清空请显式写 `[]`（简称）或删掉整个 patch。
3. **只允许改名称层**：`hk` / `own` / `alias`。赛事事实字段（磅重、名次、赛期）一律以公告为准，
   要改就改解析器，不改覆盖表。
4. **套用顺序**：抓取结果 → `hk` / `own` 覆盖 → 重算 `sc` → `alias` 覆盖 → 组装。
5. 套用记录写 `override_apply` 流水（`old_value` / `new_value` / 文件 `sha256`；v3 模型定义见 §5），
   用于回答「这个名是谁改的、哪次构建生效的」。

---

## 4. 数据产物（真源 `data/` + 部署产物 `public/data/`）

### 4.1 演示期（历史，已停用）：`src/data/demo.json`

> 2026-12 起不再生成，`src/data/` 已移除；现行数据形态见 §4.2。下面保留只为说明字段来源。

由 `pipeline/_explore/make_demo_json.py` 生成，**可重跑、不手抄**。Schema `names/v3`。

```json
{
  "_meta": { "schema": "names/v3", "updated": "2026-11-24", "note": "…" },
  "race": {
    "uid": "jra-2026-mile-championship",
    "names": {
      "original": "マイルチャンピオンシップ", "en": "Mile Championship",
      "hk": "一哩冠軍賽", "sc": "一哩冠军赛", "own": null, "alias": []
    },
    "announce_date": "2026-11-20", "race_date": "2026-11-22", "race_time": "14:40",
    "session": "海外賽事第一組 第七場", "grade": "G1", "grade_cn": "一級賽",
    "venue": "日本京都競馬場", "venue_country": "日本", "course": "京都競馬場",
    "distance": "1600 米", "surface": "草地",
    "entries": [ { "no": 1, "draw": 1, "gear": null, "horse_uid": "fr-erdenali",
                   "jockey_uid": "j-mickael-barzalona", "trainer_uid": "t-francis-henri-graffard",
                   "lb": 126, "rating": 124, "sex": "H", "age": 3 } ]
  },
  "horses": [ {
    "uid": "fr-erdenali", "no": 1, "draw": 1, "gear": null,
    "origin": "FR", "country": "法国", "sex": "H", "sex_cn": "雄", "age": 3,
    "rating": 124, "lb": 126,
    "names": { "original": "Erdenali", "en": "Erdenali", "hk": "傲登龍門",
               "sc": "傲登龙门", "own": null,
               "alias": [ { "text": "M.傲", "note": null }, { "text": "S.门", "note": null } ] },
    "pedigree": null,
    "status": "pending",
    "jockey_uid": "j-mickael-barzalona", "trainer_uid": "t-francis-henri-graffard",
    "race_uid": "jra-2026-mile-championship"
  } ],
  "persons": [ {
    "uid": "j-christophe-lemaire", "role": "jockey", "role_cn": "骑手",
    "nationality": "FR", "nationality_cn": "法国",
    "names": { "original": "Christophe Lemaire", "en": "Christophe Lemaire",
               "hk": "李慕華", "sc": "李慕华", "own": null, "alias": [] },
    "horses": ["jp-embroidery"]
  } ],
  "sources": { "article": {…}, "attachment": {…}, "jbis": {…} },
  "regions": [ { "region": "日本", "announcements": 235, "status": "curated" } ],
  "index_total": 956
}
```

字段裁剪（`pending` 实体）：`pedigree = null`；`names.own = null`；`names.alias = []`；
事实字段照常。**没有「占位数字」**：不知道就 `null`，页面显示「—」。

### 4.2 真源 `data/`（分桶 JSONL）+ 部署产物 `public/data/`（一实体一文件）

数据分两层，**真源入库、产物是构建物**：

| 层 | 位置 | 形态 | 谁写 |
| --- | --- | --- | --- |
| 真源 | `data/` | 分桶 JSONL，一行一实体 | `pipeline/s5_export.py`（组装；唯一读写入口 `pipeline/store.py`） |
| 部署产物 | `public/data/` | 一实体一文件 | `pipeline/s6c_split_public.py`（从 `data/` 机械拆分，进 `.gitignore`） |

链路：`cache/*.csv`（S3/S4）→ `s5_export.py` 用 `pipeline/facts.py` 读成内存事实、组装实体、与上一版
`data/` 取并集 → 写 `data/` → `s6c_split_public.py` 过两道闸后全量拆成 `public/data/`。
**部署 / 预览前必须先跑这两个脚本**（`daily.py` 已按 `s3_parse → s3b_identity → s4_names → s5_export → s6c_split_public` 排好）。
`s5_export.py` 一个字节都不写 `public/`，`s6c_split_public.py` 一个字节都不改 `data/`。

#### 真源 `data/`（store 形态，入库）

```
data/                                  入库，50 个文件 / 约 76 MB
  manifest.json                        版本 / 计数 / curation / 桶清单 / 索引列定义（cols）/ carry
  index/horses.jsonl                   马匹列表索引（列式，一行一行，第 0 列恒为 uid）
  index/races.jsonl                    赛事列表索引
  index/persons.jsonl                  人物列表索引
  index/recent.json                    赛事索引前 20 行（首页，派生视图）
  horses/{p}.jsonl                     马匹实体，一桶一文件，一行一个完整实体，桶内按 uid 升序
  races/{p}.jsonl                      赛事实体
  persons/{p}.jsonl                    人物实体（桶名 j_ / t_）
  search/all.json                      名称检索索引（派生视图）
  edit/names.json                      编辑台扁平行（派生视图）
```

**为什么是 JSONL，不是「一个桶一个 JSON 数组」**：

- **git diff 精确到行**：改一匹马只动一行。JSON 数组用紧凑输出时整个桶是一行，改一匹等于重写整桶，diff 变成「一行全变」。
- **追加便宜**：新实体写进桶尾再按 uid 重排，不需要「读全桶 → append → 重写」。
- **代价**：JSONL 不是合法 JSON，`json.load` 读不了 —— 所以**读写只能走 `pipeline/store.py`**
  （原子写 `tmp → replace`、内容没变的桶不重写；`iter_all` / `read_one` / `write_kind` /
  `write_index_rows` / `write_manifest` / `write_blob`），别的脚本不许直接 `open()` 这些文件。

**索引为什么也是 JSONL**：索引是列式行（`["uid","name","orig","en","hk","sc","region","sex","birth_year","runs","curation"]`，
一匹马一行）。写成一行的 JSON 数组时「加一匹马」等于重写整份索引；JSONL 只增一行。
表头（`cols`）不进屋，记在 `manifest.index.{kind}.cols` —— 表头改了就是一次明确的 manifest 变更，不必每行重复字段名。

**桶名 `p`**：`p = uid[:2].lower()`，非 `[a-z0-9]` 一律换成 `_`。
人物 uid 是 `j-` / `t-`，所以桶是 `j_` / `t_`（`-` 不进目录名）。桶按 `p` 升序；
uid 不足两位就取实际长度（空 uid → `_`），不补位——桶名只是分片键，不是 uid 的一部分。

**覆盖声明**：`data-src/state/cursors.json`（入库，`schema: coverage/v1`）是**产物覆盖声明**，
不是抓取进度——由 `s5_export.py` 写，两个字段分开存：`news.last_date` = 已发布「处理到」哪天
（取本机 `cache/state/cursors.json` 的高水位，冷启动沿用旧值，只增不减）；
`news.data_through` = 真源里最近一条公告日（真源内 `max(announce_date)`，仅供核对）；
`simulcast` 原样保留。本机抓到哪天记在 `cache/state/cursors.json`（不入库）。
**覆盖闸在 `s5_export.py`、动 `data/` 之前**：本次 `max(announce_date)` 低于已发布 `data_through` 就拒绝
（`--allow-regress` 才放行），因为它防的是「真源被一份更旧的 CSV 覆盖」。
**断崖闸 `shrink_guard`（−20%）在 `s6c_split_public.py`、`rmtree public/data` 之前**：判的是「真源实体数 vs 现有部署产物」，
掉超 20% 拒绝；`--allow-shrink` 只对产物生效。两道闸各管各的，别混。

#### 部署产物 `public/data/`（`names/v4`）

一实体一 URL；**存储**是「列表索引 + 一实体一文件」：列表页只读 `index/`
（几十行一个文件，几万行也不过十几个文件），详情页只读单个实体文件。

```
public/data/                   构建产物（.gitignore），由 s6c_split_public 从 data/ 拆出
  manifest.json                 唯一清单：版本 / 计数 / curation / 桶清单 / formats
  index/horses/{p}.json         马匹索引，一桶一文件
  index/races.json              赛事索引（单文件）
  index/persons.json            人物索引（单文件）
  index/recent.json             赛事索引前 20 行（首页）
  horses/{p}/{uid}.json         马匹详情：horses/ir/ir-xxxx.json
  races/{p}/{uid}.json          赛事详情
  persons/{p}/{uid}.json        人物详情：persons/j_/j-xxxx.json
  search/all.json               名称检索索引（键 → 实体列表 + 位掩码）
  edit/names.json               编辑台扁平行
```

`manifest.json`（`names/v4`）：

```json
{
  "v": "names/v4",
  "_meta": { "rev": 2 },
  "generated_at": "2026-12-09T18:12:00+08:00", "updated": "2026-12-09",
  "counts": { "horses": 21660, "races": 2812, "persons": 3675, "names": 28147, "aliases": 2, "pedigree": 3003 },
  "carry": { "horses": 0, "races": 0, "persons": 0 },
  "curation": { "curated": 3009, "pending": 18651, "policy": "…", "regions": [ … ] },
  "buckets": {
    "horses":  [ { "p": "ar", "n": 103 }, … ],
    "races":   [ { "p": "gb", "n": 1032 }, … ],
    "persons": [ { "p": "j_", "n": 1360 }, { "p": "t_", "n": 2315 } ]
  },
  "formats": { "index": "index/v4", "entity": "entity/v4" },
  "search": { "all": "search/all.json" },
  "index_total": 962
}
```

- `shards` / `shard_size` / `search.rows` **已删除**；`search/rows.json` 不再生成。
- `carry`（2026-12）是**并集补录量**：只存在于上一版 `data/`、本次被带过来的实体数
  （不是「两边都有」的数量）。三项全 0 = 本次纯增量、没补录。不变式
  `counts[kind] == 本次 CSV 组装出的实体数 + carry[kind]`（`--no-carry` 时 `carry` 必为全 0），
  `check_data.py` 的 E/F/G 项按这条断言。
- `formats` 不变（`index/v4` / `entity/v4`）；详情侧**增量**改动只用 `_meta.rev` 标识：
  `rev = 2` 才有 `hn/jn/tn` + `rn/ad` + `horse_names`（见下文「详情」一节）。
- `buckets` 是前端**唯一**的分桶清单（静态站点不能列目录），三类都列，按 `p` 升序。
- `roles`（2026-12，**产物侧派生字段**）：人物按 `role` 列（`jockey` / `trainer`）的计数，
  供首页「人物」卡把骑手与练马师分开列。真源 `data/manifest.json` 里**没有**这个字段，
  它由 `s6c_split_public.py` 数 persons 索引的 `role` 列后写进产物。数值当前与
  `buckets.persons` 的 `j_` / `t_` 桶数相等，但**口径不同**（按角色 ≠ 按桶）：将来出现第三种
  角色（如马主）时以 `roles` 为准，`buckets` 只回答「哪个桶有几个文件」。老产物缺该字段时
  前端退化成只显示 `counts.persons` 合计。
- `counts` / `curation` / `updated` / `generated_at` 保留；内容一字未变时仍沿用上次的
  `generated_at` / `updated`（否则每天都是一次「全站重写」的空提交）。

**组装时对 `data/` 取并集（只增不删，2026-12）**

组装的输入是 `cache/*.csv`，由 `cache/docs`（gitignore，每台机器各一份）解析而来，所以同一份
真源会被**不同机器、不同完整度**的 cache 反复组装：CI 的缓存可能比本地旧，本地也可能比 CI 旧。
`s5_export.py` 落盘前先把上一版 `data/` 读进内存，与本次 CSV 结果**按 uid 取并集**：

- 只在本次 CSV → 用本次的；
- 只在旧真源 → 整条带过来（这就是 `carry` 记的那些）；
- 两边都有 → 标量字段（`names` / `country` / `curation` / `pedigree` / `race_date` / `venue` /
  `grade` / `source` / `role` / `nationality` …）**一律取本次的**（本地新算的值绝不被旧值冲掉）；
  `entries` 按业务键取并集（horse 用 `race_uid`，race 用 `horse_uid`），同键取本次的那条；
  `person.horses` 取 `sorted(set(旧 ∪ 新))`。
- `data-src/entity-merges.json` 里 `merge` 数组中的 uid（归一前的旧写法）**不参与并集**，
  载入旧真源时直接跳过，否则同一个人会分裂成两条、各分掉一半名单。
- **`source.{article,attachment}.archive_url` 是唯一只增不减的标量**：本次没有存档（`archive.csv`
  在 `cache/` 里，换机器/CI 冷启动可能是空的）而上一版有、且是同一篇公告（`url` 相同），就沿用旧值。
  否则 `entries[*].a` 会被整批写成 null —— 2026-12-11 CI 首跑就把真源里 2,057 条 `a` 砍到 847 条。

**`archive_url` / `entries[*].a` 是「部分覆盖」的字段，不是全量断言**（2026-12-11 起）：存档只做往后
（`s2b_archive.ARCHIVE_SINCE`），所以**大部分历史赛事本来就没有 `a`**（当前 39,629 条名单里 2,685 条有）。
消费方必须按「`a` 有就指回放、没有就回退到 `au` 原站链接并标未存档」处理，不许把 `a = null` 当数据缺陷：
`check_data` 的断言也只有两条 —— `a` 只能是 `null` 或 `web.archive.org/web/` 前缀，且出现的每个值都要能在
`data-src/archive.csv` 里找到来路。

并集之后**所有显示用冗余一律重算**（`entries[*].a/rn/ad`、`entries[*].hn/jn/tn`、
`person.horse_names`、`person.counterpart`，以及 `horse` 的首场字段
`age/rating/lb/no/draw/gear/jockey_uid/trainer_uid/race_uid`）——不重算就会出现
「entries 里有这场、首场字段却指着上一版另一场」。`entries[*].a` 的取值映射也扩到合并后的
赛事（旧真源里的 race 自带 `source.article.archive_url`）。

三类列表的最终顺序与全量组装时完全一致：horses 按 uid 升序、races 按 `race_date` 倒序 + uid 升序、
persons 按 `role` 升序 + uid 升序；`index/`、`edit/names.json`、`search/all.json` 都是这三个列表的
派生物，所以只要并集做在列表上，下游三处自动跟着对。

真要删数据（修好解析后重导、删掉一场错误的赛事）用 `python pipeline/s5_export.py --no-carry`：
回到「按当前 CSV 全量组装」，旧真源里多出来的实体会被删除。

**索引：列式存储**。真源侧是 JSONL（`data/index/*.jsonl`，一行一列式行，`cols` 在 manifest）；
产物侧拆成 `{_meta, rows}` 的列式 JSON（`cols` 是表头，`rows` 是等长数组——省掉两万多个重复键名）：

```json
{"_meta": {"schema": "index/v4", "kind": "horse", "prefix": "ar", "count": 103,
           "cols": ["uid","name","orig","en","hk","sc","region","sex","birth_year","runs","curation"]},
 "rows": [["arg-acento-final","壓軸呼聲","Acento Final","Acento Final","壓軸呼聲","压轴呼声","阿根廷","雄",2021,1,"pending"]]}
```

| 索引 | `cols` | 取值口径 | 行序 |
| --- | --- | --- | --- |
| `index/horses/{p}.json` | `uid,name,orig,en,hk,sc,region,sex,birth_year,runs,curation` | `name` = `primaryName()`（hk → original → en → `—`）；`orig`/`en`/`hk`/`sc` = `names` 同名列（`sc` 是派生值，不是另起的名字）；`region` = 马匹 `country`（中文国名）；`sex` = `sex_cn`；`runs` = `entries` 长度（列表不再显示，留着给将来排序） | **桶内 uid 升序** |
| `index/races.json` | `uid,name,orig,date,venue,grade,region,runners` | `date` = `race_date`；`region` = `venue_country`（**按本场 `venue` 前缀派生**，不是公告的地区桶，见 §4.4）；`runners` = 名单人数 | `race_date` 倒序，同日 `uid` 升序 |
| `index/persons.json` | `uid,name,orig,role,nationality,horses,variants` | `nationality` = `nationality_cn`；`horses` = 关联马匹 uid 列表（原值，不换成计数）；`variants` = 其他写法（`names.variants` 里 `en`/`hk`/`ja` 三栏的值，只收 `fold_name` 折不动的异写，列表页「其他写法」列直接用） | `role` 升序，同角色 `uid` 升序 |
| `index/recent.json` | 同 `races.json` | `races.json` 的前 20 行 | 同上 |

`name` 用主名规则（`hk \|\| original \|\| en \|\| '—'`）是**硬约束**：组装侧不复刻这条，
页面就得自己算一遍，两处规则一分叉就会出现「索引里叫 A、详情页叫 B」。

**马匹列表展示序（2026-12-25 起）**：`/horses/` 的默认顺序不再等于索引存储序。页面一次装配
30 个桶（`index/horses/*.json`）后按 **生年倒序**（2026 → 2025 → …，缺生年排最后）→ **同生年按地区分组**
（地区名中文拼音序，缺地区「—」排最后）→ `uid` 升序 排序再切片；地区筛选 / 关键词也在这份排好序的
视图上过滤。存储序不变（桶内 `uid` 升序，验收 C 照旧）——生年是跨桶的，按桶拼接排不出生年倒序。

**详情：一实体一文件**

```json
{"_meta": {"schema": "entity/v4", "kind": "horse", "uid": "ar-folie-ninja", "rev": 2},
 "entity": { … }}      // 与 v3 shard 里的对象逐字段同构（键名、值、顺序都不变）
```

`_meta.rev`：详情契约的**修订号**，与 `manifest._meta.rev` 同值。`schema` 保持 `entity/v4`
（`formats.entity` 也不变）——rev 2 的改动全部是**在末尾新增键**，老读者按名取键不受影响，
所以不升版本，只用 rev 区分。

rev 2 新增的字段（一共 6 个，都是**显示用冗余，权威值仍在被引用实体里**——
赛事页本来要为每匹马再拉一次马名、每个骑练再拉一次人名，一场 18 匹就是 54 次请求；
带一份副本后这些请求全省掉）：

| 位置 | 字段 | 取值 | 缺省 |
| --- | --- | --- | --- |
| `race.entity.entries[*]` | `hn` | 该匹马显示名（主名规则 `hk → original → en → —`） | 恒为字符串 |
| `race.entity.entries[*]` | `jn` | 该骑师显示名，同主名规则 | 无 `jockey_uid` 或 person 里查不到 → `null` |
| `race.entity.entries[*]` | `tn` | 该练马师显示名，同主名规则 | 无 `trainer_uid` 或查不到 → `null` |
| `horse.entity.entries[*]` | `rn` | 该场赛事显示名 | 恒为字符串（查不到写 `—`） |
| `horse.entity.entries[*]` | `ad` | **该条名单出处公告**的 `announce_date`（`entries.csv.doc_url` 那篇；同一场并了多篇公告时按名单各算各的，不是 race 主记录那篇），`YYYY-MM-DD` | 恒为字符串（doc_url 缺失才退回该场 `announce_date`） |
| `horse.entity.entries[*]` | `au` | **该条名单出处公告**的**原站**地址（`entries.csv.doc_url`，缺才退回 `race.article_url`），无存档时页面指这个 | 无则 `null` |
| `person.entity` | `horse_names` | `string[]`，与 `horses` **等长、同序**，元素为该马显示名 | 查不到写 `—` |

旧字段一个都没改：`race.entity.entries[*]` 原有的 `no/draw/gear/horse_uid/jockey_uid/
trainer_uid/lb/claim/rating/sex/age/race_uid` 顺序不变，三个新键追加在末尾；
`horse.entity.entries[*]` 的 `a` 仍在原位，`rn`/`ad`/`au` 排在 `a` 之后；
`person.entity` 的 `horse_names` 追加在 `counterpart` 之后。
名字全部来自内存里的 `horses` / `races` / `persons`（组装期已读进内存，不再查库），映射按 uid 升序构建，
不迭代无序 set —— 同一份数据连跑两次这些字段字节一致。

原有的唯一形态差异：`horse.entity.entries[*].a` = **该条名单出处公告的存档地址**（按 `doc_url` 查 `archive.csv`，缺才退回该场 `race.source.article.archive_url`），无存档写 `null`
（空串一律写 `null`——空串会被前端当成「有地址」）。取值来自 `cache/archive.csv`
（`article_url → snapshot_url`），与该场赛事 `source.article.archive_url` 同源。
`race.entity` 的条目因此也不再「不加字段」（见上表 `hn/jn/tn`）。

**同一场并多篇公告时，名单出处按条各自落**（2026-12-21 修）：`s3_parse.dedupe_same_race` 把
報名名單 / 補充報名并进正式名单时，只在早那篇公告出现的马（如 `au-basanite` 試金石：只在
2017-10-30「報名馬匹名單」，不在 2017-11-02「最後宣佈出賽馬匹名單及排位」）若沿用该场
`article_url`，马匹页「原站」点过去查无此马。`entries.csv` 每行自带 `doc_url`，`facts.py`
读入、`s5_export.py` 按 `(race_uid, horse_uid)` 的 `doc_url` 取该篇的 `announce_date` /
`article_url` / 存档地址（`doc_date` 映射来自 `manifest.csv`）。`race.source` 仍是主记录那一篇；
各篇公告各自的出处与原始名单见下面的 `announcements`。

**按公告分表 `race.entity.announcements`**（2026-12-21 新增，追加在 `source` 之后；`entity/v4` 不变）：
同一场赛事并了多篇公告时，`race.entries` 仍是并集（按 `horse_uid` 去重，老读者不受影响），
`announcements` 把各篇公告的**原始名单**按公告时间升序列出，每篇带自己的出处与名单：

| 位置 | 字段 | 取值 | 缺省 |
| --- | --- | --- | --- |
| `race.entity.announcements` | — | 数组，按 `(announce_date, doc_url)` 升序 | 旧并集补录场无此键（页面回退并集单表） |
| `announcements[*]` | `doc_url` | 该篇公告原站地址 | 恒为字符串 |
| `announcements[*]` | `announce_date` | 该篇公告日 `YYYY-MM-DD` | 恒为字符串 |
| `announcements[*]` | `title` | `manifest.csv` 的公告标题 | 恒为字符串 |
| `announcements[*]` | `source` | 同 `race.source` 形状：`article` / `attachment` 各 `{url, archive_url}` | `attachment.url` 可为空串 |
| `announcements[*]` | `entries` | 该篇公告的原表名单（字段同 `race.entries[*]`，含 `hn/jn/tn`；`race_uid` = 合并后赛事 uid） | 非空数组 |

同一匹马同时出现在報名表与正式出賽表时，两边的 `announcements[*].entries` 各有它的一行
（原表逐篇保留，字段取该篇自己的解析值），而 `race.entries` 并集里只出现一次。数据来自
`cache/doc_entries.csv`（`s3_parse.py` 在 `dedupe_same_race` 之前留的逐篇原始名单，并把
doc 级 race_uid 映射到合并后赛事；`s3b_identity.py` 同步改写人物 uid；`facts.py` 读入，
`s5_export.py` 按 `doc_url` 分组、补 `hn/jn/tn` 与出处；`s5_export` 并集补录时按 `doc_url`
合并上一版 announcements，页面按公告分组折叠展示）。

**出处是逐场落的，不是公告级**：`race.article_url` / `race.attach_url` 两列（S3 写 `article_url`，
`facts.py` 组装时按 `article_url` 从 manifest 回填附件直链）。越洋「賽馬日」一篇公告拆出好几场，
只有正赛的 uid 等于公告 uid——早先 `s5_export` 拿 race_uid 去查 manifest，其余场次全部查空，
2813 场里 2590 场连原站地址都没有（2026-12 修）。所以 `source.article.url` 的取值顺序是
「本场 `race.article_url` → 公告级 meta 兜底」，`archive_url` 再按这个 url 去 `cache/archive.csv` 查。

**确定性**：详情文件里**没有时间戳**（`_meta` 只有 schema / kind / uid），索引里也没有。
同一份数据连跑两次，除 `manifest.generated_at` 外字节完全一致——已实测 28,195 个文件
两次拆分 sha256 全相同（内容没变，连 `generated_at` 也是沿用的）。

**清理**：`s6c_split_public.py` 拆分前整棵 `public/data` 删掉重建，所以 v3 遗留的
`horses|races|persons/shard-*.json` 与 `search/rows.json` 自动消失；桶目录是重建后才创建的，不会被误删。
`--char-shards` 仍可额外生成 `search/name-*.json`（调试用，不进 manifest）。

**验收**（`pipeline/check_data.py` 产物层，失败 exit 1）：

| 断言 | 内容 |
| --- | --- |
| A | 索引 uid 集合 == 详情文件 uid 集合（三类各查） |
| B | `manifest.counts` == 索引行数 == 详情文件数 |
| C | 马匹：桶内 uid 升序，且「桶名升序拼接」== 全量 uid 升序（跨桶翻页的唯一保障） |
| D | `entries[*].a` 只能是 `null` 或 `https://web.archive.org/web/…` |
| E | `race.entries[*]` 的 `hn/jn/tn` 三个键都在；`hn` 非空字符串，`jn/tn` 只允许字符串或 `null` |
| F | `horse.entries[*].rn` 非空、`ad` 形如 `YYYY-MM-DD` |
| G | `person.horse_names` 与 `horses` 等长、同序，且逐条等于该马在索引里的主名 |

E/F/G 只在 `manifest._meta.rev == 2` 时核对；rev 1 的旧产物没有这些键，报 WARN 不判失败。

C 只对马匹成立：赛事索引按契约是 `race_date` 倒序（`aus-2026-1107-…` 必然排在
`aus-2026-1105-…` 之前），与「桶内 uid 升序」互斥；赛事/人物又是单文件、前端不跨桶翻页，
桶只是派生属性。所以这两类改查它们**声明的排序键**（赛事：日期倒序 + uid；人物：role + uid），
不把 uid 升序硬套上去，也不改数据语义。

### 4.2.1 跨站译名字典 `cross/person-names.json`（2026-12-16）

**给兄弟站（yunji-web / kzn-web 等）消费的名称产物**：只读真源 `data/persons/*.jsonl`，
由 `pipeline/s5c_cross.py` 生成，`s6c_split_public.py` 原样复制进 `public/data/cross/person-names.json`
（随 Pages 发布，线上 `.../data/cross/person-names.json`，GitHub Pages 带 CORS `*`）。

```json
{
  "_meta": {"schema": "cross/person-names/v1", "updated": "2026-12-16",
            "count": 3676, "roles": {"jockey": 1360, "trainer": 2316},
            "fold": "NFKC + lower + 去空白 / . / ・ / · / •"},
  "persons": [
    {"uid": "j-christophe-lemaire", "role": "jockey", "hk": "李慕華", "sc": "李慕华",
     "en": "Christophe Lemaire", "original": "Christophe Lemaire",
     "aliases": ["Christophe Lemaire", "李慕華", "李慕华", "Ｃ．ルメール"]}
  ]
}
```

- `aliases` = 该人物全部写法（`original` / `en` / `hk` / `sc` + `variants`，含 2026-12-16 新增的
  日文名 `ja`）；消费端按 `_meta.fold` 归一化后建 `(role, folded) → sc` 索引，展示层只取简体 `sc`。
- **只提供译名，不替代各站数据**：消费站不复制进本仓 `data/`、不改比赛/血统数据里的 `騎手` / `調教師`
  原值（筛选内部值、URL、编辑台回写一律保持原值）；展示层只把外文表记姓名替换为中文，
  查不到 / 未配置 / 加载失败一律**回退原文**。
- 消费站配置在各自 `config/sire.json` 的 `site.cross_site.maming_tongyi`（空串 = 关闭，fail-closed），
  构建期注入 `YJ_SITE.crossSite.mm`，前端由 `front/public/person-names.js` 经 `YJ.cache` 的
  `personNames` 条目（12h）拉取。本地联调可用 `?mmdev=1` 指向本机 `http://127.0.0.1:9094/maming-tongyi/`。
- 同名冲突（同一角色下同一写法指向不同译名，如个别英文拼写变体）由消费端标记歧义、回退原文；
  仅「外文表记」（含拉丁字母或片假名）的姓名参与替换，日文汉字姓名保持原文。

### 4.2.2 跨站马名字典 `cross/horse-names.json`（2026-12-18）

**给兄弟站（deep-impact-global-stakes 种公马树等）消费的马名产物**：只读真源 `data/horses/*.jsonl`，
由同一个 `pipeline/s5c_cross.py` 生成，`s6c_split_public.py` 原样复制进 `public/data/cross/horse-names.json`
（随 Pages 发布，线上 `.../data/cross/horse-names.json`，GitHub Pages 带 CORS `*`）。

```json
{
  "_meta": {"schema": "cross/horse-names/v1", "updated": "2026-12-18",
            "count": 21799, "fold": "NFKC + lower + 去空白 / . / ・ / · / •"},
  "horses": [
    {"uid": "jp-contrail", "hk": "鐵鳥翱天", "sc": "铁鸟翱天", "en": "Contrail",
     "original": "コントレイル", "birth_year": 2017, "jbis_id": "0001237042", "origin": "JPN",
     "aliases": ["コントレイル", "Contrail", "鐵鳥翱天", "铁鸟翱天"]}
  ]
}
```

- `aliases` = 该马全部写法（`original` / `en` / `hk` / `sc` + `variants`，目前马匹无 variants）；
  消费端按 `_meta.fold` 归一化后建索引，值取简体 `sc`，对照取港译繁体 `hk`。
- **同名马必须复核**：`Silver State`（2023 爱尔兰）与日产 `シルバーステート`（2013）英文同形，
  消费端优先用 `jbis_id` 精确匹配；退回名匹配时必须用 `birth_year` 复核（缺生年且写法唯一才可接受，
  生年不符一律判未命中并回退原文）。
- **只提供译名，不替代各站数据**：消费站不改数据里的马匹原名（筛选 / URL 内部值保持原值）；
  展示层未命中 / 未配置 / 加载失败一律**回退原名**。
- 与人物字典同源约定：消费站配置在各自站点配置的 `site.cross_site.maming_tongyi`（空串 = 关闭，fail-closed）。

### 4.3 检索

- 演示期：行级 `data-q`（原文+英文+港译+简体+自译+简称+国籍，小写空格拼接），
  纯前端 `includes` 过滤，一次渲染 55 行没有压力。
- 全量后：索引页**不能**一次渲染 2 万行。列表数据来自 `index/`（列式、按桶取），
  详情按需读 `horses|races|persons/{p}/{uid}.json`；搜索走 `search/all.json`
  （构建期生成，「归一化名称 → 实体列表 + 位掩码」，值必须是列表：同名不同实体是常态）。
  `search/rows.json`（7 MB 的加权轮转扁平行）已停用，翻页顺序 = 索引行序
  （马匹列表例外：页面装配全量后按「生年倒序 → 同生年地区分组」重排，见 §4.2）。

### 4.4 赛事地区 `venue_country`

- **口径**：`venue_country` = 场地名的国家前缀（`common.venue_country_of()`）——「英國新市場馬場」→ 英国，
  「澳門氹仔馬場」→ 中国澳门（港澳带「中国」前缀），繁体前缀转简体；**只有认不出场地时**才退回公告的地区桶。
- **为什么不能按公告地区回填**：越洋公告会把好几个国家的赛事排在同一个「賽馬日」里，公告桶只有
  「英国/爱尔兰」「澳洲/新西兰」这种粒度，回填就会出现「英國新市場馬場 · 日本」这种行列不符
  （2026-12 实测 511/2813 行错，用户报的就是这个）。
- **场地本身缺失**（纯名单公告没有信息行，`venue = NULL`）才用地区桶——那是当时唯一能拿到的证据。
- **实现位置**：`s3_parse` 写 CSV 时按它算；`s5_export` 组装时**再按 `venue` 重算一遍**，
  这样旧 CSV 里回填错的行不必重解析也能纠正（`entries` 里的 `hn/jn/tn` 同属「组装侧重算」这一类）。


---

## 5. 历史关系模型（存档）

> **2026-12-10 起不再用于建库。** 真源已换成 `data/` 的分桶 JSONL（§4.2，组装器 `pipeline/s5_export.py` +
> `pipeline/store.py`），`pipeline/build_db.py` 与 `cache/maming.sqlite` 已删除。
> 本节与 [`db/schema.sql`](../db/schema.sql) 保留为 **v3 关系模型的结构记录**，用途只剩一个：
> S3/S4 写出的 `cache/*.csv` 的列名与语义仍照着这份模型定义 —— 查「这一列是什么意思」看这里。

结构以 [`db/schema.sql`](../db/schema.sql) 为准（v3）。要点：

| 表 | 一句话 | 不要做的事 |
| --- | --- | --- |
| `race` / `horse` / `person` | 事实字段 | 不放名称列 |
| `name` | 四栏名称，一行一栏，带 `source_url` / `archive_url` / `decided_at` | 不存 `sc`；同日同栏只能一个 `is_primary` |
| `entity_alias` | 简称，多对一，`seq` 定顺序 | 不进 `name` 表 |
| `entry` | 出赛名单（这场比赛的这匹马） | 不做赛果维护，`finish` 多为 `NULL`，不用 0 代替 |
| `xid` | 外部 ID（jbis / netkeiba） | 不拿外部 ID 当主键 |
| `archive` | IA 快照 | 原件不入库 |
| `review_queue` | 待人工确认 | 简称撞车、名称合并都进这里 |
| `override_apply` | 人工层套用流水 | 覆盖本身不落库，落 `name-overrides.json` |

`name.field` 的 v3 存档 `CHECK` 约束为 `original` / `en` / `hk` / `own`；v4 起新增 `ja`
（只作非主名行的日文名，见 §2.1，不进主名位）。加 `folk` 时要先改这里。

---

## 6. 存档（Internet Archive）

对外引用**只有一种**：`https://web.archive.org/web/{ts}/{url}`。

| 项 | 定稿 |
| --- | --- |
| 提交方式 | `GET https://web.archive.org/save/{url}`（匿名即可，**302 同步返回快照**，无 job 轮询） |
| 禁止 | `POST /save`（匿名 401 `You need to be logged in`） |
| 间隔 | **≥10s**，单线程串行，`--max-time 90` |
| 幂等 | 同一 URL 重复提交返回已有 `ts`，不重抓 |
| 先探 | `CDX` 查询命中则记 `capture_method = cdx_existing`，不再提交 |
| 归档对象 | 正文内联表格型 → 只提 `article`；仅有附件链接型 → `article` + `attachment` |
| 失败 | 4xx / `blocked-url` → `failed` 并保留原链接；5xx / 超时 → `pending`，下轮重试（最多 3 次） |
| 401 | 匿名口径被收紧 → 整批停、切 SPN2（需账号）；**不得记成「未存档」** |
| 页面 | 有存档 → 「公告原件 ↗」指回放（右注 Internet Archive · 回放）；无存档 → 「原站链接 ↗」+ 右注「未存档 · 原站域名」，不渲染成错误 |

`archive` 表空着不影响站点可用：`source.url` 永远在。

---

## 7. 页面契约

### 7.1 路由（现役 9 条，全部静态入口 / 运行期取数）

| 路由 | 页面 | 数据 |
| --- | --- | --- |
| `/` | 名称档案：搜索 + 5 段筛选 + 平铺一张表（马匹默认） | `index/*` + `search/all.json` |
| `/horses/` | 马匹列表 | `index/horses/{p}.json` |
| `/races/` | 赛事列表 | `index/races.json` |
| `/jockeys/` | 骑师列表 | `index/persons.json`（`role = jockey`） |
| `/trainers/` | 练马师列表 | `index/persons.json`（`role = trainer`） |
| `/horse/` | 马匹详情外壳：名称五栏 + 简称 + 档案 + 血统 + 出处 | `?uid=` → `horses/{p}/{uid}.json` |
| `/race/` | 赛事详情外壳：名称五栏 + 简称 + 比赛页记录 + 名单 | `?uid=` → `races/{p}/{uid}.json` |
| `/person/` | 人物详情外壳：名称五栏 + 简称 + 档案 + 本场关联 | `?uid=` → `persons/{p}/{uid}.json` |
| `/edit/` | 编辑台：`?tab=names`（改名 / 自译 / 简称）/ `?tab=merge`（归一复核） | `edit/names.json` + `review/merge.json` |

**构建产出 = 9 个 HTML**。实体不急生成静态页：`getStaticPaths` 摊开实体等于把实体数写进构建时间，
新增一条数据就得整站重建（2026-12 前就是这样，28,215 页）。现在详情走 `?uid=`，加数据只加文件。

**作废路由**（不要再建）：`/horse/{uid}/`、`/race/{uid}/`、`/person/{uid}/`（改成查询串）、
`/sources/`、`/edit/merge/`（并入 `/edit/?tab=merge`）、`/persons/`、`/dict/`、`/name/`、
`/calendar/`、`/country/`、`/curation/`。

### 7.2 版式骨架（对齐 yunji-web，逐值同源）

**令牌**（`src/styles/global.css` 的 `@theme`）

| 语义 | 值 | 用在哪 |
| --- | --- | --- |
| `primary` | `#0aa7a0` | 栏目标题竖条、选中态竖条、链接 |
| `accent` / `accent-foreground` | `#e6f6f5` / `#0b6b64` | 侧栏选中底、L1 港译标签 |
| `foreground` / `secondary-foreground` | `#0a0a0a` / `#171717` | 正文 / 标题 |
| `muted-foreground` | `#737373` | 标签、次要文字 |
| `border` | `#e5e5e5` | 全部发丝线 |
| 等级色 | G1 `#d5302a` / G2 `#0a3b7e` / G3 `#087220` | 行业语义色，唯一例外 |

**骨架**

| 部位 | 规格 |
| --- | --- |
| 左侧导航 | 220px 固定；logo 30×30 圆角 8 实心 primary；站名 15/600 + 11px 副名；分组标签 11.5/600 字距 1.5；导航项 14px `padding:9px 10px` 圆角 8；选中 = `accent` 底 + 3px 竖条（伪元素） |
| 页标题 | 14/700 字距 1 + 4×16 圆角 2 竖条；`padding:18px 24px 16px` |
| 栏目标题 `.sec` | 同款竖条 + 14/700；`margin:36px 0 12px`；右侧 `.sec-right`（11.5px 灰）放计数或筛选 |
| 名称栏 `.names` | 斜杠分隔：标签 10.5/600 字距 1.5 大写，值 19/600，**主名 30/700 且标签转 primary**；空槽写「—」 |
| 简称行 `.aliasline` | 名称栏下方 12px；标签同上小标；值用 `.chip` 胶囊，`title` 挂 `note` |
| 缝线资料表 `.info` | `display:grid; gap:1px` + 容器底色 = 1px 发丝线；行 `padding:9px 16px`，键 74px / 11.5 灰，值 13.5/500 |
| 数据表 | 13.5px；表头 12.5/600 底色 `muted/40` `padding:9px 13px`；单元格 `padding:8px 13px`；末行去下边框 |
| 分段控件 `.seg` | 32px 高、圆角 8、1px 边框、内格 1px 分割；选中 = primary 实底白字 600 |
| 宽表 | 九列名称档案表在 `.card.scroll` 内，`min-width:1060px`，窄屏整表横向滚动，不裁列 |
| 断点 | 单断点 860px：导航横向滚动、内容单列 |

三条不可退让的原则：**不用卡片堆内容**（分区靠 36px 留白）、**发丝线只有一种**（1px `#e5e5e5`）、
**强调只有一处**（primary 只给竖条、主名标签、选中态）。

### 7.3 索引表列序（定稿）

`类型 | 原文 | 英文 | 港译 | 简体 | 自译 | 简称 | 国籍 | 状态`

- 类型：马匹 / 赛事 / 骑手 / 练马师（不再带「· 2 号」这类赛事上下文）。
- 国籍：马匹取产地、赛事取举办地、人物取国籍。**只放国籍，不塞其他副信息**（旧的「说明」列已删）。
- 状态：已确定 / 待确认 / 公告直取（赛事、骑手、练马师直接取自公告，未做交叉核对；
  用中性描边徽章，**不占 L2 的灰底**——L2 是民间通译，混用等于把 L1 港译标成二级）。
- 筛选 5 段：全部 / 马匹 / 赛事 / 骑手 / 练马师。

### 7.4 空态与未确认态

| 情况 | 展示 |
| --- | --- |
| 缺某一栏名称 | 值写「—」，灰色；不写「待接入」长句 |
| `curation = pending` | 马匹页顶部细提示「本区译名未纳入维护」；索引状态「待确认」 |
| 无简称 | 简称列写「—」；不显示「暂无简称」 |
| 无血统 | 空态卡「本区暂不维护血统」/「JBIS 待接入」，说明字段同形可扩 |
| 无存档 | 「原站链接 ↗」+ 右注「未存档 · 域名」（2026-12 起：出处必须可点，哪怕没赶上存档；站内仍不转载正文） |
| 无公告记录（核对台选中导入的历史马，`data-src/legacy-horse-seed.csv` 1,287 匹） | 出处记录右注「数据来源于网络」，正文写明「暂无赛马会公告记录，档案整理自维基百科、WPStud 等网络公开资料」；不摆四列空表、不写「0 场公告 / 暂无公告记录」。判定条件：`entries` 为空（当前数据与种子 1,287 匹一一对应） |
| 未抓赛果 | 不建「赛果」区块（本阶段根本没有这个区块） |

### 7.5 组件

组件已改为运行期渲染函数（`src/scripts/render/*.ts`），不再有 `.astro` 组件；版式与 class 与原组件逐值一致。

| 渲染函数 | 输入 | 输出 |
| --- | --- | --- |
| `render/names.ts` | `nameCols(names)` | 名称栏（5 列，含简体的灰/亮两态） |
| `render/aliases.ts` | `names` | 简称行（无简称时整块不渲染） |
| `render/info.ts` | `rows[]` | 缝线资料表 |
| `render/pedigree.ts` | `pedigree` | 血统图（5 代） |
| `Base.astro` | `title` / `nav` | 外壳、侧栏、页脚（唯一保留的 Astro 组件） |

---

## 8. 变更记录

| 版本 | 日期 | 变更 |
| --- | --- | --- |
| `cross/horse-names/v1` | 2026-12-18 | 新增跨站马名字典 `data/cross/horse-names.json`（`pipeline/s5c_cross.py` 同时导出，`s6c` 复制到 `public/data/cross/`），给兄弟站展示层按原名取简体 / 港译，带 `birth_year` / `jbis_id` 供同名复核 |
| `cross/person-names/v1` | 2026-12-16 | 新增跨站译名字典 `data/cross/person-names.json`（`pipeline/s5c_cross.py`，`s6c` 复制到 `public/data/cross/`），供 yunji / kzn 展示层把 `騎手`/`調教師` 外文表记替换为简体中文名（回退原文） |
| `store/v1` | 2026-12-10 | P4：真源迁到 `data/` 分桶 JSONL，删除 sqlite 与 build_db，新增 store/facts/s6c |
| `names/v4` | 2026-12-09 | 站点改「9 个静态入口 + 运行期取分类 JSON」：产物从分片改为「列表索引 + 一实体一文件」，实体详情走 `?uid=` 运行期渲染；`/sources/` 与 `/edit/merge/` 下线 |
| v3 | 2026-11-24 | 结构定稿：只剩名称档案 + 编辑；名称拆六栏（含派生简体、人工简称）；删除首页 / 赛果 / 生涯 / 对照 / 赛历 / 地区页；人物拆骑手与练马师 |
| v2 | 2026-11-24 | 新增 `curation` 分层（抓取全量 / 维护日本）；JBIS 血统接检索页 |
| v1 | 2026-11-23 | 初版：三级译名 + 全站页面规划 |
