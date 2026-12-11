/**
 * 列表页共享控制器（马匹 / 赛事 / 骑手 / 练马师 四个列表页共用一份）。
 *
 * 为什么要有它：四个页面的差别只有「取数」和「列定义」，其余——分页、URL 同步、
 * 骨架占位、空态、键盘回车、筛选项懒加载——逐字相同。抄四份的结果是四份
 * 各自跑偏的分页状态机（首页/末页按钮的禁用条件、越界页的收口、筛选后是否回第 1 页）。
 *
 * 数据全部由调用方给的 `source` 提供：控制器不知道「桶」「索引文件」这些概念，
 * 只负责把 `offset/limit` 交给 source，把拿到的行画成表。跨桶定位、全量过滤、
 * 关键词求交都在各页 source 里做（那里才知道自己的数据长什么样）。
 *
 * 一条纪律：所有用户数据（名称、地区、场地、筛选值）进 DOM 前一律 esc()，
 * 因为这里的行是字符串模板拼出来的，不是 Astro 的自动转义。
 */
import { esc } from '../lib/format';

export type Column = {
  key: string;
  label: string;
  width?: string;
  align?: 'left' | 'right';
  /** 单元格 HTML（**必须**自己 esc）；缺省按列名取原始值 */
  render?: (row: Record<string, unknown>) => string;
};

/** 一次取数的上下文：筛选值、关键词命中的 uid 集合都在这里，source 只读它 */
export type ListCtx = {
  page: number;
  filters: Record<string, string>;
  q: string;
  /** searchNames 求出的 uid 集合；null = 不按关键词收窄 */
  keyword: Set<string> | null;
};

export type Source = {
  /** 当前上下文下的总条数：**在 page() 之后调用**（page 负责把视图建好） */
  total: () => number;
  page(offset: number, limit: number, ctx: ListCtx): Promise<Record<string, unknown>[]>;
};

export type FilterDef = {
  key: string;
  label: string;
  /** 选项懒加载：首次聚焦下拉时才执行（马匹的地区要读 30 个桶） */
  options: () => Promise<{ v: string; t: string }[]>;
};

export type ListOpts = {
  root: HTMLElement;
  columns: Column[];
  source: Source;
  pageSize?: number;
  filters?: FilterDef[];
  /** 关键词 → uid 集合；不传则不显示搜索框 */
  keyword?: (q: string) => Promise<Set<string> | null>;
  rowHref: (row: Record<string, unknown>) => string;
  /** 关键词输入框的提示语 */
  placeholder?: string;
  emptyText?: string;
};

const SKELETON_ROWS = 12;

/** 首列的行内链接：整格可点，且是真正的 <a>（键盘 / 新标签页都正常） */
const firstColLink = true;

export function mountList(opts: ListOpts): void {
  const {
    root,
    columns,
    source,
    pageSize = 200,
    filters = [],
    keyword,
    rowHref,
    placeholder = '按名称检索（原文 / 港译 / 简体）',
    emptyText = '没有匹配的记录。换个关键词，或清空筛选。',
  } = opts;

  const hasBar = filters.length > 0 || !!keyword;

  // 搜索条：关键词框在前，筛选项在后；两者在 .searchrow 里共用一条基线
  const bar = hasBar
    ? `<div class="searchrow listbar">` +
      (keyword
        ? `<div class="sbox"><input type="search" data-kw autocomplete="off" placeholder="${esc(
            placeholder,
          )}" aria-label="按名称检索" /><button type="button" data-kwgo>搜索</button></div>`
        : '') +
      filters
        .map(
          (f) =>
            `<label class="flt"><span>${esc(f.label)}</span><select data-f="${esc(f.key)}" aria-label="${esc(
              f.label,
            )}"><option value="">全部</option></select></label>`,
        )
        .join('') +
      `</div>`
    : '';

  const thead =
    `<tr>` +
    columns
      .map(
        (c) =>
          `<th class="${c.align === 'right' ? 'num' : ''}"${c.width ? ` style="width:${esc(c.width)}"` : ''}>${esc(
            c.label,
          )}</th>`,
      )
      .join('') +
    `</tr>`;

  root.innerHTML =
    bar +
    `<div class="card listcard"><table class="listtbl"><thead>${thead}</thead><tbody data-rows></tbody></table></div>` +
    `<div class="empty listempty" hidden></div>` +
    `<div class="pager"><span class="listrange"></span><span class="pgs">` +
    `<button class="pg" data-go="first">首页</button>` +
    `<button class="pg" data-go="prev">上一页</button>` +
    `<span class="pgn">第 <b data-pn>1</b> / <b data-pt>1</b> 页</span>` +
    `<button class="pg" data-go="next">下一页</button>` +
    `<button class="pg" data-go="last">末页</button>` +
    `</span></div>`;

  const tbody = root.querySelector<HTMLElement>('[data-rows]')!;
  const emptyEl = root.querySelector<HTMLElement>('.listempty')!;
  const rangeEl = root.querySelector<HTMLElement>('.listrange')!;
  const pgsEl = root.querySelector<HTMLElement>('.pgs')!;
  const pnEl = root.querySelector<HTMLElement>('[data-pn]')!;
  const ptEl = root.querySelector<HTMLElement>('[data-pt]')!;
  const card = root.querySelector<HTMLElement>('.listcard')!;

  // ── 状态 ───────────────────────────────────────────────────────────
  const state = {
    page: 1,
    filters: {} as Record<string, string>,
    q: '',
    keyword: null as Set<string> | null,
  };
  let seq = 0; // 渲染序号：快速输入 / 连续翻页时只认最后一次
  let kwSeq = 0; // 关键词检索序号：慢的旧结果不许覆盖新结果
  let hasData = false;
  let lastPages = 1;

  // ── 深链还原：?p= / ?r= / ?c= / ?q=（键名由各页的 filters 决定）────────
  const sp = new URLSearchParams(location.search);
  const preP = Number(sp.get('p') || '');
  if (Number.isFinite(preP) && preP > 1) state.page = Math.floor(preP);
  for (const f of filters) {
    const v = sp.get(f.key);
    if (v) state.filters[f.key] = v;
  }
  const preQ = sp.get('q');
  if (preQ) state.q = preQ;

  const kwInput = root.querySelector<HTMLInputElement>('[data-kw]');
  if (kwInput && state.q) kwInput.value = state.q;

  /** URL 只写非默认值：干净地址就是第 1 页无筛选 */
  function syncUrl(): void {
    const p = new URLSearchParams();
    if (state.page > 1) p.set('p', String(state.page));
    for (const f of filters) if (state.filters[f.key]) p.set(f.key, state.filters[f.key]);
    if (state.q) p.set('q', state.q);
    const qs = p.toString();
    history.replaceState(null, '', location.pathname + (qs ? `?${qs}` : ''));
  }

  function setStatus(text: string): void {
    rangeEl.textContent = text;
  }

  function showEmpty(msg: string): void {
    emptyEl.innerHTML = `<b>没有结果</b>${esc(msg)}`;
    emptyEl.hidden = false;
    tbody.innerHTML = '';
  }

  function showSkeleton(): void {
    emptyEl.hidden = true;
    tbody.innerHTML = Array.from(
      { length: SKELETON_ROWS },
      () => `<tr class="skrow"><td colspan="${columns.length}"><i class="skbar"></i></td></tr>`,
    ).join('');
  }

  function paintRows(rows: Record<string, unknown>[]): void {
    if (!rows.length) {
      tbody.innerHTML = '';
      return;
    }
    tbody.innerHTML = rows
      .map((row, i) => {
        const href = rowHref(row) || '';
        const cells = columns
          .map((c, ci) => {
            const raw = c.render
              ? c.render(row)
              : row[c.key] === null || row[c.key] === undefined || row[c.key] === ''
                ? '<span class="dim">—</span>'
                : esc(String(row[c.key]));
            const inner =
              ci === 0 && firstColLink && href ? `<a class="cellgo" href="${esc(href)}">${raw}</a>` : raw;
            return `<td class="${c.align === 'right' ? 'num' : ''}">${inner}</td>`;
          })
          .join('');
        // 行本身也可点（委托在 tbody 上）：点名字以外的空白同样能进详情
        return `<tr class="rowlink"${href ? ` data-href="${esc(href)}"` : ''} data-i="${i}">${cells}</tr>`;
      })
      .join('');
  }

  /** 换页 / 筛选后的重排淡入；骨架到真实行不加，免得和页面入场叠两层 */
  function flashRows(): void {
    tbody.classList.remove('swapped');
    void tbody.offsetWidth;
    tbody.classList.add('swapped');
  }

  function paintPager(offset: number, shown: number, total: number): void {
    const pages = Math.max(1, Math.ceil(total / pageSize));
    lastPages = pages;
    rangeEl.textContent = total
      ? `显示 ${offset + 1}–${offset + shown} / ${total} 条`
      : '共 0 条';
    pnEl.textContent = String(state.page);
    ptEl.textContent = String(pages);
    // 只有一页时不摆一排永远灰着的按钮（首页 / 末页另有导航含义，不用它省事）
    pgsEl.hidden = pages <= 1;
    const atFirst = state.page <= 1;
    const atLast = state.page >= pages;
    btn('first').disabled = atFirst;
    btn('prev').disabled = atFirst;
    btn('next').disabled = atLast;
    btn('last').disabled = atLast;
  }

  function btn(go: string): HTMLButtonElement {
    return pgsEl.querySelector<HTMLButtonElement>(`[data-go="${go}"]`)!;
  }

  // ── 取数入口 ───────────────────────────────────────────────────────
  async function render(): Promise<void> {
    const my = ++seq;
    if (!hasData) showSkeleton();
    setStatus('正在加载…');

    let rows: Record<string, unknown>[];
    try {
      const offset = (state.page - 1) * pageSize;
      rows = await source.page(offset, pageSize, {
        page: state.page,
        filters: { ...state.filters },
        q: state.q,
        keyword: state.keyword,
      });
    } catch {
      if (my !== seq) return;
      setStatus('');
      emptyEl.innerHTML = `<b>数据未能加载</b>检查网络后刷新重试。`;
      emptyEl.hidden = false;
      return;
    }
    if (my !== seq) return;

    const total = source.total();
    const pages = Math.max(1, Math.ceil(total / pageSize));
    // 深链的 p 超出范围（数据变少 / 筛选后变短）时收到末页，而不是白屏
    if (state.page > pages) {
      state.page = pages;
      void render();
      return;
    }

    hasData = true;
    flashRows();
    paintRows(rows);
    paintPager((state.page - 1) * pageSize, rows.length, total);
    if (total === 0) showEmpty(emptyText);
    syncUrl();
  }

  function goto(p: number): void {
    const next = Math.min(Math.max(1, p), lastPages);
    if (next === state.page) return;
    state.page = next;
    void render();
    card.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  // ── 交互 ───────────────────────────────────────────────────────────
  pgsEl.addEventListener('click', (e) => {
    const b = (e.target as HTMLElement).closest<HTMLButtonElement>('[data-go]');
    if (!b) return;
    const go = b.dataset.go;
    if (go === 'first') goto(1);
    else if (go === 'prev') goto(state.page - 1);
    else if (go === 'next') goto(state.page + 1);
    else if (go === 'last') goto(lastPages);
  });

  tbody.addEventListener('click', (e) => {
    const t = e.target as HTMLElement;
    // 单元格里的链接 / 按钮自己处理，行级跳转只在点空白时生效
    if (t.closest('a,button,input,select,label')) return;
    const tr = t.closest<HTMLElement>('tr[data-href]');
    if (!tr) return;
    const href = tr.dataset.href;
    if (href) location.href = href;
  });

  async function applyKeyword(): Promise<void> {
    if (!kwInput || !keyword) return;
    const my = ++kwSeq;
    const text = kwInput.value.trim();
    state.q = text;
    if (!text) {
      state.keyword = null;
    } else {
      setStatus('正在检索…');
      try {
        state.keyword = await keyword(text);
      } catch {
        state.keyword = new Set(); // 检索失败按「无命中」处理，至少不放出半截结果
      }
      if (my !== kwSeq) return;
    }
    state.page = 1; // 筛选 / 关键词变更一律回第 1 页
    void render();
  }

  if (kwInput) {
    kwInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        void applyKeyword();
      }
    });
    // 输入框清空（Esc / 点 ×）时立刻回到全量，不用再按一次搜索
    kwInput.addEventListener('search', () => {
      if (!kwInput.value.trim()) {
        state.q = '';
        state.keyword = null;
        state.page = 1;
        void render();
      }
    });
  }
  root.querySelector('[data-kwgo]')?.addEventListener('click', () => void applyKeyword());

  // 筛选项：选项懒加载（首次聚焦才去读数据），变更即回第 1 页
  for (const f of filters) {
    const sel = root.querySelector<HTMLSelectElement>(`[data-f="${f.key}"]`);
    if (!sel) continue;

    const restore = () => {
      const want = state.filters[f.key];
      if (want) sel.value = want;
    };

    const loadOptions = async (): Promise<void> => {
      if (sel.dataset.st === 'loading' || sel.dataset.st === 'ready') return;
      sel.dataset.st = 'loading';
      try {
        const items = await f.options();
        for (const it of items) {
          const o = document.createElement('option');
          o.value = it.v;
          o.textContent = it.t;
          sel.appendChild(o);
        }
        sel.dataset.st = 'ready';
      } catch {
        sel.dataset.st = ''; // 下次聚焦还能重试
      }
      // 深链的值可能比选项先到：选项就位后再对一次
      restore();
    };

    // pointerdown 比 focus 早一步，等于「按下就开始拉」，展开时通常已经有选项
    sel.addEventListener('pointerdown', () => void loadOptions());
    sel.addEventListener('focus', () => void loadOptions());
    sel.addEventListener('change', () => {
      state.filters[f.key] = sel.value;
      state.page = 1;
      void render();
    });

    // 深链带着筛选值时，页面一进来就去拉选项（不等用户点开）
    if (state.filters[f.key]) void loadOptions();
  }

  // 首屏：有关键词深链时先求交集再画，否则直接画第 1 页
  if (state.q && keyword) {
    void (async () => {
      setStatus('正在检索…');
      try {
        state.keyword = await keyword(state.q);
      } catch {
        state.keyword = new Set();
      }
      void render();
    })();
  } else {
    void render();
  }
}
