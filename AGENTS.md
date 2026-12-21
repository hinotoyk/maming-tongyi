# AGENTS.md · 马名通译项目规则（AI 助手必读）

## 0. Git 协作（最高优先级）

- **commit**：仅在用户明确要求时执行；未要求不得自行 `git commit`。
- **push**：默认不执行 `git push`，推送由用户本人操作。**唯一例外：用户当场「特批 push」**——对话里明确说了「特批 push」/「特批推送」后，可 push 本次指定的提交；特批只对当次生效，不跨会话、不类推到后续提交，做完即回默认。
- **禁止**：`git reset --hard`、`push --force`、改写历史。
- `dist/`、`node_modules/`、`cache/`、`*.sqlite` 一律不入库。

## 1. 项目定位

- 站点：**马名通译 · 通用赛马中译档案**，中文赛马名称中枢 + 赛事档案。
- 当前阶段 **P4**：站点已上线（9 个静态入口 + 运行期取 JSON，实体详情运行期渲染）；
  数据真源已从 SQLite 迁到分桶 JSONL（`data/`），部署产物由拆分器生成（见 §3）。
- 字段契约（结构定稿）：`docs/SCHEMA.md`（v3 结构；产物形态是 `names/v4`，见 §4.2）；**执行手册：`docs/IMPL.md`**——换会话开工先读它。
- 可行性依据：`docs/FEASIBILITY.md`。`docs/PLAN.md` 的页面规划（首页 / 赛果 / 生涯 / 译名对照 / 赛历 / 地区页）已于 2026-11-24 作废，只保留采写与可行性判断，不要按它建页面。

## 2. 数据红线（比代码规则更重要）

1. **只存事实字段**（马名 / 号码 / 排位 / 磅重 / 评分 / 年龄 / 性别 / 名次），**不转载**公告正文、赛事简评原文。
2. **名称必须带出处**：任何写入 `*_name` 的记录都要有 `source` 与 `decided_at`，没有出处的名字不入库。
3. **三级译名不得混级**：港译(L1) / 民间通译(L2) / 机器拟译(L3)，L3 永不覆盖 L1，且页面上必须显示「待确认」。
4. **原件不入库**：抓到的 `.docx`/`.doc`/HTML 落 `cache/`（gitignore），只入库派生的 JSON。
5. **限速**：所有 HKJC 域（`racingnews` / `res` / `corporate` / `racing`）**≥2s/请求**，netkeiba **≥5s/请求**；失败退避重试，不并发轰站。存档提交到 `archive.org` 另有一套限速，见第 7 条。
   - HKJC GraphQL（`info.cld.hkjc.com`，仅 POST）**≥3s/请求**、单次失败只重试 1 次；它是查询接口，节奏要求比静态页更严，单独一档写在 `netguard.POLICIES`。
6. **不做博彩向内容**：赔率、贴士、心水、预测、投注入口，一律不加。
7. **原件只存链接**：抓取原件仅作解析中间件，落 `cache/` 且可清理；对外引用**优先**指向 `web.archive.org` 回放地址，**没有快照就给原站直链并标注「未存档」**——出处必须可点，哪怕当年没赶上存档（2026-12 口径，站内仍不转载正文，只记事实字段）。
   - 提交用 `GET https://web.archive.org/save/{url}`（**匿名可用，实测 302 同步返回**），间隔 **≥10s**、串行、`--max-time 90`；**不要**用 `POST /save`（401，需登录）。
   - 读取（CDX / 回放）≤24/min；提交前先 CDX 探测，命中不重提。
   - 401 = 整批停并切 SPN2 API（需 `IA_ACCESS_KEY` / `IA_SECRET_KEY`，走环境变量，不入库）；不得把 401/5xx 记成「未存档」。
   - **存档只做「往后」，不追历史**（2026-12-11 定）：只有 `announce_date >= ARCHIVE_SINCE`（`s2b_archive.py` 顶部常量，现为 `2026-12-11`）的公告才提交 IA；历史目标（1,152 个）永久停提交，页面对这些名单行直挂官网原链并标「未存档」。理由：按 20/晚 要跑 58 个晚上，而老公告官网仍可访问、回放价值递减。已经存下的照旧保留（`a` 只增不减）。要重开历史补存档用 `--since all` 或 `--since 2026-10-01`。
   - **存档已在 `daily.py` 链路里**（`s2_fetch_docs` 之后、`s3_parse` 之前），每晚 `ARCHIVE_LIMIT`（默认 20）个目标；`exit=3` 只是「累计成功率未达 90%」的进度提示，不掐断数据管线。
   - **清原件必须先有存档**：`python pipeline/s2b_archive.py --prune-docs [--dry-run]`——文章 success、附件（docx/doc）也 success 才删 `cache/docs/{race_uid}/`，任一未存档就整条保留，不许出现「本地没了、网上也没有」。
8. **抓取范围全量、维护范围分级**：所有公告、所有地区一律抓取与解析，**禁止按地区跳过**；`region` 只决定队列顺序。译名维护当前只做日本籍马（`horse.curation = curated`），其他地区 `pending`，只保留公告港译与原文名，不生成 L2/L3、不进人工队列。详见 `docs/SCHEMA.md` §2.1。
9. **出网必须过闸门（风控红线）**：所有请求只能走 `pipeline/netguard.py` 的 `Guard.get()/download()/post()`，不许自己 `curl`/`urlopen`。间隔**只因风控信号上调**，永不低于第 5 条的下限；单线程；撞上风控 = 抬间隔 → 熔断停机 → 冷却后再跑，**不许换 IP/UA、不许绕验证码、不许做主动提速探测**。每批跑完必须 `python pipeline/netguard.py report`，按报告结论（零风控最小档 ×1.25）确定下一批间隔。详见 `docs/IMPL.md` §3。
   - `post()` 只给 GraphQL 用；`headers` 仅可传站点要求的同源标识（Origin/Referer），**UA 与转发类头一律禁止覆盖**（代码里会抛错）。
10. **人物归一必须分层**（`docs/SCHEMA.md` §2.1.1–2.1.2）：
    - **字符层**（撇号 `’`/`'`、全角空格、大小写）在 `common.fold_name()` 里全自动折叠，`slug` / 检索键都走它——只改字符，不改名字。
    - **实体层**（`A P O'Brien` = `Aidan O'Brien`）只允许发生在 `pipeline/s3b_identity.py`：分桶用「角色 + 港译」，判定用「拉丁姓氏 + 名字首字母」，判不了的一律进 `/edit/?tab=merge` 复核页（原 `/edit/merge/`，2026-12 并入编辑台 tab），**不许在别处写启发式合并**。
    - 人工结论只落 `data-src/entity-merges.json`（确认合并）与 `data-src/person-splits.json`（确认不合并），脚本只读不写；否决优先于任何自动规则。
    - 合并只改 uid：被并掉的写法必须作为 `name` 的非主名行保留（带出处、可检索），不许丢名；跨角色同人（既骑且练）不合并，两页互链。
11. **人物「其他写法」= `data-src/person-name-variants.csv`（2026-12-16）**：日文名（`ja`，如 `Ｃ．ルメール`、`川田将雅`）与英文异写（`en`，如 `Vincent Ho`）只在此人工种子文件维护，逐行带 `source_url` / `decided_at`；`s4_names.py` 只落非主名行（`is_primary=0`），进人物页 / 列表页「其他写法」与检索（`m` 位 `j`），不争主名、不进分级。`ja` 不占 `names` 顶层主名栏，只存在 `names.variants`；缺出处直接跳过并记 problem。禁止手改 `data/` 或 `cache/names.csv`。
12. **跨站译名字典 = `data/cross/person-names.json` + `data/cross/horse-names.json`**：均由 `pipeline/s5c_cross.py` 导出（人物取真源 `data/persons`、马匹取真源 `data/horses`；`aliases` 含全部写法，值取 `sc`），`s6c` 原样复制进 `public/data/cross/`；供 yunji / kzn（人物）与 deep-impact-global-stakes（马名）展示层 / 构建期按 `_meta.fold` 归一查询、未命中回退原文（**不改各站数据原值**）。马名字典额外带 `birth_year` / `jbis_id`，同名马（如 `Silver State`）必须复核后才可采用。`s5c` 在 `daily.py` 里排在 `s5_export` 之后、`s6c` 之前，只读真源，不写 `data/persons` / `data/horses`。改字段/归一规则必须同步消费站脚本与 `docs/SCHEMA.md` §4.2.1–4.2.2。

## 3. 代码约定

- 站点：**Vite 多页（MPA）+ Tailwind CSS v4 + TypeScript**，静态输出。禁止引入运行时框架（React/Vue）做纯展示页。
  （2026-12 从 Astro 迁到 Vite：Astro 的组件化在本站只用到 1 个 layout，`getStaticPaths` 早已禁用，
  迁走不损失能力；旧 `src/` 与 `astro.config.mjs` 已于 2026-12-15 删除，**代码一律写 `front/`**。）
- **目录约定**：`front/` 是前端根（`vite.config.js` 的 `root`），页面按 URL 形态放
  `front/{horses,races,jockeys,trainers,horse,race,person,edit}/index.html`，首页是 `front/index.html` ——
  **目录结构 = URL 结构**，产物天然是 `/horses/` 而不是 `/horses.html`。页面文件只写正文 + 一行
  `<!--mmt {"title":"…","nav":"…","cap":"…"}-->`，外壳（导航/站名/页脚）由 `front/shell.html` +
  `vite.config.js` 的 `shellPlugin` 注入，改导航只改一处。
- **外壳四件套（2026-12 改版）**：
  - 窄屏导航 = 抽屉（顶栏汉堡 → 遮罩 → 滑入，`front/scripts/shell.ts`），桌面侧栏常驻；
    不再用横向滚动条那套。
  - 站群导航 = 侧栏底部 `[data-sitelinks]` 挂载点，渲染 `front/shared/site-nav.ts`，
    注册表 `config/friend-links.json`（构建期内联；与本站 `site.id` 同名的条目自动跳过）。
    **只在本站加，别去改兄弟站的代码。** 字段与 yunji 的 `friend-links.json` 一致
    （`name` / `sub` / `desc` / `color`），站群之间可整段互搬。
  - 侧栏导航项左侧的 18px 图标列来自 `CAPS[id].icon`（`front/scripts/features.mjs`），
    由 `vite.config.js` 的 `shellPlugin` 拼进 `<a class="nitem">`；字体/字号/内距一律照
    yunji 的 nav-item（14px / py 9px / 圆角 8px / 选中 = accent 底 + 3px 竖条）。
  - 页脚含固定免责口径（仅供个人学习、研究 · 赛马应援 · 非商业用途 · 请以官方发布为准）
    与署名行，只在 `shell.html` 一处维护。
  - 页面自带主标题（首页 hero / 四个列表页首个 `.sec`）时，在 `<!--mmt …-->` 里写
    `"hideTitle":true`，外壳不再重复渲染 `.page-title`（否则「马匹」会上下出现两次）。
  - 页面级样式拆在 `front/styles/{list,detail,edit}.css`，由对应页面 `<link>` 引入；
    `global.css` 只放外壳与跨页组件（卡片/表格/KPI/站群/统计总览/动效）。
- **站点身份与能力**：站名 / 副标题 / 描述 / `base` / `repo` 的唯一出处 = `config/site.json`；
  页面能力开关 = `config/features.json`（只写要关的，缺字段 = 启用），能力表
  `front/scripts/features.mjs` 的 `CAPS` 是唯一出处，Vite 入口由目录派生（删页面不会让 build 报错）。
  页面里禁止写死站名与 `/` 前缀：站内链接用 `{{BASE}}xxx`（HTML）或 `import.meta.env.BASE_URL`（TS）。
- 样式走 Tailwind utility；站点色 token 在 `front/styles/global.css` 的 `@theme` 里定义，页面里不写死 hex。
- 站内链接一律 `import.meta.env.BASE_URL` 拼接，**禁止写死 `/`**（项目页部署在子路径下）。
- 本地预览端口固定 **9094**，**唯一出处 = `serve.config.json`**（`python serve.py`）。端口是约定不是偏好：
  四兄弟站 yunji `9090` / kzn `9091` / jbis-sire-rank-history `9092` / racing-calendar `9093`，本站排在其后。
  端口被占用时**直接报错退出，不要自动顺延**（跨站引用会静默失配）。
  **预览入口只有 `python serve.py`**：带 no-cache + CORS + 子路径映射（前缀外 404，漏拼 BASE 当场暴露）。
  `vite preview` 不带 no-cache —— build 完不重启就会吃到旧产物、新 JSON 404，
  这是 2026-12 连踩两次的坑，别再退回它们。
- 数据读取统一走 `front/shared/data-client.ts` 的封装，不在页面脚本里裸 `fetch`
  （列表读 `data/index/*`、详情读 `data/{horses,races,persons}/{p}/{uid}.json`、检索读 `data/search/all.json`）。
- **禁止再为单个实体生成静态页**：不许在构建期摊开实体（Astro 的 `getStaticPaths` 已禁用，Vite 版连这个概念都没有）。
  实体详情一律走 `/horse/?uid=`、`/race/?uid=`、`/person/?uid=` **运行期渲染**——实体数会继续涨，
  构建期摊页会让构建从秒级变成小时级（2026-12 已从 28,215 页收到 9 页）。
  静态入口只有 9 个：`/` `/horses/` `/races/` `/jockeys/` `/trainers/` `/horse/` `/race/` `/person/` `/edit/`。
- 管线：Python 3.11+，单文件单阶段（`s0_` `s1_` `s2_` …），阶段之间只通过文件/数据库传递，不 import 彼此的私有函数。
- 字段/实体契约唯一出处 = `docs/SCHEMA.md`；`db/schema.sql` 是 v3 关系模型的历史存档，
  只用来查「CSV 这一列是什么意思」，**不再建库**（`build_db.py` 与 `*.sqlite` 已删除）。
- **编辑台 = PAT 直写 + 前台门禁**（2026-12）：写回走 GitHub Contents API，只写 `data-src/` 下的人工图层
  （`name-overrides.json` / `entity-merges.json` / `person-splits.json`），**绝不写 `public/data` 或 `data/`**
  ——产物由管线重建，人工结论只落人工层（§2.10）。
  - 写回必须**合并**而非覆盖：页面只提交本次改动的 uid，远端同文件的其它条目要保留
    （`front/shared/edit-gate.ts` 的 `putMerged`：entries 按 uid 合并、pairs 去重并集，带 sha 乐观锁）。
  - 门禁（`front/shared/edit-gate.ts` 的 `gate()`）是**前台可见性**，不是安全边界：编辑页是公开静态文件，
    真正把守写权限的是 PAT 的 `contents:write`。`config/site.json` 的 `repo` 为空 = 编辑功能整体关闭（fail-closed）。
  - **入口是暗门（2026-12-12）**：侧栏「编辑台」菜单项默认不给看（`global.css` 里
    `.nitem[data-cap="editor"]` 是 `display:none`），唯一入口是 **1 秒内三击站名**（侧栏 `.brand` /
    窄屏 `.topbar-name`）→ PAT 弹窗 → 验过写 `localStorage` 并置 `html[data-pat="1"]` → 菜单项才出现。
    这个三击**不许加任何可见提示**（文案、图标、「点三下解锁」都不行）。运行期有钥匙 ≠ 构建期有页面：
    `config/features.json` 的 `editor` 管「这页在不在」，两者别混，关 features 会让整页构建不出来。
  - PAT 只存本机 `localStorage`（键带站点前缀 `mmt.pat`），不入库、不上传、不写日志。

## 4. 工作流程

- 探索脚本与一次性验证放 `pipeline/_explore/`，验证通过再提炼进 `s*_` 阶段脚本。
- **一次性/临时内容一律进 `tmp/`**（gitignore）：探针 HTML、调试截图、日志、实验用浏览器 profile、种子包副本。`cache/` 只放管线真正读写的中间件（`docs/` `pedigree/` `*.csv` `http/` `state/`），别把探路残留丢进去——2026-12-09 清出 300 MB 全是这类东西。
- 改前端后必须 `npm run build` 并核对产物，不能只看 dev server。
- 数据变更后跑 `python pipeline/check_data.py`（P0 落地后补），断链、覆盖率骤降、字段整批为空都要报错。
- 前端构建：`npm run build`（= `vite build --config front/vite.config.js`）；预览 `python serve.py`（9094）。
  **`CODEBUDDY_SAFE_DELETE_ENABLED=0` 只在这台机器上需要**（沙箱的 safe-delete shim 会把 162 MB 的 `dist`
  往回收站搬而超时）；CI 与其他机器不需要这个前缀。
- **数据真源 = `data/`（分桶 JSONL，入库）**。P4 已完成（2026-12-10），SQLite 已删除：
  - 链路：`cache/*.csv`（S3/S4 产物）→ **`s5_export.py` 组装** → **`data/`（真源，50 个文件 / 约 76 MB）**
    → **`s6c_split_public.py` 拆分** → `public/data/`（部署产物，逐实体一文件 28,195 个，gitignore）。
  - 读写 `data/` 只走两个模块，别自己 `open()`：
    - **`pipeline/store.py`**：唯一读写层（原子写 `tmp→replace`、内容没变的桶不重写、`iter_all`/`read_one`/`write_kind`/`write_index_rows`/`write_manifest`）。
    - **`pipeline/facts.py`**：唯一把 `cache/*.csv` 读成内存事实的地方（取代了原来的 `build_db.py` + sqlite；装载规则逐条照搬旧库，包括 `article_url → attach_url` 反查、JBIS 基本情報覆盖、`INSERT OR REPLACE` 的去重语义）。
  - 桶规则 = `uid[:2]` 小写、非 `[a-z0-9]` → `_`（人物 `j_`/`t_`）；桶内一行一实体、按 uid 升序；索引 `data/index/{kind}.jsonl` 一列式一行，表头记在 `data/manifest.json` 的 `index.*.cols`。
  - 硬约束：Cloudflare Workers 静态资产**免费 2 万文件 / 付费 10 万**、单文件 25 MiB。`public/data` 的 28,195 个文件卡在免费档外——真要上免费档，得让部署形态也读分桶（代价是详情页要取整桶）。
- 数据产物形态见 `docs/SCHEMA.md` §4.2（真源分桶 + 部署一实体一文件）；改产物要同步 `check_data.py` 的断言（真源：索引=实体、三方计数、桶序、E 去重/F 引用/G 冗余；产物：索引=详情、桶清单、dist 齐全）。
- 新增约定写进本文件或 `docs/PLAN.md`，不要新起过程文档。

### 4.1 定时增量（与 §0 的关系）

- `.github/workflows/incremental.yml` 每天香港时间 02:00 跑 `python pipeline/daily.py`，
  手动补历史用 `workflow_dispatch`（`days` 填天数）。
- **两条管道各记游标，但游标分两套**，混用一次就出过覆盖永久空洞的事故：
  - `cache/state/cursors.json`（**不入库**）= 「我这台机器抓到哪天」，由 `daily.py` 读写。
    它随 `actions/cache` 的 `cache/` 一起搬、一起丢，与 `cache/docs` 同生共死，
    所以永远不会出现「游标比手头的原件跑得远」。
  - `data-src/state/cursors.json`（**入库**）= 「仓库里的产物覆盖到哪天」，只由 `s5_export.py`
    写，`daily.py` 绝不写它。它有两个日期，别混：`news.last_date` = 已发布「处理到」哪天
    （取本机游标的高水位，冷启动沿用旧值），`news.data_through` = 产物里最近一条公告日
    （库内 `max(announce_date)`，仅供核对）。处理过的一天可能整天没有新赛事，所以前者会领先后者。
  `news`（新闻公告）与 `simulcast`（官方 CMS 越洋排位表）一次前进一天，互不等待——
  CMS 赛前 3–5 天就发布、新闻赛前 1–2 天才发，串成一条只会互相拖慢。
- **本地可以跑得比 CI 远，游标不再需要人工克制**：本机游标只描述本机，推不推它无关仓库；
  产物覆盖由导出的「覆盖不倒退闸」与并集导出兜住，谁跑得多都不会让已发布的日子消失。
- 游标只在**整条链路成功后**才前进；任一步失败就停在原地，下次重跑同一天。
- **新闻窗口只到「已结束的 UTC 日」**（`daily.py::finished_day()` = `today() - 1`）。
  GitHub 的 cron 实测会迟到 14–21 小时（2026-12-01 那次 08:16Z 才开跑），跑的时刻常在
  「当天」中途；若把窗口开到当天，当天剩下的公告就再没人抓，而游标照样前推——实测丢了
  6 篇。宁可晚一天，不可缺一天。追平后每轮仍**幂等重抓最近 `--recap` 天**（默认 2），
  兜住定时任务整轮没跑的空洞。
- 排位表内容未变的块**不重写 `captured_at`**（`simulcast.py::signature()`）：前瞻窗口内的
  场次以前每天重写一遍时间戳，产生「只有最后一列变化」的空提交，还连带触发一次全站重建。
- 什么都没发生时（游标不动、排位表无变化）工作流**不该有提交**：`cache/state/cursors.json` 的
  `updated_at` 只在游标真动过之后才前进；`data-src/state/cursors.json` 除
  `published_at`/`updated_at` 外内容没变就整份不重写。
- 已发布覆盖只增不减：`s5_export.py` 的覆盖闸在**动 data/ 之前**拦下「本次 CSV 的
  `max(announce_date)` < 已发布的 `news.data_through`」的组装（exit 1，并列出缺哪几天）。
  比的是 `data_through` 而不是 `last_date`——后者是处理进度，处理过却无新公告的日子本来就领先。
  真要主动删数据才加 `--allow-regress`。
- **组装是并集，不是全量重建（只增不删）**：`s5_export.py` 落盘前先用 `store.iter_all()` 读上一版
  **`data/`**，与本次 CSV 结果按 uid 取并集——标量字段取本次的、`entries` 按业务键（horse: `race_uid` /
  race: `horse_uid`）取并集、`person.horses` 取并集，被 `data-src/entity-merges.json` 并掉的
  uid 不参与。并集后**重算全部派生字段**（`a/rn/ad`、`hn/jn/tn`、`horse_names`、`counterpart`、
  horse 首场字段）。补录量写进 `manifest.carry`。
  理由：输出取决于每台机器各自的 `cache/docs`，全量重建会让「旧缓存覆盖新数据」静默发生
  （`shrink_guard` 阈值 −20%，单日增量 0.04%，永远不触发）。
  **要给真源做减法只有 `--no-carry`**（会真的删掉旧真源里多出来的实体），别用「删 data/ 重导」绕过。
- **断崖闸（`shrink_guard`，−20%）在 `s6c_split_public.py`**，判的是「真源 vs 现有部署产物」，
  跑在 `rmtree public/data` 之前、且**不判 CSV 计数**（真源是累积的，CSV 只反映本机缓存完整度）。
  拒绝文案会带 `并集补录` 计数：补录为 0 才是「真删」。`--allow-shrink` 只对产物生效。
- **`public/data` 是构建产物**（gitignore）：`.github` 与本地都靠 `s6c` 生成，部署前必须先跑
  `s5_export.py` + `s6c_split_public.py`（`daily.py` 里已经是这个顺序）。
  但 **`deploy.yml` 只能跑 `s6c`，不能跑 `s5`**：s5 的输入是 `cache/*.csv`，而 `cache/` 不在
  部署机的 checkout 里。deploy 拿的是仓库里的 `data/`（真源），职责只有「拆成产物再 build」。
  若哪天把 s5 塞进 deploy，会当场找不到 CSV 而失败。
- **赛事名两个函数分工不同，别混着改**：`common.race_title_zh()` 是 **uid 派生专用（冻结）**，
  改它会让 `race_uid_of` 的 slug 整体漂移（目录名、站点 URL、索引去重口径全变）；
  要改善显示名改 `common.display_title_zh()`，它多剥两层噪声——「暫定宣佈出賽馬匹名單 歌劇錦標」
  里的真名在套话**后面**，整段截断会把歌劇錦標切成「暫定」；「羅斯齊爾德大賽日-暫定」的
  修饰词在**末尾**，也要单独剥。`s3` 用前者派生 uid、后者写 `race.title`，`s4`/`s3b` 只用后者。
- 工作流里的提交由 `github-actions[bot]` 完成，**不属于 §0 的人工 commit 约束**；
  agent 自己仍然不得擅自 `git commit` / `git push`（用户明确要求时除外）。
- `GITHUB_TOKEN` 推的提交不触发其他 workflow（GitHub 防递归），所以工作流末尾显式
  `gh workflow run deploy.yml` 叫起站点构建；改这段时别把这行优化掉。

## 5. 命名规范

- 仓库名：`maming-tongyi`（ASCII、连字符断词）。
- 站名固定写法：**马名通译**（繁体场景写「馬名通譯」）。
- 页面 `<title>` 模板：`{中文名}（{原名}）· 马名通译`。
