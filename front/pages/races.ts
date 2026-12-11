/**
 * 赛事列表入口 —— 从 src/pages/races/index.astro 的 <script> 原样迁出，只改了模块前缀：
 *   ../../scripts/* → ../shared/*
 *   ../../lib/*     → ../lib/*
 */
import { mountList } from '../shared/list-view';
import type { ListCtx, Source } from '../shared/list-view';
import { raceColumns } from '../shared/race-columns';
import { baseUrl, loadRaceIndex, rowsAsObjects, searchNames } from '../shared/data-client';

type Row = {
  uid: string;
  name: string;
  orig: string | null;
  date: string | null;
  venue: string | null;
  grade: string | null;
  region: string | null;
  runners: number | null;
};

let all: Row[] | null = null;
let allP: Promise<Row[]> | null = null;
let viewTotal = 0;

function loadAll(): Promise<Row[]> {
  if (all) return Promise.resolve(all);
  if (!allP) {
    allP = loadRaceIndex().then((file) => {
      all = rowsAsObjects(file) as unknown as Row[];
      return all;
    });
  }
  return allP;
}

/** 当前筛选 + 关键词下的视图（2,812 行，直接内存过滤比给每页写一套分页便宜） */
function viewOf(ctx: ListCtx, rows: Row[]): Row[] {
  const year = ctx.filters.y || '';
  const region = ctx.filters.r || '';
  const grade = ctx.filters.g || '';
  const kw = ctx.keyword;
  if (!year && !region && !grade && !kw) return rows;
  return rows.filter(
    (r) =>
      (!year || (r.date || '').slice(0, 4) === year) &&
      (!region || r.region === region) &&
      (!grade || r.grade === grade) &&
      (!kw || kw.has(r.uid)),
  );
}

const source: Source = {
  total: () => viewTotal,
  async page(offset: number, limit: number, ctx: ListCtx): Promise<Record<string, unknown>[]> {
    const rows = await loadAll();
    const view = viewOf(ctx, rows);
    viewTotal = view.length;
    return view.slice(offset, offset + limit) as unknown as Record<string, unknown>[];
  },
};

function distinct(rows: Row[], pick: (r: Row) => string | null, sortDesc = false): { v: string; t: string }[] {
  const count = new Map<string, number>();
  for (const r of rows) {
    const v = pick(r);
    if (!v) continue;
    count.set(v, (count.get(v) || 0) + 1);
  }
  const list = [...count.entries()];
  list.sort(sortDesc ? (a, b) => b[0].localeCompare(a[0]) : (a, b) => b[1] - a[1]);
  return list.map(([v, n]) => ({ v, t: `${v}（${n}）` }));
}

const GRADE_CLASS: Record<string, string> = {
  G1: 'grade-g1',
  G2: 'grade-g2',
  G3: 'grade-g3',
  Listed: 'grade-listed',
  Handicap: 'grade-open',
};

const columns = raceColumns;

const root = document.getElementById('races-list');
if (root) {
  mountList({
    root,
    columns,
    source,
    filters: [
      { key: 'y', label: '年份', options: async () => distinct(await loadAll(), (r) => (r.date || '').slice(0, 4), true) },
      { key: 'r', label: '地区', options: async () => distinct(await loadAll(), (r) => r.region) },
      { key: 'g', label: '级别', options: async () => distinct(await loadAll(), (r) => r.grade) },
    ],
    keyword: async (q) => {
      const hits = await searchNames(q, 200000);
      return new Set(hits.filter((h) => h.kind === 'race').map((h) => h.uid));
    },
    placeholder: '查赛事名：原文 / 港译 / 简体',
    rowHref: (r) => `${baseUrl()}race/?uid=${encodeURIComponent(String(r.uid))}`,
  });
}
