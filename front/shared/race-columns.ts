/**
 * 赛事表的列定义：赛事列表页与首页「最近赛事」共用。
 * 两处各写一份的结果是首页与列表页的列序 / 级别配色逐次漂移，改一处忘一处。
 *
 * 窄屏（≤780px，styles/mobile.css 的 .mbcards 两列栅格）取舍 —— 卡片自上而下：
 *   ① 日期（mbTitle，不带标签，10.5px 灰）—— 眉标；
 *   ② 赛事名（mbTitle）：港译一行 + 原文一行；
 *   ③ 场地 | 级别（徽章各占半格，不占通栏长行）；
 *   ④ 出赛 | 地区。
 * 「哪一天哪一场」因此是同一张卡的头两行、挨着读；日期不做普通字段，是因为首列
 * 会被 list-view 包成 .cellgo（display:block），行内标签 + 块级值会把「日期」二字
 * 单独顶成一行，与右格的「场地」并排，读起来像给场地当标签。
 * 地区不做 mbHide：海外赛事（日本 / 韩国 / 中东）靠它区分，与场地不重复。
 * 桌面列序与列宽一概不动 —— ≥1320px 的吸顶表头按现在的总宽才装得下
 * （见 styles/list.css 的页面白名单）；日期列在桌面上仍是普通一格。
 */
import type { Column } from './list-view';
import { esc, fmtDate } from '../lib/format';

const GRADE_CLASS: Record<string, string> = {
  G1: 'grade-g1',
  G2: 'grade-g2',
  G3: 'grade-g3',
  Listed: 'grade-listed',
  Handicap: 'grade-open',
};

export const raceColumns: Column[] = [
  {
    key: 'date',
    label: '日期',
    width: '104px',
    // 卡片里当眉标（见文件头 ①）：mbTitle 去掉列名并排到最前；.mb-only / .pc-only
    // 让眉标只出现在窄屏，桌面那格仍是原样的日期文本（字号字重与改动前一致）。
    // .ten 由 .tname 的兄弟规则着色（10.5px 灰），所以外层要套一层 .tname。
    mbTitle: true,
    render: (r) => {
      const d = esc(fmtDate(r.date as string | null));
      return (
        `<span class="pc-only">${d}</span>` +
        `<span class="tname"><span class="mb-only ten">${d}</span></span>`
      );
    },
  },
  {
    key: 'name',
    label: '赛事',
    // 卡片标题：跟在日期眉标之后，是这张卡的主体（两列都标 mbTitle，栅格按 DOM 序落位）
    mbTitle: true,
    render: (r) =>
      `<span class="tname"><span class="tzh">${esc(r.name as string)}</span>` +
      (r.orig ? `<span class="ten">${esc(r.orig as string)}</span>` : '') +
      `</span>`,
  },
  {
    key: 'venue',
    label: '场地',
    render: (r) => (r.venue ? esc(r.venue as string) : '<span class="dim">—</span>'),
  },
  {
    key: 'grade',
    label: '级别',
    width: '82px',
    render: (r) => {
      const g = (r.grade as string | null) || '';
      if (!g) return '<span class="dim">—</span>';
      return `<span class="grade ${GRADE_CLASS[g] || 'grade-open'}">${esc(g)}</span>`;
    },
  },
  {
    key: 'runners',
    label: '出赛',
    width: '64px',
    align: 'right',
    render: (r) => (r.runners === null ? '<span class="dim">—</span>' : esc(String(r.runners))),
  },
  { key: 'region', label: '地区', width: '90px' },
];
