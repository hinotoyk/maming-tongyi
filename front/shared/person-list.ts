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

  // 列序与桌面表原来的顺序一致：主名 / 原名 / 其他写法 / 国籍 / 关联马匹。
  //   · 桌面：「其他写法」无定宽、吃掉剩余宽度，国籍（110px）与马匹数（92px，右对齐）
  //     顶着表右缘，右缘不乱 —— 和改窄屏之前逐列相同。
  //   · 卡片（两列栅格，见 styles/mobile.css）：标题通栏在最前，两个「长字段」
  //     原名 / 其他写法也通栏，剩下的短字段 国籍 | 关联马匹 并排收在最后一行。
  //     通栏列必须凑在一起排在短字段之前：栅格是顺序排布，通栏项夹在两个短字段中间
  //     会在同一行留出一个空格子。
  const columns: Column[] = [
    {
      key: 'name',
      label: '主名',
      // 卡片标题：不带列名、通栏、排到卡片最前（styles/mobile.css 的 td.mb-title）。
      // 长人名（`A P O'Brien` / 港译的「甲、乙及丙」）在卡片里靠 td 的
      // overflow-wrap:anywhere 折行，不需要额外标记。
      mbTitle: true,
      render: (r) => `<span class="tzh">${esc(r.name as string)}</span>`,
    },
    {
      key: 'orig',
      label: '原名',
      // 原名是拉丁写法，常常一屏写不下（`Peter Charalambous & James Clutterbuck`）：
      // 卡片里通栏，别在半格宽里被挤成三行。
      mbFull: true,
      render: (r) => (r.orig ? `<span class="ten">${esc(r.orig as string)}</span>` : '<span class="dim">—</span>'),
    },
    {
      // 其他写法：同一实体在公告里的另一种拼法（`A P O'Brien` / `Aidan O'Brien`），
      // 只陈列、不当主名、不进分级（SCHEMA §2.1.1）。现存数据一条最多 3 个写法，
      // 而列表已经改成 20 条/页、窄屏又是卡片 —— 摊平比折成 +N 更好读，也就不再截断。
      // 桌面一行高一点换 20 行，不再是 200 行时的那个取舍。
      key: 'variants',
      label: '其他写法',
      // chip 列表在卡片里通栏：窄到半格时，一条联合署名就是一行竖排字。
      mbFull: true,
      render: (r) => {
        const vs = ((r.variants ?? []) as string[]).filter(Boolean);
        if (!vs.length) return '<span class="dim">—</span>';
        return `<span class="chips">${vs.map((v: string) => `<span class="chip">${esc(v)}</span>`).join('')}</span>`;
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
      // 桌面右对齐成一条数字边；卡片里 styles/mobile.css 把 td.num 一律改回左对齐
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
