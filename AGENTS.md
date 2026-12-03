# AGENTS.md · 马名通译项目规则（AI 助手必读）

## 0. Git 协作（最高优先级）

- **commit**：仅在用户明确要求时执行；未要求不得自行 `git commit`。
- **push**：默认不执行 `git push`，推送由用户本人操作。**唯一例外：用户当场「特批 push」**——对话里明确说了「特批 push」/「特批推送」后，可 push 本次指定的提交；特批只对当次生效，不跨会话、不类推到后续提交，做完即回默认。
- **禁止**：`git reset --hard`、`push --force`、改写历史。
- `dist/`、`node_modules/`、`cache/`、`*.sqlite` 一律不入库。

## 1. 项目定位

- 站点：**马名通译 · 全球赛马中文名典**，中文赛马名称中枢 + 赛事档案。
- 当前阶段 **P0**：数据管线与语料结构化，站点只有壳。
- 字段契约（结构定稿）：`docs/SCHEMA.md`（v3）；**执行手册：`docs/IMPL.md`**——换会话开工先读它。
- 可行性依据：`docs/FEASIBILITY.md`。`docs/PLAN.md` 的页面规划（首页 / 赛果 / 生涯 / 译名对照 / 赛历 / 地区页）已于 2026-11-24 作废，只保留采写与可行性判断，不要按它建页面。

## 2. 数据红线（比代码规则更重要）

1. **只存事实字段**（马名 / 号码 / 排位 / 磅重 / 评分 / 年龄 / 性别 / 名次），**不转载**公告正文、赛事简评原文。
2. **名称必须带出处**：任何写入 `*_name` 的记录都要有 `source` 与 `decided_at`，没有出处的名字不入库。
3. **三级译名不得混级**：港译(L1) / 民间通译(L2) / 机器拟译(L3)，L3 永不覆盖 L1，且页面上必须显示「待确认」。
4. **原件不入库**：抓到的 `.docx`/`.doc`/HTML 落 `cache/`（gitignore），只入库派生的 JSON。
5. **限速**：所有 HKJC 域（`racingnews` / `res` / `corporate` / `racing`）**≥2s/请求**，netkeiba **≥5s/请求**；失败退避重试，不并发轰站。存档提交到 `archive.org` 另有一套限速，见第 7 条。
   - HKJC GraphQL（`info.cld.hkjc.com`，仅 POST）**≥3s/请求**、单次失败只重试 1 次；它是查询接口，节奏要求比静态页更严，单独一档写在 `netguard.POLICIES`。
6. **不做博彩向内容**：赔率、贴士、心水、预测、投注入口，一律不加。
7. **原件只存链接**：抓取原件仅作解析中间件，落 `cache/` 且可清理；对外引用一律指向 `web.archive.org` 回放地址，无存档则显式标注「原件未存档」。
   - 提交用 `GET https://web.archive.org/save/{url}`（**匿名可用，实测 302 同步返回**），间隔 **≥10s**、串行、`--max-time 90`；**不要**用 `POST /save`（401，需登录）。
   - 读取（CDX / 回放）≤24/min；提交前先 CDX 探测，命中不重提。
   - 401 = 整批停并切 SPN2 API（需 `IA_ACCESS_KEY` / `IA_SECRET_KEY`，走环境变量，不入库）；不得把 401/5xx 记成「未存档」。
8. **抓取范围全量、维护范围分级**：所有公告、所有地区一律抓取与解析，**禁止按地区跳过**；`region` 只决定队列顺序。译名维护当前只做日本籍马（`horse.curation = curated`），其他地区 `pending`，只保留公告港译与原文名，不生成 L2/L3、不进人工队列。详见 `docs/SCHEMA.md` §2.1。
9. **出网必须过闸门（风控红线）**：所有请求只能走 `pipeline/netguard.py` 的 `Guard.get()/download()/post()`，不许自己 `curl`/`urlopen`。间隔**只因风控信号上调**，永不低于第 5 条的下限；单线程；撞上风控 = 抬间隔 → 熔断停机 → 冷却后再跑，**不许换 IP/UA、不许绕验证码、不许做主动提速探测**。每批跑完必须 `python pipeline/netguard.py report`，按报告结论（零风控最小档 ×1.25）确定下一批间隔。详见 `docs/IMPL.md` §3。
   - `post()` 只给 GraphQL 用；`headers` 仅可传站点要求的同源标识（Origin/Referer），**UA 与转发类头一律禁止覆盖**（代码里会抛错）。
10. **人物归一必须分层**（`docs/SCHEMA.md` §2.1.1–2.1.2）：
    - **字符层**（撇号 `’`/`'`、全角空格、大小写）在 `common.fold_name()` 里全自动折叠，`slug` / 检索键都走它——只改字符，不改名字。
    - **实体层**（`A P O'Brien` = `Aidan O'Brien`）只允许发生在 `pipeline/s3b_identity.py`：分桶用「角色 + 港译」，判定用「拉丁姓氏 + 名字首字母」，判不了的一律进 `/edit/merge/` 复核页，**不许在别处写启发式合并**。
    - 人工结论只落 `data-src/entity-merges.json`（确认合并）与 `data-src/person-splits.json`（确认不合并），脚本只读不写；否决优先于任何自动规则。
    - 合并只改 uid：被并掉的写法必须作为 `name` 的非主名行保留（带出处、可检索），不许丢名；跨角色同人（既骑且练）不合并，两页互链。

## 3. 代码约定

- 站点：**Astro + Tailwind CSS v4**，静态输出。禁止引入运行时框架（React/Vue）做纯展示页。
- 样式走 Tailwind utility；站点色 token 在 `src/styles/global.css` 的 `@theme` 里定义，页面里不写死 hex。
- 站内链接一律 `import.meta.env.BASE_URL` 拼接，**禁止写死 `/`**（项目页部署在子路径下）。
- 本地预览端口固定 **9094**（`astro.config.mjs` 的 `server.port` / `preview.port` 为唯一出处）。端口是约定不是偏好：四兄弟站 yunji `9090` / kzn `9091` / jbis-sire-rank-history `9092` / racing-calendar `9093`，本站排在其后。端口被占用时**直接报错退出，不要自动顺延**（跨站引用会静默失配）；换端口只改该配置，并连带核对 README。
- 数据读取统一走 `src/lib/data.ts` 的封装，不在组件里裸 `fetch`。
- 管线：Python 3.11+，单文件单阶段（`s0_` `s1_` `s2_` …），阶段之间只通过文件/数据库传递，不 import 彼此的私有函数。
- 表结构唯一出处 = `db/schema.sql`；改表先改它，再用 `build_db.py` 重建，不手改 SQLite。

## 4. 工作流程

- 探索脚本与一次性验证放 `pipeline/_explore/`，验证通过再提炼进 `s*_` 阶段脚本。
- 改前端后必须 `npm run build` 并核对产物，不能只看 dev server。
- 数据变更后跑 `python pipeline/check_data.py`（P0 落地后补），断链、覆盖率骤降、字段整批为空都要报错。
- 新增约定写进本文件或 `docs/PLAN.md`，不要新起过程文档。

### 4.1 定时增量（与 §0 的关系）

- `.github/workflows/incremental.yml` 每天香港时间 02:00 跑 `python pipeline/daily.py`，
  手动补历史用 `workflow_dispatch`（`days` 填天数）。
- **两条管道各记游标**，在 `data-src/state/cursors.json`（入库，是进度的唯一真相）：
  `news`（新闻公告）与 `simulcast`（官方 CMS 越洋排位表）。一次前进一天，
  互不等待——CMS 赛前 3–5 天就发布、新闻赛前 1–2 天才发，串成一条只会互相拖慢。
- 游标只在**整条链路成功后**才前进；任一步失败就停在原地，下次重跑同一天。
- **新闻窗口只到「已结束的 UTC 日」**（`daily.py::finished_day()` = `today() - 1`）。
  GitHub 的 cron 实测会迟到 14–21 小时（2026-12-01 那次 08:16Z 才开跑），跑的时刻常在
  「当天」中途；若把窗口开到当天，当天剩下的公告就再没人抓，而游标照样前推——实测丢了
  6 篇。宁可晚一天，不可缺一天。追平后每轮仍**幂等重抓最近 `--recap` 天**（默认 2），
  兜住定时任务整轮没跑的空洞。
- 排位表内容未变的块**不重写 `captured_at`**（`simulcast.py::signature()`）：前瞻窗口内的
  场次以前每天重写一遍时间戳，产生「只有最后一列变化」的空提交，还连带触发一次全站重建。
- 什么都没发生时（游标不动、排位表无变化）工作流**不该有提交**：`cursors.json` 的
  `updated_at` 也只在游标真动过之后才前进。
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
