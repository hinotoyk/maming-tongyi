# 马名通译 · 通用赛马中译档案

> 港译 / 民间通译 / 机器译名的对照与溯源，连接中·日·英·法文马名与赛事。

同一个名字，中文世界里可能有三种写法：香港赛马会公告里的**港译**、大陆媒体与社区里的**通译**、以及机器生成的**拟译**。它们散落在 Word 附件、日文数据库和各家报道里，搜不到、链不上、对不齐。

本站把这层关系结构化：**每一个中文名都能查到原名、出处、战绩，以及它和谁同场。**

---

## 这是什么

| | |
| --- | --- |
| **定位** | 中文语境下的赛马名称中枢 + 赛事档案 |
| **主键** | 中文名（港译为准，民间与机器译名分级补位） |
| **核心原则** | 名称是「带出处的声明」，不是字段——每条译名都能点开看「谁说的、哪一天说的」 |
| **当前阶段** | P3：站点已上线——9 个静态入口 + 运行期取分类 JSON（v4 产物），实体详情运行期渲染 |

## 数据从哪来

| 来源 | 内容 | 用途 |
| --- | --- | --- |
| 香港赛马会赛马新闻（公开） | 956 篇「宣佈出賽馬匹名單」及附件，展开为 2,883 场赛事、约 4.1 万条出赛记录 | 港译马名 / 骑师 / 练马师的中英对照，事实字段 |
| netkeiba（公开页面） | 赛事与马匹档案，`race_id` / `horse_id` | 日文原名、跨场关联、战绩 |
| 各国家/地区赛马机构 | 官方赛果 | P2 扩展（澳 / 英 / 法 / 美） |

**本站与上述机构无隶属关系，非官方站点。** 详细署名与免责见 [`NOTICE`](./NOTICE)。

## 目录结构

```
docs/            字段契约（SCHEMA.md，数据产物见 §4.2）、执行手册（IMPL.md）、方案与可行性
data-src/        人工核对过的种子数据（CSV）与样本附件
                 state/cursors.json = 已发布覆盖（由 s5_export 写，只增不减）；本机抓取进度在
                 cache/state/cursors.json（不入库）
data/            数据真源（入库）：分桶 JSONL，一行一实体
                 manifest.json / index/*.jsonl（列表索引）/ {horses,races,persons}/{p}.jsonl
pipeline/        Python 采集 / 解析 / 组装 / 拆分管线
db/              历史关系模型存档（schema.sql，v3；只用来查 cache/*.csv 列含义，不再建库）
public/data/     部署产物（构建产物，.gitignore）：由 s6c_split_public 从 data/ 拆出
                 manifest.json / index/（列表索引）/ {horses,races,persons}/（一实体一文件）
                 / search/all.json / edit/names.json
front/           前端源（Vite 根）：{horses,races,jockeys,trainers,horse,race,person,edit}/index.html
                 9 个入口页（列表 + 详情外壳），实体详情在浏览器里按 ?uid= 渲染
                 运行期数据层与各页渲染脚本在 front/scripts/、front/lib/、front/shared/
```

## 路由（静态 9 页）

| 路由 | 形态 |
| --- | --- |
| `/` `/horses/` `/races/` `/jockeys/` `/trainers/` `/edit/` | 静态入口，运行期 `fetch` 分类 JSON 后渲染列表 |
| `/horse/` `/race/` `/person/` | 详情外壳，按 `?uid=xx-…` 运行期取 `data/{horses,races,persons}/{p}/{uid}.json` |

**数据分两类**：`index/` 是列表索引（马匹按前缀分桶，赛事 / 人物各单文件，几万行也不过十几块）；
`{horses,races,persons}/` 是详情（一实体一文件，`p = uid[:2]`）。列表页只读索引，详情页只读对应那一个文件，
所以首屏不拉全量、点进任意实体也不需要再下载别的实体。

`npm run build`（Vite 多页）只产出这 9 个 HTML；`public/data/` 由 `publicDir` 整目录拷进 `dist/data/`。
页面外壳（导航 / 站名 / 页脚）不在每个 HTML 里，而是 `front/shell.html` + `front/vite.config.js` 的
`shellPlugin` 在构建期注入——改导航只改 `front/scripts/features.mjs` 一处。

## 本地开发

```bash
npm install
npm run dev      # dev server：http://localhost:5173/（只给改样式用，不占约定端口）
npm run build    # 产物在 dist/
python serve.py  # 预览：http://localhost:9094/maming-tongyi/（端口 = serve.config.json）
```

数据管线（Python 3.11+）：

```bash
pip install zhconv          # 简体派生（逐字繁转简，长度必须不变）

python pipeline/s0_enumerate_all.py    # 全量枚举文章标题 → cache/
python pipeline/s1_classify.py         # 按赛事地区归类 → data-src/hkjc_entries_index.csv

python pipeline/s2_fetch_docs.py       # 抓正文 + 附件 → cache/docs/{race_uid}/（断点续抓）
python pipeline/s2b_archive.py         # 提交 Internet Archive → cache/archive.csv
python pipeline/s3_parse.py            # docx/doc/内联表 → cache/races.csv + entries.csv
python pipeline/s4_names.py            # 名称 + JBIS 检索页 → cache/names.csv + aliases.csv
python pipeline/s4b_pedigree.py        # JBIS 血統页 + 基本情報页 → cache/pedigree.csv（10s/匹，断点续跑）
python pipeline/s5_export.py           # 组装真源 data/：分桶 JSONL（一行一实体）+ 索引 + 检索（与上一版取并集）
python pipeline/s6c_split_public.py    # 拆出部署产物 public/data/：一实体一文件（两道闸：断崖 + 覆盖）
python pipeline/check_data.py          # 数据体检，不通过 exit 1
npm run build                          # 站点：9 个入口页 + public/data/ 原样发布
```

**`data/` 是入库真源，`public/data/` 是构建产物（.gitignore）**：部署 / 预览前必须先跑
`s5_export.py` 再跑 `s6c_split_public.py`，缺一步 `npm run build` 会因找不到 `manifest.json` 直接失败。
每批抓完必须跑 `python pipeline/netguard.py report`，按报告的建议间隔开下一批。
`--help` 看单批参数（`--region` / `--from/--to` / `--limit` / `--only-failed`）。

## 部署

推 `main` 触发 GitHub Actions 构建并发布到 GitHub Pages。

> 项目页挂在子路径 `/maming-tongyi/` 下，`base` 的唯一出处是 `config/site.json`（`serve.py` 读同一份，
> 保证本地与线上一致）。站内链接：HTML 用 `{{BASE}}xxx`（构建期替换），TS 用 `import.meta.env.BASE_URL`，
> 不要写死 `/`。绑自定义域名后把 `base` 改成 `/` 并加 `public/CNAME`。

构建产物只有 9 个 HTML（`dist/*.html`），体量全部来自 `dist/data/`——它既是数据也是运行期资产，
`public/` 走 Vite 默认整目录拷贝。部署前用 `python serve.py` 自测（带 no-cache + CORS + 子路径映射，
前缀外路径直接 404，漏拼 BASE 会当场暴露）：
`/maming-tongyi/` 下 9 个入口全部 200、`/maming-tongyi/data/manifest.json` 可读，即说明数据层完好。

## 许可

- **代码**：MIT（见 [`LICENSE`](./LICENSE)）
- **派生数据**（名称对照、赛事档案）：CC BY-NC 4.0，可转载须署名，禁止商用
- **原始附件**：不随仓库分发，仅在站上以来源链接指向原站

## 不做什么

不做赔率、不做贴士、不做投注入口、不做赛果预测。本站是资料库，不是彩票资讯站。
