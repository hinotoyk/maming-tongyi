# 数据源契约

本站有**两个**数据源，可以互相补，但谁也不是谁的超集：

| 源 | 抓什么 | 时效 | 字段 | 管线 |
|---|---|---|---|---|
| 新闻站 `racingnews.hkjc.com` | 「出賽馬匹名單」公告（docx / .doc / 内联表） | 赛前 1–2 天 | 马号、档位、负磅、骑师、练马师、评分 | `s0 → s1 → s2 → s3` |
| 官方 CMS `consvc.hkjc.com` | 越洋排位表 `Entries` 节点 | 赛前 3–5 天 | 英文原名、香港译名、练马师（**无**骑师/磅重） | `simulcast.py` |

两者按「赛期 + 组 + 场」对齐（新闻侧是「海外賽事第X組 第Y場」），实测 11–12 月 65 场里
62 场行数完全一致；差异只有三类：官网含**後備馬**、官网个别 Race 没有 Entries 节点、
新闻侧赛前那几天还没发。完整数据见 `pipeline/_explore/compare_sources.py`。

---

# 越洋排位表（官方 CMS）数据契约

> 记录时间：2026-11-30。**结论先行**：越洋（S1/S2/…）的出赛马匹表不在 QIDS，
> 也不在新闻站 docx，而在 Sitecore CMS 的 `Entries` 节点里。以下契约已实测跑通。

## 1. 端点

```
POST https://consvc.hkjc.com/content-api/JCRW/api/graph?sc_apikey=%7bCF83F525-0B06-44FE-B643-3258BCDA089A%7d
Content-Type: application/json
Origin:  https://racing.hkjc.com
Referer: https://racing.hkjc.com/

body: {"query": "...", "variables": {...}}
```

- 只接受 **POST**（GET 一律 404）。
- apikey 明文写在 `https://racing.hkjc.com/simulcast/informationAsset/config/globalConfig.js`
  的 `DATA_SOURCES.CMS_URI`，前端人人可见，不是凭据。
- 这就是 **Sitecore Search（SSC）** 接口，不是 JSS 内容树 API：`item(path:)` 能按路径取节点，
  但 `item()` 对没有该语言版本的节点返回 `null`（不是报错）。zh-HK 缺失时换 `en` 往往能取到。

## 2. 内容树结构

```
/sitecore/content/Sites/JCRW/Meetings/
├── Local/                                       本地赛事（QIDS 也有）
└── Simulcast/                                   越洋赛事
    └── {season}/                                26_27 = 2026-07 起算的马季
        └── {YYYYMMDD_Sn}/                       MeetingDate，一个会议
            └── Races/                           Races 文件夹
                └── {YYYYMMDD_Sn_Rn}/            Race，一场
                    └── Entries/                 Entries 节点（可能有，也可能没有）
```

**命名坑**：会议节点名不统一。2026-12-06 之前是 `20261206_S1`，之后出现 `20261227_1`。
解析时按 `^(\d{8})(?:_S?(\d+))?$` 取日期与组号，不要假定一定有 `S` 前缀。

**赛季换算**：7 月及以后 `yy_yy+1`，1–6 月 `yy-1_yy`（2026-10-03 → `26_27`）。

## 3. Entries 节点

`Entries` 节点只有一个字段 `entries`，值是一段 **TSV 文本**：

```
馬名		練馬師	
BATTLE CRY (JPN)	戰鼓雷動 (日)	Noboru Takagi	高木登
DANON FIGO (JPN)	野田型格 (日)	Yasuo Tomomichi	友道康夫
```

四列：`英文原名` / `香港译名` / `練馬師英文` / `練馬師中文`。
原名后缀 `(JPN)` 是产地，港译后缀 `(日)` 是国籍简写——与新闻站 docx 表的口径一致。

**注意**：这里只有马名 + 練馬師。**没有**马号、档位、负磅、骑师、评分。
要这些字段只能回到新闻站 docx 表（`cache/entries.csv`）。

## 4. 复现

```bash
# 正式入口（入库产物 data-src/simulcast_entries.csv，幂等覆盖）
python pipeline/simulcast.py --from 2026-11-01 --to 2026-12-31
python pipeline/simulcast.py --day 2026-12-06 --ahead 21
# 与新闻站逐场对照（探索脚本，不出网）
python pipeline/_explore/compare_sources.py
```

产物：`data-src/simulcast_entries.csv`、`cache/_probe_sim/compare.csv`。

## 5. 已验证的失败路径（不要再试）

| 尝试 | 结果 |
|---|---|
| QIDS `raceMeetingProfile(date, venueCode)` | 恒返回 `[]`，连 12-02 跑马地这种确定存在的会议也是空——该字段只服务「当天」 |
| QIDS `getHomeBasicInfo(localSim: SIM)` | `commonMeetings` 为空数组：越洋会议根本不在 QIDS |
| QIDS `SimulcastRaceInfo / HorseByMeetingRace` | 空数组，变量（date/venueCode/venCode 各种组合）都试过 |
| 老站 `www.hkjc.com/chinese/racing/starters*_c.asp` | 服务端渲染但忽略 `venue=S1`，只有本地赛事 |
| `racing.hkjc.com/zh-hk/overseas/entries` 页面 HTML | Next.js 纯客户端渲染，33KB 壳、0 个 `<table>` |

## 6. 与新闻站的关系（11–12 月实测）

| 指标 | 结果 |
|---|---|
| 官网场次 | 65（11-01 ~ 12-27），973 行 |
| 新闻侧命中 | 64 场，966 行 |
| 行数完全一致 | 62 场 |
| 官网比新闻多 | 2 场共 8 行（`11-15 S2 R7` +5、`11-22 S1 R1` +3，多出来的是**後備馬**） |
| 官网比新闻少 | 1 场（`11-05 S1 R1`：CMS 里该 Race 下**没有 Entries 节点**） |
| 只有官网有 | 1 场（`12-06 S1 R1` 日本冠軍盃 19 匹，新闻只发了報名名單） |

**结论**：两边不是互补的两个全集，而是**同一份官方名单的两个出口**——
官网早（赛前数天就有）、新闻晚（赛前 1–2 天）、新闻多出骑师磅重、官网多出後備馬。
归一化时应以「赛期 + 组 + 场」为主键，官网作**先到先得**，新闻作**字段补全**。

## 7. 归一化待定项

1. **後備馬**：官网表把後備/替補也列进来，新闻的「最後宣佈」只列正选。
   需要一条判据（`entries` 里没有标记位，可能只能按「名单尾部多出的马」推断，或与新闻对齐后取差集）。
2. **主键**：CMS `(date, group, race_no)` ↔ 新闻 `(race_date, session=第X組第Y場)` ↔ 现有
   `race_uid`（`jra-2026-一哩冠軍賽`）。三套体系需要一张映射表，`race_uid` 仍作对外主键。
3. **时效窗口**：官网 Entries 在赛前何时出现、赛后多久撤下，尚未测（需要连续几天采样）。
