# 兄弟站点群 · 技术方案 v2

> 适用范围：maming-tongyi / yunji-web / kzn-web / jbis-sire-rank-history / racing-calendar
> 修订：v1（2026-12-03）三层模型 + 共享包 → **v2 推翻共享包，改为 kit 分发**
> 状态：待评审

---

## 0. v1 错在哪

用户指出三点，都成立：

| v1 的错误 | 为什么错 | v2 的修正 |
| --- | --- | --- |
| `packages/*` 被站点 `import` | 共享包一旦被依赖，它就是「总部」——改它影响所有人，站点失去自主权。这是父子关系换了个地方 | **不做共享包**。所有代码以副本形式进入站点，站点持有源码 |
| 把 maming 当「底座」 | 等于让一个站当样板，其余站向它看齐。样板站会被迫承担「总样式」职责 | **kit 是独立实体**，不属于任何站，也不是从某个站「升级」来的 |
| 把站点当成不可分的整体 | 没有页面与数据的边界：改样式要碰数据脚本，换数据源要碰模板 | **页面模板与数据加载彻底分离**，模板只吃 props，加载只属于站 |

一句话总结 v1 的病根：**它解决了「同步」，但没解决「所有权」。**

---

## 1. 需求还原

| 你的原话 | 架构含义 | 反例（v1 犯的） |
| --- | --- | --- |
| 每个站点独立 | 站点构建时不需要任何其他站或中心包存在 | `import '@horse/theme'` |
| 相同的东西也应该是站点自己维护 | 同一份 token / 同一份 cache 代码，每站有一份**自己的副本** | 一份包被五站引用 |
| 我作为开发者只要面对一套的内容 | 只有 `kit/` 需要维护，站点是**产物**，不是维护对象 | 每次改样式要改五个站 |
| 不应该有某个站点负责总的样式、数据 | kit 不属于任何站；数据只属于站 | maming 当底座 |
| 把页面和数据分开 | 页面只经 `data-client` 读数据；数据加载在站点层 | `front/pages/horse.ts` 里直接 `import { horses }` |
| 能复制、能拓展 | 复制是分发方式；拓展是站点的权利，不需要审批 | 加页面要提 PR 到 packages |

**验收这句话**：删掉 `sites/` 以外的一切，任意一个站仍能 `pnpm build` 成功。做不到，就是还有中心依赖。

---

## 2. 四条原则

**原则一：零中心依赖**

构建期与运行期都不存在「共享包」。站点里出现的每一行代码，都是它自己的文件。
共享只发生在两个时刻：**生成时**（从 kit 复制）与**同步时**（三方合并）。构建时不发生。

**原则二：一套金标准**

`kit/` 是唯一需要你维护的东西。它不是包，不是仓库，只是一个**源目录 + 一本清单**。
改 kit → 分发 → 各站获得副本。你永远不需要同时打开五个站改同一处。

**原则三：复制即拥有**

副本进站之后就是站点的财产。站点可以改任何一行、删任何文件、拒绝任何一次同步。
「独立」不是靠规范约束，是靠**没有指针指回去**。

**原则四：契约硬，实现软**

字段名、配置格式、路由约定必须一致（否则无法跨站引用、无法共用工具）；
而构建器（Vite MPA / 任意静态生成器 / 手写 HTML）、页面结构、组件长相，站点自己定。
硬的只有三条契约：路由 / 数据 / 能力（§4.6）。**archetype 不绑定任何构建器**。

---

## 3. 架构

### 3.1 实体关系

```
                    kit/                        ← 金标准，唯一维护面
              ┌──────┴──────┐
         stack/           archetypes/
      技术栈基线        页面骨架（按型）
              └──────┬──────┘
                     │ 复制 + 清单记录
        ┌────────────┼────────────┐
        ▼            ▼            ▼
   sites/maming  sites/yunji  sites/kzn     ← 各自自包含，互不引用
        │            │            │
      data/        data/        data/        ← 数据只属于站
```

**没有箭头从站点指回 kit。** 站点里的 `.kit-manifest.json` 只是一本账，不是依赖。

### 3.2 目录树

```
site-group/
├── pnpm-workspace.yaml          # catalog：统一依赖版本（不是统一依赖）
├── package.json                 # 根脚本编排
├── kit/
│   ├── VERSION                  # 1.0.0
│   ├── stack/                   # 技术栈基线（每个新站都从这里生成）
│   │   ├── package.json.tpl
│   │   ├── vite.config.tpl.js   # 参考实现：扫 front/*/index.html 生成多页 input
│   │   ├── shell.tpl.html       # 唯一的「布局」：{{SITE_NAME}}/{{NAV}}/{{BASE}}/<!--CONTENT-->
│   │   ├── serve.config.tpl.json # 本地预览（端口 / root / base）
│   │   ├── tsconfig.json
│   │   ├── gitignore.tpl
│   │   └── workflows/deploy.tpl.yml
│   ├── shared/                  # 跨型共用，准入规则见 §3.3
│   │   ├── styles/tokens.css    # @theme，24 个 token
│   │   ├── styles/base.css      # reset / 滚动条 / 动效时长
│   │   ├── lib/util.ts          # esc / storeKey / fmt
│   │   ├── lib/cache.ts         # Cache API + TTL + SWR
│   │   ├── lib/version.ts       # 版本指纹
│   │   ├── lib/site-config.ts   # zod SiteConfig（读 config/site.json）
│   │   ├── lib/features.ts      # 读 config/features.json，CAPS 表 + enabled()
│   │   ├── lib/data-client.ts   # 唯一的数据访问入口（§4.6 数据契约）
│   │   └── types/entities.ts    # Horse / Race / Person / Name 契约
│   └── archetypes/
│       ├── archive/             # 档案型：海量实体，一实体一 URL（每实体都是 SSG 产物）
│       │   ├── ROUTES.md        # 路由清单：/<route>/ ↔ front/<route>/index.html
│       │   ├── routes/list/index.html.tpl
│       │   ├── routes/entity/index.html.tpl
│       │   ├── routes/search/index.html.tpl
│       │   ├── entry/{list,entity,search}.ts.tpl   # 每路由的入口脚本骨架
│       │   ├── render/{names,info,table,pager}.ts.tpl
│       │   └── DATA.md          # 读哪些数据文件，字段怎么用
│       ├── catalog/             # 名录型：少量入口 + 运行期取数，?uid= 渲染详情
│       │   ├── ROUTES.md
│       │   ├── routes/{list,detail}/index.html.tpl
│       │   ├── entry/{list,detail}.ts.tpl
│       │   └── DATA.md
│       └── app/                 # 应用型：少量功能页，运行时数据
│           ├── ROUTES.md
│           ├── routes/{home,frame}/index.html.tpl
│           ├── entry/{shell,nav,card,table}.ts.tpl
│           └── DATA.md
├── tooling/
│   ├── new-site.mjs             # 从 stack + 型 生成新站
│   ├── sync.mjs                 # kit → sites 分发与三方合并
│   ├── doctor.mjs               # 体检：清单一致性、跨站引用、契约偏离
│   └── merge3.mjs               # 三方合并的薄封装
└── sites/
    ├── maming/                  # 自包含；内部布局是该站自己的事（下例 = 当前参考实现）
    │   ├── .kit-manifest.json
    │   ├── config/{site,features}.json
    │   ├── front/               # Vite root = 路由根：front/<route>/index.html
    │   │   ├── shell.html       # 唯一布局，构建期注入 body
    │   │   ├── vite.config.js
    │   │   ├── {,horses,races,jockeys,trainers,horse,race,person,edit}/index.html
    │   │   ├── pages/*.ts       # 每路由一个 entry 脚本
    │   │   ├── shared/          # data-client / edit-gate / 渲染件
    │   │   ├── styles/
    │   │   └── scripts/features.mjs
    │   ├── serve.py + serve.config.json  # 本地预览（唯一的 preview 入口）
    │   ├── pipeline/            # 私有，kit 不碰
    │   └── data/                # 私有（data/index, data/{horses,races,persons}, data/search）
    ├── yunji/
    └── kzn/
```

### 3.3 什么进 kit，什么不进

**准入规则（硬性）：一个文件进 `kit/`，必须至少有两个站在用。**

只有一个站在用的东西，留在该站。这条规则防止 kit 变成杂物间，也回答了「为什么某些东西明明很好却不共享」。

| 内容 | 归属 | 依据 |
| --- | --- | --- |
| 设计 token（24 个） | kit/shared | 两站共用且值 100% 一致（实测） |
| base 样式（reset/滚动条/动效时长） | kit/shared | 两站共用 |
| util / cache / version | kit/shared | 两站共用，纯函数 |
| SiteConfig 格式（`config/site.json`） | kit/shared | 部署、统计、编辑台都读它 |
| 能力开关格式（`config/features.json` + `CAPS` 表） | kit/shared | 外壳、导航、门禁都读它 |
| `data-client`（数据访问唯一入口） | kit/shared | 三条契约里的数据契约靠它落地 |
| 实体类型契约 | kit/shared | 字段漂移是最贵的 bug |
| 页面骨架（路由 + entry 脚本 + DATA 说明） | kit/archetypes | 同型的站共用 |
| 名称四格 / 名称分级徽章 / 血统格 | **站点** | 只有档案型有这个业务语义 |
| 编辑台 editor.js（4,894 行） | **站点** | 只有应用型有，且改法各站不同 |
| `front/shell.html` 的站名/导航文案 | **站点** | 骨架给结构，文案属于站 |
| pipeline s0–s5 | **站点** | 每站数据源完全不同 |
| 数据 | **站点** | 天然私有 |

---

## 4. 六个关键机制

### 4.1 版本统一靠 catalog，不靠包

「技术栈一致」如果靠共享包实现，就必然产生中心。正确做法是用 **pnpm catalog**：版本在根定义，依赖仍是各站自己的。

```yaml
# pnpm-workspace.yaml
packages:
  - 'sites/*'

catalog:
  vite: ^8.0.0                 # 当前参考实现（Vite MPA）；换构建器只改这一行
  tailwindcss: ^4.1.0
  '@tailwindcss/vite': ^4.1.0
  zod: ^3.24.0
  typescript: ^5.7.0
```

站点 `package.json`：

```json
{
  "dependencies": {
    "vite": "catalog:",
    "tailwindcss": "catalog:",
    "zod": "catalog:"
  }
}
```

> catalog 只管「同一种构建器版本别打架」。它不规定必须用哪个构建器——站点可以从 catalog 里删掉 `vite`
> 换自己的，只是届时多页入口和 shell 注入要自己实现（契约不变，§4.6）。

效果：

- 改 `catalog` 一行 → 所有站下次 `pnpm i` 一起升级（**技术栈一致**）；
- 每个站的 `package.json` 仍完整存在，可以单独 `pnpm i`、单独锁某个版本（**站点自主**）；
- 没有任何「共享包」被 `import`，不存在中心。

> 前置：pnpm ≥ 9.5。本机 8.6.12，需在根 `package.json` 加 `"packageManager": "pnpm@9.15.0"` 由 corepack 接管。

### 4.2 分发靠复制 + 清单

站点根放 `.kit-manifest.json`，记录每个来自 kit 的文件：

```json
{
  "kit": "1.0.0",
  "follow": true,
  "files": {
    "front/styles/tokens.css": { "kit": "1.0.0", "hash": "a1b2c3", "modified": false },
    "front/shared/data-client.ts": { "kit": "1.0.0", "hash": "d4e5f6", "modified": true }
  }
}
```

键是**站点内路径**，不是 kit 内路径——同一份 kit 文件在不同站可以落在不同位置（站点布局自定）。

`hash` 是**上次同步时写下的本地文件指纹**。判定逻辑：

| 情况 | 条件 | 动作 |
| --- | --- | --- |
| 未改 | 当前文件 hash == manifest.hash | 直接用新版覆盖 |
| 改过 | 当前文件 hash != manifest.hash | 三方合并：base=kit 旧版，ours=站点当前，theirs=kit 新版 |
| 冲突 | 合并失败 | 写 `.rej`，站点保留旧版继续可构建，doctor 报「待人工」 |
| 删除 | 站点主动删了 | 尊重删除，manifest 标记 `removed`，以后不再分发 |

命令：

```bash
pnpm kit:status                # 各站落后多少、哪些文件改过
pnpm kit:sync                  # 分发到所有 follow=true 的站
pnpm kit:sync --site=maming    # 只同步一个站
pnpm kit:sync --dry            # 只报告不写
```

**为什么这个机制能同时满足「统一」和「独立」**：

- 没改过的文件 → 全自动跟进，等于「统一」；
- 改过的文件 → 三方合并，站点修改被保留，等于「独立」；
- 合并失败 → 站点保持可用，不阻塞，等于「不被绑架」。

### 4.3 页面与数据分离

这是你特别要求的一条，v1 没做。

（历史写法，已弃用）Astro 期 maming 在 `pages/horse/[uid].astro` 的 frontmatter 里 `import` 数据模块、
用 `getStaticPaths` 生成实体页——读数据的实现被焊死在模板链里。后果是：换数据源要改页面，
改页面要理解数据加载，加一个站要重写两遍。

分离后，一个路由拆成**三件互不越界的东西**：

| 层 | 落在哪 | 只负责 | 禁止 |
| --- | --- | --- | --- |
| 页面骨架 | `front/<route>/index.html` | 静态结构 + 空容器 + `<!--mmt {...}-->` 元信息 + `<script type="module" src="/pages/<route>.ts">` | 不写数据、不写路径前缀 |
| 入口脚本 | `front/pages/<route>.ts` | 调 `data-client` 取数、渲染容器、绑事件 | 不裸 `fetch`、不拼字符串 URL、不 import 数据产物 |
| 数据层 | `front/shared/data-client.ts` | 缓存 / 分片解析 / base 拼接 / 版本失效 | 不懂 DOM、不懂页面语义 |

示例（`catalog` 型详情外壳）：

```html
<!-- front/horse/index.html —— 只做骨架，可复制可覆盖 -->
<!--mmt {"title":"马匹详情","cap":"horse","narrow":true}-->
<div id="horse-root" class="entity"></div>
<script type="module" src="/pages/horse.ts"></script>
```

```ts
// front/pages/horse.ts —— 站点私有，决定「怎么拿到数据」，但不决定 URL
import { getEntity, baseUrl } from '../shared/data-client';
import { renderNames, renderInfo } from '../shared/render';

const uid = new URLSearchParams(location.search).get('uid') ?? '';
const entity = await getEntity('horse', uid);   // 路径与缓存全在 data-client 内
document.getElementById('horse-root')!.innerHTML = renderNames(entity.names) + renderInfo(entity);
void baseUrl;                                   // 需要站内链接时用它，不写 '/' 前缀
```

```md
<!-- kit/archetypes/catalog/DATA.md —— 骨架对数据的**要求**，实现由站填 -->
读 data/index/horses/*.json 建列表；读 data/horses/{p}/{uid}.json 取单条；p = uid[:2]
```

三条收益，都可验证：

| 需求 | 分离前 | 分离后 |
| --- | --- | --- |
| 换数据源（JSON → SQLite / API） | 改页面 + 改加载脚本 | 只改 `data-client.ts` |
| 改页面视觉 | 要在数据模块和模板之间来回看 | 只改 HTML 骨架 + render 件 |
| 加一个同型新站 | 重写页面 + 数据层 | 复制骨架 + 写自己 40 行 entry 脚本 |

数据契约（`types/entities.ts`）在 kit 里，是**类型**不是**数据**。数据文件永远只在站点内。

### 4.4 型（archetype）决定页面骨架

**archetype = 一组路由 + 每路由的 entry 脚本 + 数据契约 + 能力开关。** 就这四样，没有第五样。

它不是「某个框架的模板包」，也不是「组件集合」：任何满足「目录即路由」的静态构建都能承载它
（`front/<route>/index.html` → `/<route>/`）。当前参考实现是 **Vite 8 MPA + Tailwind v4 + 原生 TS**，
换构建器时这四样照抄，只是 entry 的写法跟着变。

不是所有站都能共用同一套页面。判据必须客观：

| 型 | 判据 | 页面形态 | 数据时机 | 现成员 |
| --- | --- | --- | --- | --- |
| `archive` | 实体数 ≥ 1000，**且每个实体都需要被搜索引擎收录**，一实体一 URL | 列表 + 详情 + 检索，SSG 海量页 | 构建期 | —（原 maming，2026-12 改归 `catalog`） |
| `catalog` | 实体数 ≥ 1000，但**不需要每个实体被搜索引擎收录** | 少量入口（列表 / 详情外壳）+ 运行期取数，实体详情按 `?uid=` 渲染 | 运行期 fetch | maming（2026-12 起） |
| `app` | 功能页 ≤ 20，交互为主 | 外壳 + 若干功能页，客户端渲染 | 运行时 fetch | yunji / kzn |

判据是**数量级 + 收录需求**，不是主观感觉：1000 条以下做 archive 不划算（SSG 优势体现不出来），
20 页以上做 app 会变成手写灾难。**实体的 SEO 收录需求只由站点所有者能否受益决定**——
用不上收录的站按 archive 摊页，就是把构建时间换了没有回报的 HTML。

> **型别变更记录**
> - 2026-12：maming 由 `archive` 改归 `catalog`。原因：**用户明确表示不 care SEO**，不必让 2.8 万个实体页
>   被搜索引擎逐个收录；而 `archive` 的判据（一实体一 URL、SSG 海量页）正是为收录服务的。
>   迁到 `catalog` 后构建产出从 28,215 页降到 9 页（实测），新增数据不再触发整站重建。
>   `archive` 型本身保留——真需要逐页收录的站仍按它建。

型只决定「页面骨架与路由形态」，**不决定技术栈**。同一个型，用 Vite MPA、用别的静态生成器、或手写 HTML 都成立。

#### `archive` 型

| 项 | 内容 |
| --- | --- |
| 需要的路由 | `/`（名录入口）、`/<entity>/?uid=`（详情）、`/search/`（检索）；每个实体另生成一页（构建产物里一实体一 URL） |
| entry 脚本职责 | 名录页：按桶翻页 + 装配筛选；详情页：从 `?uid=` 或注入的实体数据渲染；检索页：读全量索引在内存里过滤。三页都不拼 URL |
| 依赖数据文件 | `data/index/<kind>/*.json`（列表）、`data/{horses,races,persons}/{p}/{uid}.json`（单条）、`data/search/all.json`（检索）、`data/manifest.json`（版本失效） |
| 依赖 cap | `<kind>` 列表页各一格（如 `horses` / `races` / `jockeys` / `trainers`）；详情页一格（`horse` / `race` / `person`）；检索页可并入 `home` |

> 实体页的路径展开（把索引逐个展开成 `/<entity>/<uid>/`）属于**该型自己的构建步骤**，
> 不是构建器的特权：Vite 版在 `vite.config.js` 的 `rollupOptions.input` 里生成，别的构建器在它自己的入口表里生成。

#### `catalog` 型

| 项 | 内容 |
| --- | --- |
| 需要的路由 | `/`（首页，常兼「多入口 / 最近更新」）、`/<kind>/`（名录，4 个 kind 各自一页）、`/<kind>/?uid=`（详情外壳，1 个 kind 一页）、`/edit/`（编辑台，可选） |
| entry 脚本职责 | 名录页：拉索引桶 → 内存分页/筛选 → 渲染行；详情页：解析 `?uid=` → `getEntity(kind, uid)` → 渲染；编辑台：门禁 + `putMerged()` 写回。没有任何脚本 import 数据产物 |
| 依赖数据文件 | `data/index/<kind>/*.json`、`data/{horses,races,persons}/{p}/{uid}.json`、`data/search/all.json`；编辑台另读 `data/edit/*` + `config/{site,features}.json` |
| 依赖 cap | `home` / `horses` / `races` / `jockeys` / `trainers` / `horse` / `race` / `person` / `editor`——**九个路由九格，一格不省** |

#### `app` 型

| 项 | 内容 |
| --- | --- |
| 需要的路由 | `/`（外壳）+ 若干功能页（≤ 20），页数由业务定；可选 `/edit/` |
| entry 脚本职责 | 外壳：导航 / 主题 / 版本指纹；功能页：一次取数、局部重渲染。长驻状态放站点自己的 store，不塞进 data-client |
| 依赖数据文件 | 站点自定义的少量 JSON（`data/*.json`）；**不要求** `data/index` / 分片目录，按站的数据量定 |
| 依赖 cap | 每个功能页一格；首页恒为 `home` |

> 新增页面 = 在 `CAPS` 登记 + 导航项加 `data-cap` + 页面连 `data-cap` 与能力脚本，三步缺一不可（§4.6 能力契约）。


### 4.5 站点脱队

`manifest.follow = false` → `kit:sync` 跳过该站，doctor 只做健康检查。

脱队后站点仍能构建、仍能部署、仍在仓库里（也可整体拷出成为独立仓库）。
这是「自由拓展」的兜底：任何站都有权承诺不再跟随 kit。

### 4.6 三条硬边界：路由 / 数据 / 能力

「框架无关」不等于「随你怎么写」。它只承诺**这三条之外**都归站点自定；这三条之内，换任何构建器都不许动。
别的站接 kit 时，唯一需要核对的就是这三条——它不需要知道你用 Vite、用别的生成器，还是手写 HTML。

#### ① 路由契约：URL → 目录

`/<route>/` 恒等于 `front/<route>/index.html`。目录名就是 URL 段，`index.html` 就是该路由的唯一入口；
不允许 `/horses` 与 `/horses/` 两种写法，不允许 `/horses.html`，不允许把多个 URL 藏在同一个文件里用 query 冒充路由
（详情页的 `?uid=` 是**同一路由内的取数参数**，不是新路由）。

| 路由 | 入口文件 | cap | 型 |
| --- | --- | --- | --- |
| `/` | `front/index.html` | `home` | catalog / app |
| `/horses/` `/races/` `/jockeys/` `/trainers/` | `front/<route>/index.html` | 同名 | catalog |
| `/horse/` `/race/` `/person/` | `front/<route>/index.html` | 同名 | catalog |
| `/edit/` | `front/edit/index.html` | `editor` | catalog / app |
| `/search/` | `front/search/index.html` | 并入 `home` | archive |

页面级常量写在 HTML 顶部一行注释指令里，构建期由外壳读走：
`<!--mmt {"title":"首页","nav":"home","cap":"home"}-->`。**除这一行，页面里不出现站点身份**——
站名、副标题、描述、语言、theme-color 全部来自 `config/site.json`，由 `shell.html` 的 `{{SITE_NAME}}` 等占位符注入。

> 验证：`ls front/*/index.html` 的每一项都是一个可独立访问的 URL；删掉任一目录，构建不报错（只是少一页）。

#### ② 数据契约：只经 `data-client` 读产物

页面与 entry 脚本**只**通过 `data-client` 读三处：

- `data/index/<kind>/*.json` —— 列表桶（分页单位）
- `data/{horses,races,persons}/{p}/{uid}.json` —— 单条实体，`p = uid[:2]` 小写、非 `[a-z0-9]` 换 `_`
- `data/search/all.json` —— 检索索引

不许裸 `fetch('data/...')`，不许在代码里写死 `/maming-tongyi/` 这类前缀。站内路径一律用 `{{BASE}}`（HTML 内）
或 `import.meta.env.BASE_URL`（脚本内）拼接，且**必须是绝对 base**：详情页 URL 形如 `/horse/?uid=x`
（末尾不是目录），相对 base 会把 `./data` 解析成 `/horse/data`。

> 唯一的例外是入口脚本的 `<script type="module" src="/pages/x.ts">`：那是**构建期**由构建器解析的模块引用，
> 不是运行期链接；它不进 `{{BASE}}`，也不该出现在 `fetch` 里。

> 验证：`grep -rn "fetch('data\|fetch(\"/data" front/` 应为空；把 `site.json` 的 `base` 改成别的前缀，页面仍能取到数据。

#### ③ 能力契约：关掉能力是空态，不是 404

每个页面 `<body>` 带 `data-cap="<id>"`；`config/features.json` 只写**要关的** cap（缺文件 / 缺字段 = 全开），
`CAPS` 表把 cap 对到页面文件（§3.2 `front/scripts/features.mjs`）。cap 关掉后：

- 导航入口不渲染（`data-cap` 项被外壳过滤）；
- 直连该 URL 时渲染「本站未启用」空态，**不是 404，也不是白页**。

> 验证：把任一 cap 置 `false` → 重建 → 导航少一项，直连该 URL 出现空态文案。

三条之外的实现细节（组件怎么拆、CSS 怎么写、要不要客户端脚本）全归站点；这就是 §2 原则四「契约硬，实现软」的落地。

---

## 5. 开发者的日常：只面对一套

```
① 改 kit/                    ← 唯一需要维护的地方
② pnpm kit:bump minor        ← 改 kit/VERSION
③ pnpm kit:sync              ← 自动分发（未改的覆盖，改过的合并）
④ pnpm -r build              ← 验证
⑤ git commit -m "kit: xxxx"  ← 一个 commit 说完所有站
```

改一次 token、修一个 cache bug、加一个组件，都走这五步。永远不需要「打开五个站分别改」。

而站点的日常开发只碰 `sites/x/`：加页面、改布局、接数据源。此时 kit 完全不出现在视野里。

---

## 6. 改前 vs 改后

| 维度 | 改前 | 改后 |
| --- | --- | --- |
| 谁拥有代码 | 复制后失联，无人知道哪份是最新 | 每站有自己的副本，manifest 记录来源版本 |
| 加一个站 | 复制仓库 + 改 4 个身份文件 + 修行尾 | `pnpm kit:new --id=x --archetype=app`，30 分钟 |
| 改一个 token | 改 v4 的 `@theme` + 改 v3 的 `config.js` | 改 `kit/shared/styles/tokens.css` → `kit:sync` |
| 修 cache 的 bug | 改 5 份，不确定改全 | 改 kit 一处 → sync → doctor 报告谁没跟上 |
| kzn 想改卡片布局 | 整目录同步会被覆盖 | 改自己那份，sync 时三方合并保留你的修改 |
| 加页面 | 复制别人的页面再改 | 在 `sites/x/front/<route>/` 新建目录 + entry 脚本，零影响 |
| 换数据源 | 动模板链 | 只改 `data-client` 的取数实现 |
| 某站想彻底独立 | 做不到 | `follow: false`，或整体拷出 |
| 身份配置 | 散在 package.json / favicon / friend-links | `config/site.json`，构建期 zod 校验 |
| 字段改名 | 运行时才炸 | 类型在 kit，构建期报错 |
| 行尾 | 各仓不一致，diff 全红 | 根 `.gitattributes` 统一 LF |

---

## 7. 实施

**任何站接入 kit 的四步（与构建器无关）**——maming、yunji、kzn、以后的第 6 站都走这四步：

1. **搬身份**：`config/site.json` 带过去（`id` / `name` / `tagline` / `description` / `url` / `base` / `repo`），站名不再写进任何页面；
2. **挑 archetype**：按 §4.4 判据（数量级 + 收录需求）选 `archive` / `catalog` / `app`，拿走它的 `ROUTES.md` + `routes/` + `entry/` + `DATA.md`；
3. **填 features**：`config/features.json` 只写要关的 cap，`CAPS` 表与真实目录对齐（缺省 = 全开）；
4. **接数据目录**：把 `data/index/*`、`data/{horses,races,persons}/{p}/`、`data/search/all.json` 放到站点自己名下，`data-client` 指着它。

**不需要**先转成某个构建器、某个框架或某个模板语法：四步做完即可 `build`。

### P0 · 建 kit 并从两站提取（3 人日）

**动作**
1. 建 `site-group/`，`pnpm-workspace.yaml` + catalog（pnpm 9.15 via corepack）。
2. `kit/shared/` 提取，逐项以「≥2 站在用」为门槛：
   - `styles/tokens.css`：24 个 token（实测两站 20 个共有且值 100% 一致，补 yunji 独有 4 个）
   - `styles/base.css`：两站共有的 reset、滚动条、`--ease-out`、`riseIn`/`rowIn`
   - `lib/util.ts`、`lib/cache.ts`、`lib/version.ts`：从 yunji `front/public/` 迁，TS 重写
   - `lib/site-config.ts`：zod，字段取自 `config/site.json`（yunji 侧是 `config/sire.json` 的 `site` 段）
   - `lib/features.ts`：`CAPS` 表 + `enabled()`，取自 maming `front/scripts/features.mjs`
   - `lib/data-client.ts`：取自 maming `front/shared/data-client.ts`（缓存 / 分片 / base 拼接）
   - `types/entities.ts`：从 maming 旧 `src/lib/data.ts`（现拆为 `front/lib/types.ts` + `front/shared/data-client.ts`）提取类型部分
3. `kit/archetypes/archive/`：从 maming 旧档案页的骨架（`Base` / `Names` / `Info` / `Aliases` / `Pedigree` 五件）提取结构与 render 件，**取数全部走 `data-client`**，archetype 只留 `DATA.md` 说明读哪些文件。
4. `kit/archetypes/catalog/`：从 maming 现役 9 个入口提取——`front/shell.html` 的占位符契约、`front/<route>/index.html` 的正文结构、`front/pages/*.ts` 的入口形态。
5. `kit/archetypes/app/`：从 yunji 的 `index.html` 外壳 + `pages/*.html` 提取骨架。
6. `kit/stack/`：`package.json.tpl`、`vite.config.tpl.js`、`shell.tpl.html`、`serve.config.tpl.json`、`tsconfig.json`、`deploy.tpl.yml`。

**验证**：kit 内每个文件都能指出「哪两个站在用」，列不出两个的移回站点。

### P1 · 分发工具（2 人日）

**动作**
1. `new-site.mjs`：选型 → 复制 stack + 型骨架（`ROUTES.md` / `routes/` / `entry/` / `DATA.md`）+ 生成 manifest + 空 entry 脚本。
2. `sync.mjs`：读 manifest → 逐文件判定（§4.2 表）→ 覆盖或 `merge3` → 更新 manifest。
3. `doctor.mjs`：
   - 每站 `config/site.json` 过 zod
   - `sites/*` 之间无跨站 import（正则扫）
   - **契约体检**：`front/*/index.html` 与 `CAPS` 表一一对应；每页 `<body>` 有 `data-cap`；
     entry 脚本无裸 `fetch('data/`、无写死 base 前缀（§4.6 三条）
   - manifest 里 `modified: true` 的文件数与实际不符时告警
   - kit 内每个文件至少被 2 个 manifest 引用
4. `merge3.mjs`：`git merge-file --stdout` 封装，冲突时写 `.rej`。

**验证**：造一个 dummy 站，跑 `kit:sync` 三遍，第二三遍应为「0 变更」；手工改站内某文件后再 sync，验证三方合并保留修改。

### P2 · 两站接入（2 人日）

**动作**

maming（已迁 Vite MPA，故此项是「接入 kit」而非「迁到 kit」）：
- `front/styles/global.css`（2,247 行）拆三份：
  - token 段（12–38 行）→ 用 kit 副本
  - 通用件（外壳/表/徽章/分页/空态/动效，约 1,100 行）→ 用 kit 副本
  - 业务样式（名称四格、分级徽章、血统格、产地缩写，约 700 行）→ **留站**
- 旧 `src/lib/data.ts` 拆分已完成：类型 → `front/lib/types.ts`（→ kit）；取数 → `front/shared/data-client.ts`（→ kit）
- 9 个入口的 `<!--mmt {...}-->` 元信息与 `CAPS` 表对齐，`shell.html` 的占位符只留 `{{SITE_NAME}}` 等 6 个
- `front/scripts/features.mjs` 的 `CAPS` 抽出成 `kit/shared/lib/features.ts`，站内留薄壳
- `vite.config.js` 的 `base` 读 `config/site.json`（禁止写死）；本地预览统一 `python serve.py` + `serve.config.json`

yunji：
- `tailwind.config.js` → v4 迁移（`@import "tailwindcss"` + `@theme`），token 用 kit 副本
- `pages/theme.css` 602 行拆：base + 通用件 → kit；站点特有留
- `gen-site-config.mjs` → 用 `kit/shared/lib/site-config`
- `front/public/` 20 个脚本：5 个换成 kit 副本，其余留站
- 行尾归一（CRLF → LF），让 diff 恢复可读

**验证**：两站 build 成功；截图 diff 像素差 < 0.1%；`git diff --stat` 不再整文件重写。

### P3 · 型分层与 kzn 接入（1.5 人日）

**动作**
1. 把 maming 归 `archive`、yunji 归 `app`，manifest 记录型别。
   （**已变更 2026-12**：maming 实际归 `catalog`，见 §4.4 的变更记录；本行保留当时计划。）
2. kzn：`kit:new` 生成骨架 → 从 yunji 迁数据 → 填 `config/{site,features}.json`。它从第一天起就是**独立副本**，不是 yunji 的镜像。

**验证**：kzn 加一个 yunji 没有的页面，`git diff` 只出现 `sites/kzn/**`。

### P4 · 试点与观察（可选）

jbis / racing-calendar 用 `app` 型重建，或长期游离。本期不做。

**总工时**：P0–P3 约 **8.5 人日**。

---

## 8. 影响范围

### 8.1 maming-tongyi

| 文件 | 改动 | 风险 |
| --- | --- | --- |
| `front/styles/global.css`（2,247 行） | 拆 token / 通用件 / 业务样式三份，前两份用 kit 副本 | **中**：拆分易漏，需逐页截图 |
| `front/lib/types.ts` + `front/shared/data-client.ts`（旧 `src/lib/data.ts` 443 行已拆出） | 类型与数据层进 kit，站内留薄壳；`data-client` 是唯一取数入口 | 中：名录页与 `edit/` 都经它，要一起改 |
| `front/{horses,races,jockeys,trainers}/index.html` + `front/pages/*.ts` | 取数改走 kit 的 `data-client`，路径由 `BASE_URL` 拼接 | 中：分页顺序必须逐条一致 |
| `front/{horse,race,person,edit}/index.html` | 只留骨架与 `?uid=` 解析；`<body data-cap>` 与 `CAPS` 对齐 | 中：cap 缺一格，关掉后就成白页 |
| `front/shell.html`（唯一布局） | 只留 `{{SITE_NAME}}` 等占位符，值全部来自 `config/site.json` | 低 |
| `front/vite.config.js` | `base` 读 `config/site.json`；`shellPlugin` 抽到 kit `stack` | 低 |
| `front/scripts/features.mjs` | `CAPS` 表抽到 kit，站内读 `config/features.json` | 低 |
| `front/shared/edit-gate.ts` | `putMerged()` 的 sha 乐观锁 + 条目级并集不动，只换 kit 的 util | 低 |
| `package.json` | `"vite": "catalog:"` 等 | 低 |
| `.github/workflows/deploy.yml` | 路径改到 `sites/maming/**` | 低 |

**不动**：`pipeline/**`、`public/data/**`、`db/schema.sql`、`docs/SCHEMA.md`、`serve.py` / `serve.config.json`。

### 8.2 yunji-web

| 文件 | 改动 | 风险 |
| --- | --- | --- |
| `tailwind.config.js` | 删，迁 Tailwind v4 | **中**：v4 的变体语法差异（`data-[on=true]:` 等）需逐页核 |
| `pages/theme.css`（602 行） | 拆 base / 通用件 / 站点特有 | 中 |
| `postcss.config.js` | 删（v4 用 Vite 插件） | 低 |
| `vite.config.js` | 改用 `@tailwindcss/vite`；端口读 config | 低 |
| `scripts/gen-site-config.mjs` | 用 kit 实现，本文件变薄壳 | 低 |
| `config/sire.json` | `site` 段迁 `config/site.json`，`sire` 段保留 | **中**：`run_update.py`、`scripts/**`、workflow 都引用，先 grep 全量引用点 |
| `front/public/*.js` | 5 个换 kit 副本，15 个留站 | 中：逐个替，每次 build 验 |

**不动**：`front/pages/*.html`、`editor*.js`、`data/**`、`scripts/**`。

### 8.3 kzn-web

`kit:new` 重建（或原地改）：填 config、行尾归一、manifest 初始化。
4 个身份文件从代码树消失（`favicon.svg` 保留，`package.json` 的 name 由 config 派生）。

---

## 9. 拓展能力

| 场景 | 做什么 | 触碰其他站 |
| --- | --- | --- |
| 加第 6 个站 | `kit:new --id=x --archetype=app` | 否 |
| 加一种新型（如 `feed` 型） | 在 `kit/archetypes/` 新建，只影响用它生成的站 | 否 |
| 某站加页面 | 在 `sites/x/front/<route>/` 建目录 + `index.html` + entry 脚本 + 登记 `CAPS` | 否 |
| 某站换掉共享组件 | 改自己那份（复制来的） | 否 |
| 某站换数据源 | 只改自己的 `data-client` 实现 | 否 |
| 全站换主色 | 改 kit tokens → sync | 是（期望） |
| 某站拒绝某次升级 | `kit:sync --site=x --hold`，manifest 记 `pinned` | 否 |
| 某站彻底独立 | `follow: false` 或整体拷出 | 否 |
| 独立后又想回队 | `follow: true` + 一次三方合并 | 否 |
| 字段新增 | 改 kit 类型 → 所有站构建期报错直到补齐 | 是（期望） |
| 跨站引用 | `config/site.json` 的 `crossSite` 填地址，空 = 关闭 | 否 |

---

## 10. 不做什么

1. **不做共享包**（`@x/theme` 这类）。一旦有包，就有中心和版本地狱。
2. **不设样板站**。kit 不从任何站「升级」而来，是独立提取。
3. **不自动覆盖站点修改**。改过的文件必须三方合并，冲突就停下。
4. **不为未来设计型**。只建 `archive` / `catalog` / `app` 三个真实存在的型（`catalog` 是 2026-12 maming 迁入时才建的）。
5. **不规定构建器**。参考实现是 Vite MPA + Tailwind v4，站点有权换成别的（只要 §4.6 三条契约在）；
   站内要不要用客户端脚本、用多少，站点自己定。
6. **不把数据放进 kit**。kit 只放类型。
7. **不动 pipeline 业务逻辑**。限速常量与名称折叠这类纯函数才进 shared。
8. **本期不接 jbis / racing-calendar**。等前三站稳定一个季度。

---

## 11. 验收标准

| # | 标准 | 验证 |
| --- | --- | --- |
| 1 | 两站构建成功 | `pnpm -r build` 退出码 0 |
| 2 | 视觉零漂移 | 前后截图 diff < 0.1% |
| 3 | 改一处生效 | 改 kit token → sync → 两站同时变色 |
| 4 | 加站 ≤ 30 分钟 | 计时 `kit:new` → build |
| 5 | **零中心依赖** | `rm -rf kit tooling && pnpm -C sites/yunji build` 成功 |
| 6 | 站点间零引用 | `doctor` 扫出跨站 import 时失败 |
| 7 | 站点修改被保留 | 改站内文件 → sync → 三方合并后修改仍在 |
| 8 | 脱队可用 | `follow:false` 后 sync 跳过，站仍能 build |
| 9 | kit 无杂物 | doctor 报告「每个 kit 文件至少被 2 站引用」 |
| 10 | maming 不劣化 | 构建 ≤ 4m22s × 1.1 |
| 11 | 独立拓展 | kzn 加页面 + 改组件，`git diff` 只在 `sites/kzn/**` |
| 12 | **契约可交接** | 换构建器 / 新站只看 §4.6 + 任一型小节，能列出目录、脚本、数据、cap 四张清单 |

**第 5 条是整份方案的试金石。** 它成立，才叫「独立」；不成立，就还是中心依赖换了张脸。

---

## 12. 待决问题

| # | 问题 | 选项 | 建议 |
| --- | --- | --- | --- |
| 1 | yunji 是否随本次升 Tailwind v4 | 升 / 保留 v3 双份 token | **升**，否则「一套样式」是假的 |
| 2 | maming 的 `public/data`（63 MB）是否出仓 | 留站内 / 独立仓 | 先留，仓库 >500 MB 再议 |
| 3 | 是否引入 changeset 记录 kit 变更 | 要 / 不要 | 单人维护，用 `kit/VERSION` + commit message 足够 |
| 4 | jbis / racing-calendar 何时接入 | 本期 / 下期 | 下期，先看前三站跑一个季度 |
| 5 | 原仓库如何处置 | 归档 / 删除 | 归档只读至少一年 |

---

## 附录 · v1 → v2 变更摘要

| 项 | v1 | v2 |
| --- | --- | --- |
| 共享方式 | `packages/*` 被 import | kit 复制分发，零依赖 |
| 样板 | maming 当底座 | kit 独立，不属于任何站 |
| 页面与数据 | 未分离 | 页面只吃骨架，取数只在 `data-client` |
| 型 | 无 | archive / catalog / app，按数量级 + 收录需求判据 |
| 型与构建器 | 隐含绑定 Astro | 解耦：archetype = 路由 + entry + 数据 + cap，任「目录即路由」构建器可承载 |
| 同步 | 包版本 | manifest + 三方合并 |
| 脱队 | 无 | `follow: false` |
| 工时 | 9 人日 | 8.5 人日 |
| 试金石 | 无 | 删掉 kit 后站点仍能 build |

---

## 变更记录

- 2026-12-10 · archetype 改为框架无关（Astro → Vite MPA，契约与实现解耦）
- 2026-12-03 · v2 草案：推翻共享包，改为 kit 分发
