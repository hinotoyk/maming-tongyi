/**
 * 赛事表的列定义：赛事列表页与首页「最近赛事」共用。
 * 两处各写一份的结果是首页与列表页的列序 / 级别配色逐次漂移，改一处忘一处。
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
    render: (r) => esc(fmtDate(r.date as string | null)),
  },
  {
    key: 'name',
    label: '赛事',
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
