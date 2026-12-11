# 管线（P0）

单阶段单文件，阶段之间只通过文件传递，互不 import。中间件落在 `cache/`（gitignore），
正式产物落在 `data-src/` 与 `data/`（入库，`data/` 是数据真源），部署产物 `public/data/`
由 `s6c_split_public.py` 从 `data/` 拆出（构建产物，gitignore）。

## 阶段

| 阶段 | 脚本 | 输入 | 输出 | 状态 |
| --- | --- | --- | --- | --- |
| S0-1 | `s0_enumerate_all.py` | 香港赛马会赛马新闻 API | `cache/all_titles.json`（19,432 条标题） | ✅ 已跑通（支持 `--since/--until/--merge` 增量） |
| S0b | `simulcast.py` | 官方 CMS 的越洋 `Entries` 节点 | `data-src/simulcast_entries.csv` | ✅ 已跑通（契约见 `docs/SOURCES.md`） |
| S1 | `s1_classify.py` | `cache/all_titles.json` | `data-src/hkjc_entries_index.csv`（961 条，全量入队） | ✅ 已跑通 |
| 共用 | `common.py` | — | 路径 / CSV / slug / 简体派生 / 表头与名单表解析 | ✅ |
| 共用 | `store.py` | — | 真源 `data/` 的唯一读写层（分桶 JSONL，原子写、桶内 uid 升序、没变不重写） | ✅ |
| 共用 | `facts.py` | — | 唯一把 `cache/*.csv` 读成内存事实的地方（取代旧 sqlite 工作库） | ✅ |
| 共用 | `jbis.py` | — | JBIS 三个页面的抓取与解析（检索 / 基本情報 / 5 代血統），出网仍走 netguard | ✅ |
| S2 | `s2_fetch_docs.py` | 索引 CSV（**956 条全量，不按地区过滤**） | `cache/docs/{race_uid}/` + `manifest.csv` | ✅ 小批量跑通 |
| S2b | `s2b_archive.py` | `cache/docs/manifest.csv` | `cache/archive.csv`（= `archive` 表） | ✅ 小批量跑通 |
| S3 | `s3_parse.py` | `cache/docs/`（docx / doc / 内联表） | `cache/races.csv` + `cache/entries.csv` | ✅ 小批量跑通 |
| S3b | `s3b_identity.py` | `cache/entries.csv` + `data-src/entity-merges.json` / `person-splits.json` | 改写 entries 的人物 uid + `public/review/merge.json`（复核页数据） | ✅ |
| S4 | `s4_names.py` | S3b 产物 + JBIS 检索页 + 覆盖层 | `cache/names.csv` + `aliases.csv` + `horses.csv` + `persons.csv` | ✅ 小批量跑通 |
| S4b | `s4b_pedigree.py` | `cache/jbis.csv` + JBIS 血統页 / 基本情報页 | `cache/pedigree.csv` + `jbis_profile.csv` | ✅ 分批跑（10s/匹） |
| S5 | `s5_export.py` | `cache/*.csv`（经 `facts.py`）+ 上一版 `data/` | `data/`（真源：分桶 JSONL + 索引 + manifest + 检索） | ✅ |
| S6c | `s6c_split_public.py` | 真源 `data/` | `public/data/`（部署产物：一实体一文件；断崖闸 + 覆盖闸） | ✅ |
| S7 | `check_data.py` | 真源 + 产物 + 流程 | 通过 / exit 1（三道口径） | ✅ |
| 编排 | `daily.py` | 两个游标 + 上述阶段 | 前进一步 / 补 N 天 | ✅ |

## 三条踩过的线

### 地区怎么判（S1 与 S3）

索引里的 `region` 决定 uid 前缀（`saf-` / `jra-` / `aus-`…），所以它必须可靠。判据优先级：

1. **场地**（最准）：名单表信息行写着「南非特夫方丹馬場」「英國雅士谷馬場」——场地名自带
   国家前缀，全库 51 个场地无一例外。S3 的 `common.country_of_venue()` 直接截前缀。
2. **标题关键词**（S1 用）：S1 拿不到正文，只能看标题。同名赛事会撞——「大都會錦標」在
   南非、「女皇伊利沙伯錦標」日本澳洲各有一场——所以这条只是兜底。
3. **人工兜底**：`data-src/region-overrides.json`，键是标题片段，值是地区名。改词表怕
   误伤别处时写在这里，不必动代码。

`s1_classify.py` 每次运行都会按当前词表把**全部**索引行重判一遍（地区是标题的纯函数），
所以补词之后 2018 年的旧公告也会跟着改，不只是新抓的那几条。改地区 = 改 uid = 改 URL，
这一点在动词表前要想到。

### 公告的三种终态（S2）

| status | 含义 | 下一轮 |
| --- | --- | --- |
| `ok` | 抓到了 docx / doc / 内联表 | 跳过 |
| `giveup` | 源里没有名单（故障通知、空壳页、只有 PDF） | 跳过，`--retry-giveup` 可强制重试 |
| `partial` / `failed` | 还没抓到（网络、风控、附件没下成） | 重试 |

`giveup` 有 3 天宽限（`GIVEUP_AFTER_DAYS`）：附件常常比正文晚几小时才贴上，当天就判死会漏。
实测这 3 条每轮各发 1 个请求、各解析一次，日志里永远是「新增 3」——加终态才安静。

### 产物怎么分桶（S5 真源 / S6c 产物，v4）

> **2026-12 已改**：本节原讲 `shard-NNN.json` 分片。现在真源是 `data/` 的分桶 JSONL（一桶一文件、
> 一行一实体），部署产物是「列表索引 + 一实体一文件」——`public/data/index/` 放列表（马匹按 `uid[:2]`
> 前缀分桶，赛事 / 人物各单文件），`public/data/{horses,races,persons}/{p}/{uid}.json` 一实体一文件。
> 下面关于「按 crc32 分配」的描述是 v3 的记录，保留只为说明当初为什么不做位置切片。契约见 `docs/SCHEMA.md` §4.2。

~~`public/data/{horses,races,persons}/shard-NNN.json` 按 `crc32(uid) % 片数` 分配，不按位置切片。~~
位置切片下插入一条实体，它后面每个分片都要整体挪一格（实测 +40 匹马 → 58 个分片全重写、
单次提交 127 万行）。v4 一实体一文件，插入一条只多一个文件，这个问题的起因已不存在。

列表顺序仍**只有一份**：索引文件里的行序就是翻页顺序（horse 按 uid、race 按 race_date DESC + uid、
person 按 role + uid），前端按桶名升序拼接后与全量序一致（`check_data.py` 的 C 项断言这条）。

`search/all.json` 的键序同理：`common.norm_variants()` 必须返回**固定顺序**（原样→简体→繁体），
早先用 set 收集再遍历，字符串 hash 每进程加盐，同一份真源跑两次差 4.3 万行。

### 并集（S5，只增不删）

`s5_export.py` **不「按当前 CSV 全量重建」**：它在写 `data/` 之前先把上一版 `data/`
读进内存，与本次 CSV 结果按 uid 取并集。原因很具体——输入 `cache/*.csv` 是由 `cache/docs`
（gitignore，每台机器各一份）解析的，所以同一份真源会被不同完整度的 cache 反复组装：CI 的缓存
可能比本地旧，本地也可能比 CI 旧。全量重建会让「旧缓存覆盖新数据」**静默**发生。

- 只在本次 CSV → 用本次的；只在旧真源 → 整条带过来（进 `manifest.carry` 计数）；
  两边都有 → 标量字段一律取本次的，`entries` 按业务键取并集（horse: `race_uid`，race: `horse_uid`），
  `person.horses` 取 `sorted(set(旧 ∪ 新))`。
- `data-src/entity-merges.json` 里被并掉的 uid 载入时跳过（旧写法不许复活）。
- 并集后重算全部显示用冗余（`a/rn/ad`、`hn/jn/tn`、`horse_names`、`counterpart`、horse 首场字段）。
- 读旧真源失败 → 报错退出，绝不当成空（那等于丢数据）。
- **两道闸分工**：覆盖闸（公告日不倒退）在 `s5_export.py`、动 `data/` 之前；
  断崖闸 `shrink_guard`（−20%，判「真源 vs 现有部署产物」）在 `s6c_split_public.py`、
  `rmtree public/data` 之前。`--allow-shrink` 只对产物生效，`--allow-regress` 两个脚本都有。
- `check_data.py` 的 E/F/G 三条专查并集留下的累积形态（去重键膨胀、悬空引用）。

要给真源做减法，只能用 `python pipeline/s5_export.py --no-carry`（回到按当前 CSV 全量组装，会真删实体）。
它适用于「修好解析后重导」「删掉一场错误的赛事」这类**有意删数据**的场合；误用会让真源比 CSV 更旧，
而且下一轮正常组装也补不回来（旧真源已经没了）。

## 定时增量（GitHub Actions）

`.github/workflows/incremental.yml` 每天香港时间 02:00 跑一次 `pipeline/daily.py`，
也可以 `workflow_dispatch` 手动触发补历史（`days` 填天数）。

**两条管道各自记游标**，互不等。游标分两套文件，语义不同，别混：

```
cache/state/cursors.json          本机进度（不入库，随 actions/cache 的 cache/ 一起走）
  news       —— 这台机器已经处理完的最后一天（新闻公告）
  simulcast  —— 这台机器已经处理完的最后一天（越洋排位表）

data-src/state/cursors.json       已发布覆盖（入库，由 s5_export 写，daily.py 不写）
  news.last_date     —— 已发布「处理到」哪天 = max(旧值, 本机 news.last_date)
  news.data_through  —— 真源里最近一条公告日 = 真源内 max(announce_date)，仅供核对
  simulcast          —— 原样保留（这条管道不进 DB）
```

`last_date` 与 `data_through` 是**两个不同的量**：处理过的一天可能整天没有新赛事
（排位表 / 更新通知去重后为 0），于是 `last_date` 会领先 `data_through`。
覆盖闸只比 `data_through` 与本次真源内 `max(announce_date)`，倒退才拒绝（`--allow-regress` 放行）。

每次从本机 `last_date + 1` 开始、前进一天；`--days N` 一次补 N 天。为什么分开：
CMS 的排位表赛前 3–5 天就发布，新闻公告要赛前 1–2 天才发，串成一条只会互相等。
另外排位表是**赛前**产物，所以 CMS 那条即便游标追平了，每天仍会 `--ahead 21`
刷新今天起三周（游标只负责历史回补，不负责新鲜度）。

本地跑得比 CI 远不需要克制：本机游标只描述本机，推不推它无关仓库；产物覆盖由覆盖闸兜住。

```bash
python pipeline/daily.py                       # 两条管道各前进一天
python pipeline/daily.py --pipeline news       # 只跑新闻
python pipeline/daily.py --days 7              # 补 7 天
python pipeline/daily.py --date 2026-11-28     # 指定某天，读写游标
python pipeline/daily.py --fast                # 只抓解析，跳过 JBIS/组装/拆分
```

提交用 `GITHUB_TOKEN`，而它推的提交不会触发别的 workflow（GitHub 的防递归规则），
所以工作流末尾会显式 `gh workflow run deploy.yml` 叫起站点构建。

## 跑法

```bash
python pipeline/s0_enumerate_all.py   # 全量约 8 分钟，194 页
python pipeline/s0_enumerate_all.py --since 2026-11-25 --merge   # 增量（每天跑这个）
python pipeline/s1_classify.py        # 秒级

python pipeline/s2_fetch_docs.py --region 日本        # 抓正文 + 附件（断点续抓）
python pipeline/netguard.py report                   # 每批跑完必做
python pipeline/s2b_archive.py --kind article        # 提交 IA（≥10s/请求）
python pipeline/s3_parse.py                          # 解析 → races / entries
python pipeline/s3b_identity.py                      # 人物实体归一（A 档自动并，B 档进复核页）
python pipeline/s4_names.py                          # 名称 + JBIS id（可 --jbis-limit 分批）
python pipeline/s4b_pedigree.py --limit 300          # 5 代血统 + 生日/毛色（断点续跑）
python pipeline/s5_export.py && python pipeline/s6c_split_public.py
python pipeline/check_data.py --partial              # 发布前去掉 --partial
```

## 处理顺序 vs 处理范围

**范围永远是全量。** `region` 只决定队列顺序，不决定是否入队：

```
S2/S3 队列：日本(235) → 香港(25) → 澳洲/新西兰(242) → 英国/爱尔兰(172)
            → 法国(109) → 中东(51) → 德国/欧洲(50) → 其他(~60)
```

先跑日本是为了早出可核对的内容，不是放弃其他地区。**任何阶段都不得出现
`if region == '日本': continue` 这类过滤**——地区只影响排序与 `curation` 初值。

「只维护日本马译名」落在 `horse.curation`，见 `docs/SCHEMA.md` §2.1：

| 阶段 | 对 `pending`（非日本）马的额外动作 |
| --- | --- |
| S2 / S3 | 无，照常抓、照常解析 |
| S4 | 跳过 netkeiba 对齐（`xid` 留空，不算失败） |
| S5 | 不生成 `l2_folk` / `l3_machine`，不进 `review_queue` |

## S2 开工前必须知道的三个坑

1. **附件是协议相对链接**：`href="//res.hkjc.com/racingnews/wp-content/uploads/..."`。
   绝对化时若拼成 `racingnews.hkjc.com/wp-content/...` 会返回 **500**。
   主机白名单：`res.hkjc.com`、`corporate.hkjc.com`、`racing.hkjc.com`。
2. **两种格式**：`.docx` 是真 ZIP（`504b0304`），`.doc` 是 OLE2（`d0cf11e0`）。
   扩展名不可信（实测有 1 份 `.doc` 其实是 ZIP），S3 先按魔数 `sniff_attach_kind()` 路由。
   `.doc` 默认用 `pipeline/doc_text.py` 纯 Python 读（自写 CFB + FIB CLX 分片表，零依赖）；
   只有读不出表时才转 docx：`s3_parse.convert_doc()` 先试 `soffice --headless --convert-to docx`，
   再试 Word COM（Windows，`SaveAs2(...,16)`），都不行才记 `doc-convert-failed`。
   `--doc-parse auto|python|soffice` 可以强制某一路（A/B 对照用）。
   CI 的 runner 没有 LibreOffice，正是靠纯 Python 这条路，390 份 `.doc` 公告才不会白跑。
   对账脚本：`python pipeline/_explore/doc_parity.py`（以 soffice 产物为参照）——
   390 份里 383 份马名集合完全一致（98.2%），行数 25,570 vs 25,594（−0.09%）；
   剩下 7 份是澳/英的大场让赛，各少 1–6 行（部分合并单元格行没切出来），没有多出来的行。
3. **正文形态三种**：`.docx` 附件 / `.doc` 附件 / 内联 HTML 表格，约占 1:1:1。
   只抓 HTML 会把「最後宣佈」类误判成空数据。

## 限速（硬约束，写在 AGENTS.md 里）

| 目标 | 取值 | 说明 |
| --- | ---: | --- |
| HKJC 全域（`racingnews` / `res` / `corporate` / `racing`） | **2.0s/请求** | 快请求会 400，退避重试不等于可以提速 |
| netkeiba（`db` / `en` / `race`） | **5.0s/请求** | 无 robots 规则 ≠ 允许高频 |
| archive.org 提交（`GET /save/{url}`，匿名） | **10.0s/请求** | 实测可用、同步返回；单页 7–37s，均值 20s。串行，不并发 |
| archive.org 提交（SPN2 API，认证） | ≤6/min | 仅在匿名口径被收紧时启用 |
| archive.org 读取（CDX / 回放） | ≤24/min | 与提交分开计 |

跑 S0 全量 194 页按 2s/请求约 6.5 分钟，比原来的 3 分钟慢，但这是换稳定性的必要成本。

## S2b 存档口径（2026-11-24 实测，无需账号）

**核心：`GET https://web.archive.org/save/{url}` 匿名可用，302 同步返回快照。**

```bash
curl -s -o /dev/null -D - --max-time 90 "https://web.archive.org/save/$URL"
# → HTTP/1.1 302 FOUND
# → location: https://web.archive.org/web/20261124080624/https://racingnews.hkjc.com/...
```

取 `location` 里 14 位 `ts`，整条 `location` 就是 `snapshot_url`。**没有 job_id，不用轮询。**

实测能力边界（决定归档策略）：

| 对象 | 实测 |
| --- | --- |
| 内联表格型正文页 | ✅ 93KB，8 表 107 行，`馬名/騎師/練馬師` 齐全 |
| `.docx` 附件 | ✅ 23.5KB，`Content-Type` 正确，zip 可解 17 项，双语对照完整 |
| 重复提交 | 返回已有 `ts`，不重抓（幂等） |
| `POST /save`（JSON 接口） | ❌ 401，必须登录——所以走 GET，不走 API |

口径：

- 只提交公开、可访问的原站 URL；主机白名单与 S2 一致。
- **按形态决定归档对象**：内联表型只存 `article`；附件型存 `article` + `attachment`。
- 提交前先 `CDX` 探一次（`/cdx/search/cdx?url={prefix}*&output=json`），命中写
  `capture_method = cdx_existing`，不发请求。
- 串行 + 10s 间隔；`--max-time 90`。时间预算：全量约 1,430 次 ≈ 12 小时，**必须可断点续跑**。
- `snapshot_url` 统一存 `https://web.archive.org/web/{ts}/{url}`，前端只认这一列。
- 失败不阻塞 S3：`failed` / `pending` 留在表里，下轮重试，最多 3 次。
- **401 是整批停信号**，不是单条失败：说明匿名口径被收紧，切 `spn2_api`。

## 实测补充（2026-11-25 全量跑完时的偏差）

- **956 篇 ≠ 956 场**：同一赛事先发「宣佈」再发「最後宣佈」，按 `race_uid` 去重后 **657 篇公告**；
  被覆盖的旧公告进 `cache/docs/duplicates.csv`（不进 races，存档阶段仍可提交）。
- **一篇公告也不止一场**：「XX賽馬日」一份公告含 4–10 张表，是当天不同场次。口径是**一张表 = 一场**，
  展开后 **2,883 场 / 40,660 行**（正赛沿用公告 uid，副场用 `{prefix}-{year}-{mmdd}-{slug}`）。
  实测 183 篇 docx 里 890 张名单表，只有 48 篇是单场公告——只取一张表会丢 3/4 的数据。
- **磅重**：日本/香港 100–140；越洋转播的欧洲卡按当地磅制上限更高（实测德国 152、澳洲 145），
  体检按地区放宽（德/英/爱/法 168、澳/美 165）。小场次可能只有 4–5 匹，<8 只告警。
- **附件识别**：文件名会带撇号（`Prixdel'Arc...docx`），href 解析必须按定界符匹配，否则整条链接被截断。
- **内联表**：没有信息行时上下文是整页导航，不能当表头（会把墨爾本盃解成 1650 米）。
- 详见 `docs/IMPL.md` §16。

## 探索脚本

`_explore/` 下是立项期的验证脚本（按关键词搜、标题前缀统计等），只作参考，
不参与正式管线。`s1` 已替代其中的归类逻辑。
