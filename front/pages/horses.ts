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
let ready: Promise<void> | null = null;

function init(): Promise<void> {
  if (!ready) {
    ready = getManifest().then((m) => {
      // manifest 里的桶已按桶名升序
      buckets = m.buckets.horses;
    });
  }
  return ready;
}

/**
 * 列表顺序（2026-12-25 起）：生年倒序（2026 → 2025 → …，缺生年的排最后）→ 同生年按地区分组
 * （地区名拼音序，缺地区「—」排最后）→ 同地区沿用索引原来的 uid 升序。
 *
 * 为什么在前端排：桶是按 uid 前两位（≈产地）分的，生年是跨桶的（2026 年的马散在
 * 爱尔兰 / 日本 / 英国 / 澳洲… 各桶里），按桶拼接永远排不出「生年倒序」。所以与赛事列表
 * 一样一次装配全量（30 个桶、约 3.5 MB，data-client 有内存 + Cache API 两层缓存）再切片分页。
 */
const UNKNOWN_REGION = '—';
function compareRows(a: Row, b: Row): number {
  const ya = a.birth_year;
  const yb = b.birth_year;
  if (ya !== yb) {
    if (ya == null) return 1; // 缺生年排最后
    if (yb == null) return -1;
    return yb - ya; // 生年倒序：2026 → 2025 → …
  }
  const ra = a.region && a.region !== UNKNOWN_REGION ? a.region : '';
  const rb = b.region && b.region !== UNKNOWN_REGION ? b.region : '';
  if (ra !== rb) {
    if (!ra) return 1; // 缺地区排最后
    if (!rb) return -1;
    return ra.localeCompare(rb, 'zh-CN'); // 同生年按地区分组（同地区相邻）
  }
  return String(a.uid).localeCompare(String(b.uid));
}

/** 全量视图：首次取数时装配并排序一次后常驻内存（顺序即列表顺序） */
let all: Row[] | null = null;
let allP: Promise<Row[]> | null = null;

function loadAll(): Promise<Row[]> {
  // 先等 manifest：buckets 为空时 Promise.all([]) 会装配出一个空视图（地区选项可能比首屏早一步调用）
  return init().then(() => {
    if (all) return all;
    if (!allP) {
      // 30 个桶并发拉，合起来按列表顺序排好
      allP = Promise.all(
        buckets.map((b) => loadHorseIndex(b.p).then((f) => rowsAsObjects(f) as unknown as Row[])),
      ).then((parts) => {
        all = parts.flat().sort(compareRows);
        return all;
      });
    }
    return allP;
  });
}

let viewTotal = 0;

const source: Source = {
  total: () => viewTotal,
  async page(offset: number, limit: number, ctx: ListCtx): Promise<Record<string, unknown>[]> {
    const rows = await loadAll();
    const region = ctx.filters.r || '';
    const kw = ctx.keyword;
    const view = !region && !kw
      ? rows
      : rows.filter((r) => (!region || r.region === region) && (!kw || kw.has(r.uid)));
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
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh-CN'))
    .map(([v, n]) => ({ v, t: `${v}（${n}）` }));
}

const dim = '<span class="dim">—</span>';

/** 四栏名称并列：原名 → 英文名 → 港译 → 简体。
 *  四栏一律正文黑：同值（原文 = 英文、简体 = 港译）是常态而非缺数据，
 *  转灰会让整列发白，看着像那一栏没抓到。列不删，删了各家行就对不齐；
 *  只有**真的没有**这一栏时才给破折号（`.dim`）。
 *
 *  窄屏（卡片）只做取舍、不加列：原名当标题（mbTitle），原名缺就由港译顶上
 *  （.mb-only 兜底，桌面那张表里港译本来就有自己一列）；英文名逐行判断——与原名
 *  逐字同值就不上卡片（全量 21,670 行里 84.9% 同值，照搬等于把标题重复一遍），
 *  不同值才露出来（多为日文片假名原名的拉丁转写）。港译 / 简体两栏都留：简体与港译
 *  同值的只占 26%，两栏是两份不同信息（繁 → 简）。 */
const columns: Column[] = [
  {
    key: 'orig',
    label: '原名',
    mbTitle: true,
    render: (r) => {
      const orig = r.orig ? `<span class="ten">${esc(r.orig as string)}</span>` : dim;
      // 原名与英文名都缺（unk-*）时卡片标题会是「—」：窄屏用港译把标题撑起来
      if (!r.orig && !r.en && r.hk) {
        return `<span class="pc-only">${orig}</span>` +
          `<span class="mb-only tzh">${esc(r.hk as string)}</span>`;
      }
      return orig;
    },
  },
  {
    key: 'en',
    label: '英文名',
    mbHide: (r) => !r.en || r.en === r.orig,
    render: (r) => (r.en ? `<span class="ten">${esc(r.en as string)}</span>` : dim),
  },
  {
    key: 'hk',
    label: '港译',
    render: (r) => (r.hk ? `<span class="tzh">${esc(r.hk as string)}</span>` : dim),
  },
  {
    key: 'sc',
    label: '简体',
    render: (r) => (r.sc ? `<span class="tzh">${esc(r.sc as string)}</span>` : dim),
  },
  { key: 'region', label: '地区', width: '90px' },
  { key: 'sex', label: '性别', width: '60px' },
  { key: 'birth_year', label: '生年', width: '70px', align: 'right' },
];

const root = document.getElementById('horses-list');
if (root) {
  mountList({
    root,
    columns,
    source,
    filters: [{ key: 'r', label: '地区', options: regionOptions }],
    keyword: async (q) => {
      // 关键词必须走 searchNames：索引里已展开繁简两套键，本地字符串匹配会漏一半
      const hits = await searchNames(q, 200000);
      return new Set(hits.filter((h) => h.kind === 'horse').map((h) => h.uid));
    },
    placeholder: '查马名：原文 / 港译 / 简体（繁简皆可）',
    rowHref: (r) => `${baseUrl()}horse/?uid=${encodeURIComponent(String(r.uid))}`,
  });
}
