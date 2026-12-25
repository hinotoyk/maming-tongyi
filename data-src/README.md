# data-src · 种子数据

人工核对过、体积小、需要长期留存的数据。生成物请放 `public/data/`，原件放 `cache/`。

| 文件 | 内容 | 来源 |
| --- | --- | --- |
| `hkjc_entries_index.csv` | 956 条「出賽馬匹名單」公告索引（日期/地区/标题/URL），2017-07-07 ~ 2026-11-20 | `pipeline/s1_classify.py` 生成 |
| `race-facts.csv` | 61 场「獲選馬匹名單」赛事的官方赛日/马场（2017–2026 香港国际赛事 + 2019–2026 冠军赛马日），逐行带官方赛果页出处 | 2026-12-16 按 HKJC 官方赛果页核实 |
| `horse-name-seed.csv` | 63 匹日本马的中·日·英名称对照（含「前译名/民间」列） | 2026-11-02 人工整理 |
| `legacy-horse-seed.csv` | 1,287 匹无公告记录的历史马（日本 325 + 非日本 962；日文原名/英文/港译繁体/简体/生年/性别），s5 并入真源 | 2026-12-24 维基/WPStud 核验 + 核对台勾选（名称来源记「网络」）；2026-12-25 用户裁定非日本 962 匹入库 |
| `horse-overrides.json` | 马匹实体人工覆盖层（按 uid 改 names / 生年 / 性别 / 血统等），s5 在并集前套用 | 2026-12-24（修 jp-snowfall / jp-inti 的 JBIS 错配）；2026-12-25（非日本 1290 核对：45 条系统字段订正，其中 3 个港译按 WPStud 改定） |
| `jockey-name-match.csv` | 483 名骑手的中日英对照与匹配状态 | 2026-11-02 人工整理 |
| `person-name-variants.csv` | 人物「其他写法」种子：骑手/练马师的日文名（`ja`）与英文异写（`en`），逐行带出处 | 2026-12-16 人工核对（netkeiba 骑手档案、维基百科《騎師》） |
| `samples/20261120_MileChampionship_FinalDecl_C.docx` | 一哩冠军赛最终名单附件样本，用于验证解析器 | 香港赛马会公告附件 |

## 字段说明

**hkjc_entries_index.csv**

| 列 | 说明 |
| --- | --- |
| `date` | 公告发布日期（`YYYY-MM-DD`），非赛日 |
| `region` | 赛事所属国家/地区（按标题关键词判定，非马匹产地） |
| `title` | 原始繁体标题 |
| `url` | 公告地址（已统一 https） |

**race-facts.csv**

人工核实的赛事事实（官方赛果页）。`s3_parse.py` 在获选名单合并之后读取，只对表里列出的
`race_uid` 覆盖 `race_date / venue / venue_country`；未命中的行会打印提示（uid 改名要同步改表）。

| 列 | 说明 |
| --- | --- |
| `race_uid` | 赛事 uid（与 `cache/races.csv` 一致） |
| `race_date` | 官方赛马日（`YYYY-MM-DD`） |
| `venue` / `venue_country` | 马场与所属地区（`沙田馬場` / `中国香港`） |
| `source_url` | 出处：HKJC 官方赛果页 `https://racing.hkjc.com/racing/information/Chinese/Racing/ResultsAll.aspx?RaceDate=YYYY/MM/DD` |
| `decided_at` | 核实日期 `YYYY-MM-DD` |
| `note` | 备注（不进管线逻辑） |

> 为何需要：HKJC「獲選馬匹名單」公告正文不含赛日，解析出的 `race_date` 会是空；
> 没有赛日赛事会排在列表最后、年份筛选也筛不到，所以逐场用官方赛果页核实后写进这层。

**horse-name-seed.csv**

| 列 | 说明 |
| --- | --- |
| `id` | 行号 |
| `馬名` | 日文原名（假名） |
| `欧字` | 罗马字 |
| `生年` | 出生年 |
| `现有香港馬名` | 港译 |
| `名单译名` | 港译的另一版本（公告用名） |
| `前译名/民间` | 民间通译或旧译 |
| `赛绩` | 战绩档位 |
| `状态` | `一致` / `待补` 等核对状态 |

**legacy-horse-seed.csv**

| 列 | 说明 |
| --- | --- |
| `uid` | 马匹 uid（`<产地前缀>-<英文名slug>`，与站内无冲突；同名异马用 `-<生年>` 后缀，如 `gb-morshdi-1998` / `au-scintillation-2000`） |
| `en` / `original` | 英文名 / 原文（有日文原名则填，否则同英文名） |
| `hk` / `sc` | 港译繁体（香港繁体）/ 简体（逐字派生，`sc` 只作种子核对，入库时实体 sc 按 hk 现算） |
| `birth_year` / `sex` / `sex_cn` | 生年 / 代码（M/F/G）/ 中文（雄/雌/骟） |
| `origin` / `country` | 产地代码 / 中文国名（日本 JPN/日本；非日本按出生地 IRL/USA/GBR/AUS/FRA/NZL/DEU/CAN/ARG/BRA/ZAF） |
| `name_source` / `decided_at` | 名称出处（统一写「网络」）/ 核对日期 |
| `wiki_url` | 维基条目（有则填，仅留档） |
| `note` | 校验备注（繁体补/改、同名裁定等） |

> 这批马没有 HKJC 公告记录（`entries` 为空），`s5_export.py` 在组装时把它们并入 horses；
> `curation` 按 SCHEMA §1.2 只用日本籍记 `curated`，非日本种子记 `pending`（维护状态，不影响名称与检索）。
> `check_data.py` 的名称出处检查同时接受本文件与 `cache/names.csv`。
> 1,287 行 = 日本 325（2026-12-24）+ 非日本 962（2026-12-25：可直接导入 933 + D5 英文同名异马 16 + D6 中文撞名 13）。
> 非日本 1290 中另有 326 匹系统已有（其中 45 条字段差异按 2026-12-25 用户裁定写入 `horse-overrides.json`），
> Acatenango / My Swallow 无译名未导入。

**horse-overrides.json**

`entries.{uid}` 为按实体键的最小覆盖（`names` 只更新给出的子栏），s5 在并集前套用，避免
cache 里的旧值/错值把修正盖回去。以 `_` 开头的键是备注/出处元数据，s5 与补丁脚本都会跳过：

- `jp-snowfall`（JBIS 0001270243，2018-02-09 牝）、`jp-inti`（JBIS 0001189892，2014-04-08 牡），原为 JBIS 自动匹配错马。
- 2026-12-25 非日本 1290 核对：45 条系统字段差异按用户裁定写入——24 条生年差 1 年、18 条系统缺生年改取选中值；
  `us-imperial-hint` / `ire-magic-wand` / `us-stormy-liberal` 三个港译按 WPStud 改定
  （`_name_source` / `_name_decided_at` / `_name_url` 供 `check_data.py` 核出处）。`ire-marsha` 只补生年 2013，
  港译保留系统「天將瑪莎」（WPStud「天將馬莎」按 HKJC 出賽表改「瑪」，不改系统）。

**jockey-name-match.csv**

| 列 | 说明 |
| --- | --- |
| `项目騎手` | 本地库里的骑手写法 |
| `写法` | 汉字 / 假名 / 拉丁 |
| `出赛次数` | 出现频次 |
| `名单人名` | 港译公告里的英文名 |
| `名单译名` | 港译中文名 |
| `国籍` | 所属国家/地区 |
| `状态` | `已对上` / `名单无此人` 等 |
| `映射依据` | 匹配凭据 |

> 这两张表是 L2（民间通译）层的起点，也是校验 L1（港译）覆盖率的基准集。

**person-name-variants.csv**

人物「其他写法」的人工种子：`s4_names.py` 读入后只生成**非主名行**（`is_primary = 0`），
进人物页 / 列表页「其他写法」与检索（`m` 位 `j`），不争主名、不进分级、不改 `hk`/`sc`。

| 列 | 说明 |
| --- | --- |
| `person_uid` | 人物 uid（`j-*` 骑手 / `t-*` 练马师），必须已存在 |
| `field` | `ja` = 日文名（外来骑手片假名 / 日本骑手日文汉字）；`en` = 英文异写；`hk` = 港译异写 |
| `lang` | 语言标记（`ja` / `en`） |
| `value` | 写法本身（`ja` 必须与任一主名折叠后不同，否则不入库） |
| `source_url` | 出处（netkeiba 骑手档案 `https://db.netkeiba.com/jockey/{id}/`、维基百科《騎師》等，必填） |
| `decided_at` | 核对日期 `YYYY-MM-DD` |
| `note` | 备注（不进管线逻辑） |

> 只收人工核对过的写法：`jockey-name-match.csv` 里已对上的骑手取该表日文名（片假名 + 港译
> 繁体字形不同的日文汉字），并经 netkeiba 骑手档案核对；`j-elione-chaves`（`Ｅ．シャベス`）、
> `j-ryan-curatolo`（`Ｒ．クアトロ`）、`j-marie-velon`（`Ｍ．ヴェロン`）、`j-c-y-ho`（`Ｃ．ホー`）
> 为 2026-12-16 新增。练马师待有经核对的日文名来源再补（本文件 `person_uid` 同样支持 `t-*`）。
