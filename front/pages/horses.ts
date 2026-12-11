/**
 * 马匹列表入口 —— 从 src/pages/horses/index.astro 的 <script> 原样迁出，只改了模块前缀：
 *   ../../scripts/* → ../shared/*
 *   ../../lib/*     → ../lib/*
 */
import { mountList } from '../shared/list-view';
import type { Column, ListCtx, Source } from '../shared/list-view';
import { baseUrl, getManifest, loadHorseIndex, rowsAsObjects, searchNames } from '../shared/data-client';
import { esc } from '../lib/format';

/** 索引行（列式 → 对象后）：与 data/index/horses/*.json 的 cols 一一对应 */
type Row = {
  uid: string;
  /** 主名（hk → original → en）：列表不再显示，检索、人物页 horse_names 仍按它对齐 */
  name: string;
  orig: string | null;
  en: string | null;
  hk: string | null;
  sc: string | null;
  region: string | null;
  sex: string | null;
  birth_year: number | null;
  curation: string;
};

/** manifest 是唯一的分桶来源（静态站点不能列目录） */
let buckets: { p: string; n: number }[] = [];
let grandTotal = 0;
let ready: Promise<void> | null = null;

function init(): Promise<void> {
  if (!ready) {
    ready = getManifest().then((m) => {
      // manifest 里的桶已按桶名升序，累计偏移即全量顺序
      buckets = m.buckets.horses;
      grandTotal = m.counts.horses;
    });
  }
  return ready;
}

// 桶级缓存：data-client 自己还有内存 / Cache API 两层，这里只省「列转行」的重复开销
const bucketCache = new Map<string, Row[]>();

async function bucketRows(p: string): Promise<Row[]> {
  let rows = bucketCache.get(p);
  if (!rows) {
    const file = await loadHorseIndex(p);
    rows = rowsAsObjects(file) as unknown as Row[];
    bucketCache.set(p, rows);
  }
  return rows;
}

/** 全量视图：只在出现筛选 / 关键词时才装配，装配一次后常驻内存 */
let all: Row[] | null = null;
let allP: Promise<Row[]> | null = null;

function loadAll(): Promise<Row[]> {
  // 先等 manifest：地区选项可能比首屏早一步调用（深链带着 ?r=），
  // 这时 buckets 还是空的，直接 Promise.all([]) 会装配出一个空视图。
  return init().then(() => {
    if (all) return all;
    if (!allP) {
      // 30 个桶并发拉（合计约 1.9 MB）；顺序按 manifest 拼回，保证与分页顺序一致
      allP = Promise.all(buckets.map((b) => bucketRows(b.p))).then((parts) => {
        all = parts.flat();
        return all;
      });
    }
    return allP;
  });
}

/** 全局偏移 → 桶下标 + 桶内偏移：第 80 页只落在 ir 桶里，不必碰前 79 页的桶 */
function locate(offset: number): { idx: number; local: number } {
  let acc = 0;
  for (let i = 0; i < buckets.length; i += 1) {
    if (offset < acc + buckets[i].n) return { idx: i, local: offset - acc };
    acc += buckets[i].n;
  }
  return { idx: buckets.length, local: 0 };
}

async function pageFromBuckets(offset: number, limit: number): Promise<Row[]> {
  const out: Row[] = [];
  let { idx, local } = locate(offset);
  while (out.length < limit && idx < buckets.length) {
    const rows = await bucketRows(buckets[idx].p);
    for (; local < rows.length && out.length < limit; local += 1) out.push(rows[local]);
    idx += 1;
    local = 0;
  }
  return out;
}

let viewTotal = 0;

const source: Source = {
  total: () => viewTotal,
  async page(offset: number, limit: number, ctx: ListCtx): Promise<Record<string, unknown>[]> {
    await init();
    const region = ctx.filters.r || '';
    const curation = ctx.filters.c || '';
    const filtered = !!(region || curation || ctx.keyword);

    if (!filtered) {
      // 无筛选：按桶累计偏移直取，深页成本 = 一个桶（最多跨页时两个）
      viewTotal = grandTotal;
      return pageFromBuckets(offset, limit) as unknown as Record<string, unknown>[];
    }

    // 有筛选：先装配全量视图，再在内存里过滤 + 本地分页（?p 依然生效）
    const rows = await loadAll();
    const kw = ctx.keyword;
    const view = rows.filter(
      (r) =>
        (!region || r.region === region) &&
        (!curation || r.curation === curation) &&
        (!kw || kw.has(r.uid)),
    );
    viewTotal = view.length;
    return view.slice(offset, offset + limit) as unknown as Record<string, unknown>[];
  },
};

async function regionOptions(): Promise<{ v: string; t: string }[]> {
  const rows = await loadAll();
  const count = new Map<string, number>();
  for (const r of rows) {
    const v = r.region || '—';
    count.set(v, (count.get(v) || 0) + 1);
  }
  return [...count.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([v, n]) => ({ v, t: `${v}（${n}）` }));
}

const dim = '<span class="dim">—</span>';

/** 四栏名称并列：原名 → 英文名 → 港译 → 简体。
 *  英文名与原名同值（拉丁马名）转灰，简体与港译同形（本来就写简体字）也转灰——
 *  两栏同值不是两条信息（SCHEMA §2.5），但列不能删，删了各家行就对不齐。 */
const columns: Column[] = [
  {
    key: 'orig',
    label: '原名',
    render: (r) => (r.orig ? `<span class="ten">${esc(r.orig as string)}</span>` : dim),
  },
  {
    key: 'en',
    label: '英文名',
    render: (r) => {
      if (!r.en) return dim;
      const same = r.en === r.orig;
      return `<span class="${same ? 'ten dim' : 'ten'}">${esc(r.en as string)}</span>`;
    },
  },
  {
    key: 'hk',
    label: '港译',
    render: (r) => (r.hk ? `<span class="tzh">${esc(r.hk as string)}</span>` : dim),
  },
  {
    key: 'sc',
    label: '简体',
    render: (r) => {
      if (!r.sc) return dim;
      const same = r.sc === r.hk;
      return `<span class="${same ? 'tzh dim' : 'tzh'}">${esc(r.sc as string)}</span>`;
    },
  },
  { key: 'region', label: '地区', width: '90px' },
  { key: 'sex', label: '性别', width: '60px' },
  { key: 'birth_year', label: '生年', width: '70px', align: 'right' },
  {
    key: 'curation',
    label: '状态',
    width: '90px',
    render: (r) =>
      r.curation === 'curated'
        ? '<span class="ok-dot"></span><span class="kk">已确定</span>'
        : '<span class="pd">待确认</span>',
  },
];

const root = document.getElementById('horses-list');
if (root) {
  mountList({
    root,
    columns,
    source,
    filters: [
      { key: 'r', label: '地区', options: regionOptions },
      {
        key: 'c',
        label: '状态',
        // 状态只有两档，写死即可（值 = 索引列 curation 的原始值）
        options: async () => [
          { v: 'curated', t: '已确定（日本籍）' },
          { v: 'pending', t: '待确认（其他地区）' },
        ],
      },
    ],
    keyword: async (q) => {
      // 关键词必须走 searchNames：索引里已展开繁简两套键，本地字符串匹配会漏一半
      const hits = await searchNames(q, 200000);
      return new Set(hits.filter((h) => h.kind === 'horse').map((h) => h.uid));
    },
    placeholder: '查马名：原文 / 港译 / 简体（繁简皆可）',
    rowHref: (r) => `${baseUrl()}horse/?uid=${encodeURIComponent(String(r.uid))}`,
  });
}
