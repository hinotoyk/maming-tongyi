# HKJC 官网 GraphQL 契约（探索记录，2026-11-30）

第二数据源 = 官网越洋转播排位表。以下是已确认的调用细节，避免下次重挖。
**未完成项写在文末**，别把这里的结论当"已接通"。

## 入口

| 项 | 值 |
| --- | --- |
| Endpoint | `https://info.cld.hkjc.com/graphql/base/` |
| 方法 | 仅 POST（GET 带 `?query=` 也返回 400） |
| 来源 | `https://racing.hkjc.com/simulcast/informationAsset/config/globalConfig.js` 的 `DATA_SOURCES.QIDS_URI` |
| 页面 | `https://racing.hkjc.com/zh-hk/overseas/entries?RaceDate=YYYYMMDD&Racecourse=S1&RaceNo=N` |

## 必需的请求头（关键）

只给 `Content-Type: application/json` 会返回 **88 字节伪错误**：

```json
{"errors":[{"message":"Your query doesn't match the schema. Try double-checking it!"}]}
```

这是网关层拦的，不是 GraphQL 引擎。补上同源头即可正常：

```
Origin: https://racing.hkjc.com
Referer: https://racing.hkjc.com/
```

`netguard.Guard.post(url, json_body=..., headers={...})` 已支持；它拒绝覆盖 UA / X-Forwarded-For。

## 响应编码

服务端**无视 Accept-Encoding 恒返回 gzip**（`content-encoding: gzip`，短响应如 `__typename` 也压缩）。
`Guard._once()` 已按 gzip 魔数兜底解压（只影响内存 body，不动落盘文件）。

## 错误语义

| 现象 | 含义 |
| --- | --- |
| 400 + `doesn't match the schema` | 查询文本不在服务端白名单（introspection 也被禁） |
| 400 + `Internal server error - GRAPHQL_PARSE_FAILED` | 语法/转义坏 |
| 400 + `Your input doesn't match the data type` | 枚举值不对（**这个错误很有用，说明字段名是对的**） |
| 200 + 空数组 | resolver 跑了但没匹配（参数口径不对） |

## 查询文本从哪来

`racing.hkjc.com` 的 chunk `39-oxo0t1ynu4.js` 里有 **50 条**完整查询文本（模板字符串），
已提取到 `cache/_probe_new/graphql_queries.json`。核心几条：

| 查询 | 变量 | 返回 |
| --- | --- | --- |
| `getHomeBasicInfo` | `localSim: LocalSim`, `meetingsOnly: Boolean!` | `commonMeetings[]`（id/venueCode/date/status/races） |
| `RaceMeetingProfile` | `date`, `venueCode` | `raceMeetingProfile[]`（races→runners：马号/马名/骑师/练马师/赔率） |
| `RaceCardProfile` | `date/venueCode/raceNumber/meetingDate/...` | `raceMeetingProfile` + `simulcastHorse` |
| `HorseByMeetingRace` | `meetingDate`, `raceNumber`, `venCode`, `ids` | `simulcastHorse[]`（id/brandNumber/name_ch/name_en） |
| `SimulcastRaceInfo` | 同上 | 马匹**往绩**（不是排位） |
| `SearchMeetingsInDateRange` | `path/language/from/to` | CMS 内容树里的越洋会议（Sitecore `extendedSearch`） |

## 已验证可用

```graphql
query { ... getHomeBasicInfo ... }
variables: {"localSim":"LOCAL","meetingsOnly":false}
```

返回 1,511 字节，含 `commonMeetings[0]`：`id=MTG_20261202_0001`, `venueCode=HV`,
`date=2026-12-02`, `totalNumberOfRace=9`。**证明 endpoint + 头 + 编码三条链路都通。**

`localSim` 枚举只接受 `LOCAL` / `SIM`（`BOTH`/`ALL`/`SIMULCAST` 均报输入类型不符）。
`SIM` 当前返回空数组。

## 未完成（卡点）

1. `RaceMeetingProfile(date="2026-12-02", venueCode="HV")` 返回空数组——即使该会议确实存在
   （getHomeBasicInfo 能查到）。推测这一族 resolver 需要额外上下文，或已废弃。
2. 越洋会议拿不到：`SIM` 空、`venueCode=S1` 空、`meetingDate` 三种格式（`2026-12-06` /
   `20261206` / 带 T00:00:00Z）都空。
3. CMS 内容接口 `https://consvc.hkjc.com/content-api/JCRW/api/graph?sc_apikey=...`（apikey 在
   globalConfig 里明文）GET 返回 404，可能只吃 POST，尚未验证。
4. 结论：**要定位"越洋排位表到底调哪个 query、传什么参数"，最省事的是浏览器抓 Network**
   （页面 URL 上的 RaceDate/Racecourse/RaceNo 三个参数最终映射成什么，看一次就够）。

## 抓取侧的既有事实（对照用）

- 新闻站索引 956 条里，`region=香港` 仅 25 条，其余 931 条是越洋转播赛事。
  **本地赛事基本不发「出賽馬匹名單」公告**（本地排位表只在官网），这是覆盖缺口的
  结构性原因，不是漏检。
- 越洋受注公告拆出的 558 个赛事条目中，532 个（95.3%）能在 40 天内配到名单公告；
  缺的 26 个里 16 个是英式赛期统称（皇家雅士谷賽期 / 光榮古活 / 約克伊波賽期）与
  新闻标题的具体赛事名对不上。
- 时效：11-23 受注的日本盃/夏季盃/冬盡錦標，名单公告 11-26~27 才发，滞后 3–7 天。
