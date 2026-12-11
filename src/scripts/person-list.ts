/**
 * 骑手 / 练马师列表：同一份 `data/index/persons.json`（3,675 行），按 role 拆分。
 *
 * 两个页面共用这里而不是各写一份，是因为除了 role 与文案，取数、列、关键词求交
 * 完全相同；分开写就会各自维护一套「同一个人两个角色」的交集逻辑。
 */
import { mountList } from './list-view';
import type { Column, ListCtx, Source } from './list-view';
import { baseUrl, loadPersonIndex, rowsAsObjects, searchNames } from './data-client';
import { esc } from '../lib/format';

type Row = {
  uid: string;
  name: string;
  orig: string | null;
  role: string;
  nationality: string | null;
  horses: string[] | null;
  /** 其他写法（归一后非主名的名字）：`A P O'Brien` 之于 `Aidan O'Brien` */
  variants: string[] | null;
};

export function mountPersonList(root: HTMLElement, role: 'jockey' | 'trainer'): void {
  let all: Row[] | null = null;
  let allP: Promise<Row[]> | null = null;
  let viewTotal = 0;

  function loadAll(): Promise<Row[]> {
    if (all) return Promise.resolve(all);
    if (!allP) {
      allP = loadPersonIndex().then((file) => {
        all = rowsAsObjects(file) as unknown as Row[];
        return all;
      });
    }
    return allP;
  }

  const source: Source = {
    total: () => viewTotal,
    async page(offset: number, limit: number, ctx: ListCtx): Promise<Record<string, unknown>[]> {
      const rows = await loadAll();
      const kw = ctx.keyword;
      const view = rows.filter((r) => r.role === role && (!kw || kw.has(r.uid)));
      viewTotal = view.length;
      return view.slice(offset, offset + limit) as unknown as Record<string, unknown>[];
    },
  };

  const columns: Column[] = [
    { key: 'name', label: '主名', render: (r) => `<span class="tzh">${esc(r.name as string)}</span>` },
    {
      key: 'orig',
      label: '原名',
      render: (r) => (r.orig ? `<span class="ten">${esc(r.orig as string)}</span>` : '<span class="dim">—</span>'),
    },
    {
      // 其他写法：同一实体在公告里的另一种拼法（`A P O'Brien` / `Aidan O'Brien`）。
      // 只陈列、不当主名、不进分级（SCHEMA §2.1.1）；一格里最多摊 3 条，余下折成 +N，
      // 免得一个长名字把整行撑成两行高（列表 200 行，高一行就差 200px）。
      key: 'variants',
      label: '其他写法',
      render: (r) => {
        const vs = (r.variants ?? []).filter(Boolean);
        if (!vs.length) return '<span class="dim">—</span>';
        const head = vs.slice(0, 3).map((v) => `<span class="chip">${esc(v)}</span>`).join('');
        const more = vs.length > 3 ? `<span class="chip dim">+${vs.length - 3}</span>` : '';
        return `<span class="chips">${head}${more}</span>`;
      },
    },
    {
      key: 'nationality',
      label: '国籍',
      width: '110px',
      render: (r) => (r.nationality && r.nationality !== '—' ? esc(r.nationality as string) : '<span class="dim">—</span>'),
    },
    {
      key: 'horses',
      label: '关联马匹',
      width: '92px',
      align: 'right',
      // horses 是 uid 数组：总数才是列表里有用的信息，逐条展开留给详情页
      render: (r) => (Array.isArray(r.horses) && r.horses.length ? esc(String(r.horses.length)) : '<span class="dim">—</span>'),
    },
  ];

  mountList({
    root,
    columns,
    source,
    keyword: async (q) => {
      // searchNames 的人物命中不分角色，这里交出全量 person uid，source 里再按 role 求交
      const hits = await searchNames(q, 200000);
      return new Set(hits.filter((h) => h.kind === 'person').map((h) => h.uid));
    },
    placeholder: role === 'jockey' ? '查骑手名：原文 / 港译 / 简体' : '查练马师名：原文 / 港译 / 简体',
    rowHref: (r) => `${baseUrl()}person/?uid=${encodeURIComponent(String(r.uid))}`,
  });
}
