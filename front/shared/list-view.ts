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
 *
 * 版式（吸顶表头 / 筛选条 / 分页条 / 空态）在 styles/list.css：只有四个列表页
 * 引它，首页也走 mountList 却不引 —— 所以这里的结构必须能被 global.css 单独撑住。
 */
import { esc } from '../lib/format';

export type Column = {
  key: string;
  label: string;
  width?: string;
  align?: 'left' | 'right';
  /** 单元格 HTML（**必须**自己 esc）；缺省按列名取原始值 */
  render?: (row: Record<string, unknown>) => string;
  /** 窄屏卡片里当标题：不带列名、通栏、排版到最前（见 styles/mobile.css） */
  mbTitle?: boolean;
  /** 窄屏卡片里通栏（长文本 / 链接列表） */
  mbFull?: boolean;
  /** 窄屏卡片里不占格：值已经在标题或别的格子里说清了。可传谓词——同一列逐行决定
   *  （例如英文名与原名逐字同值的行是多数，同值就藏、不同值才露）。 */
  mbHide?: boolean | ((row: Record<string, unknown>) => boolean);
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
  /** 选项懒加载：首次展开下拉时才执行（马匹的地区要读 30 个桶） */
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
  /** 是否渲染翻页条：首页的「最近赛事」只放一屏，翻页条在那里是噪音 */
  withPager?: boolean;
};

const SKELETON_ROWS = 12;

/** 首列的行内链接：整格可点，且是真正的 <a>（键盘 / 新标签页都正常） */
const firstColLink = true;

export function mountList(opts: ListOpts): void {
  const {
    root,
    columns,
    source,
    // 每页条数：一页 20 —— 窄屏卡片化后 200 条一页是几十屏的滚动，
    // 且翻页条在手机上要每页都能点到。桌面同样 20：一页的长度是一致的。
    pageSize = 20,
    filters = [],
    keyword,
    rowHref,
    placeholder = '按名称检索（原文 / 港译 / 简体）',
    // 空态：陈述事实 + 给出下一步动作，不道歉、不说「抱歉」
    emptyText = '没有匹配的记录 · 清空筛选或换个关键词试试',
    withPager = true,
  } = opts;

  const hasBar = filters.length > 0 || !!keyword;

  // 筛选条：关键词框在前，筛选项在后；两者在 .searchrow / .filterbar 里共用一条基线。
  // role="search" 而不是 <form>：回车由输入框自己处理，不需要提交 / 重置的隐式语义。
  const bar = hasBar
    ? `<div class="searchrow listbar filterbar" role="search" aria-label="筛选与检索">` +
      (keyword
        ? `<div class="sbox"><input type="search" data-kw autocomplete="off" placeholder="${esc(
            placeholder,
          )}" aria-label="按名称检索" /><button type="button" data-kwgo>搜索</button></div>`
        : '') +
      filters
        .map(
          (f) =>
            // 自绘 listbox：原生 <select> 的弹出菜单由系统画，字体 / 高亮 / 宽度都跳出
            // 按钮那一套视觉。展开态与闭合态共用这里的一套 DOM（见 styles/list.css）。
            // 按钮与菜单外面那层 .flt-sel 是菜单的定位基准 —— 没有它，绝对定位就会
            // 相对整条 .flt（左端还带着「地区」这个标签）来计算，菜单会横到标签底下去。
            `<div class="flt" data-f="${esc(f.key)}">` +
            `<span class="flt-k" id="flt-k-${esc(f.key)}">${esc(f.label)}</span>` +
            `<div class="flt-sel">` +
            `<button type="button" class="flt-btn" data-fbtn aria-haspopup="listbox" aria-expanded="false"` +
            ` aria-labelledby="flt-k-${esc(f.key)} flt-cur-${esc(f.key)}">` +
            `<span class="flt-cur" data-fcur id="flt-cur-${esc(f.key)}">全部</span>` +
            `<i class="flt-ar" aria-hidden="true"></i></button>` +
            `<div class="flt-menu" role="listbox" data-fmenu aria-label="${esc(f.label)}" hidden>` +
            `<button type="button" class="flt-opt" role="option" data-v="" aria-selected="true">全部</button>` +
            `</div></div></div>`,
        )
        .join('') +
      `</div>`
    : '';

  const thead =
    `<tr>` +
    columns
      .map(
        (c) =>
          `<th scope="col" class="${c.align === 'right' ? 'num' : ''}"${
            c.width ? ` style="width:${esc(c.width)}"` : ''
          }>${esc(c.label)}</th>`,
      )
      .join('') +
    `</tr>`;

  root.innerHTML =
    bar +
    // listcard = 桌面宽表；mbcards = 窄屏卡片化的开关（styles/mobile.css 只认这个 class）
    `<div class="card listcard mbcards"><table class="listtbl"><thead>${thead}</thead><tbody data-rows></tbody></table></div>` +
    `<div class="empty listempty" hidden></div>` +
    `<div class="pager"><span class="listrange" aria-live="polite"></span>` +
    `<span class="pgs" role="group" aria-label="翻页">` +
    `<button class="pg" type="button" data-go="first">首页</button>` +
    `<button class="pg" type="button" data-go="prev">上一页</button>` +
    `<span class="pgn">第 <b data-pn>1</b> / <b data-pt>1</b> 页</span>` +
    `<button class="pg" type="button" data-go="next">下一页</button>` +
    `<button class="pg" type="button" data-go="last">末页</button>` +
    `</span></div>`;

  const tbody = root.querySelector<HTMLElement>('[data-rows]')!;
  const emptyEl = root.querySelector<HTMLElement>('.listempty')!;
  const rangeEl = root.querySelector<HTMLElement>('.listrange')!;
  const pgsEl = root.querySelector<HTMLElement>('.pgs')!;
  const pnEl = root.querySelector<HTMLElement>('[data-pn]')!;
  const ptEl = root.querySelector<HTMLElement>('[data-pt]')!;
  const card = root.querySelector<HTMLElement>('.listcard')!;
  const pagerEl = root.querySelector<HTMLElement>('.pager')!;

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
  let firstPaint = true; // 首屏不谈入（页面入场已经编排过一次）

  const fmtNum = (n: number) => n.toLocaleString('zh-CN');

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
    // 纯文本而非模板：空态文案是界面口吻的整句，没有富文本，也免得别处传进来的
    // 文案被当成 HTML（emptyText 是调用方可改的字段）。
    emptyEl.textContent = msg;
    emptyEl.hidden = false;
    tbody.innerHTML = '';
    card.hidden = true; // 空表不摆一个只剩表头的卡片
  }

  function showSkeleton(): void {
    emptyEl.hidden = true;
    card.hidden = false;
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
            // data-label：窄屏卡片上的字段名（桌面表里被 display:none 的 thead 替掉了）
            const hide =
              typeof c.mbHide === 'function' ? c.mbHide(row) : (c.mbHide as boolean | undefined);
            const cls = [
              c.align === 'right' ? 'num' : '',
              c.mbTitle || (ci === 0 && !columns.some((x) => x.mbTitle)) ? 'mb-title' : '',
              c.mbFull ? 'mb-full' : '',
              hide ? 'mb-hide' : '',
            ]
              .filter(Boolean)
              .join(' ');
            return `<td class="${cls}" data-label="${esc(c.label)}">${inner}</td>`;
          })
          .join('');
        // 行本身也可点（委托在 tbody 上）：点名字以外的空白同样能进详情
        return `<tr class="rowlink"${href ? ` data-href="${esc(href)}"` : ''} data-i="${i}">${cells}</tr>`;
      })
      .join('');
  }

  /** 换页 / 筛选后整块淡入一次（.view-in，260ms）。
   *  刻意不给每行加动画：200 行各自一个动画，滚动时是成百上千个合成层。
   *  首屏也不加——.wrap > * 的页面入场已经编排过一次，叠两层会闪。 */
  function flashRows(): void {
    if (firstPaint) {
      firstPaint = false;
      return;
    }
    card.classList.remove('view-in');
    void card.offsetWidth; // 强制回流，否则移除 / 添加同一帧内不重启动画
    card.classList.add('view-in');
  }

  function paintPager(offset: number, shown: number, total: number): void {
    const pages = Math.max(1, Math.ceil(total / pageSize));
    lastPages = pages;
    // 区间 / 总数：千分位 + 等宽数字，翻页时整条不左右抖
    rangeEl.innerHTML = total
      ? `显示 <b>${fmtNum(offset + 1)}–${fmtNum(offset + shown)}</b> / ${fmtNum(total)} 条`
      : '共 0 条';
    pnEl.textContent = fmtNum(state.page);
    ptEl.textContent = fmtNum(pages);
    // 一条结果都没有时，空态已经说明了情况：不摆一条只剩「共 0 条」的空框
    pagerEl.hidden = !withPager || total === 0;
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
      card.hidden = true;
      showEmpty('数据未能加载 · 检查网络后刷新重试');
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
    else card.hidden = false;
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

  // 筛选项：自绘 listbox。
  //   · 选项仍然懒加载：首次**展开**才去读数据（原来靠 pointerdown/focus，现在没有原生
  //     下拉可等，改成开菜单时拉）；深链带值时页面一进来就拉，这条不变。
  //   · 一个页面只允许一个菜单开着：activeBox 记着当前那个，开新的先关旧的。
  //   · 外面点一下关、Esc 关并把焦点还给按钮 —— 原生 <select> 的这些行为要自己补。
  let activeBox: { box: HTMLElement; close: (focusBack?: boolean) => void } | null = null;

  for (const f of filters) {
    const box = root.querySelector<HTMLElement>(`.flt[data-f="${f.key}"]`);
    if (!box) continue;
    const btn = box.querySelector<HTMLButtonElement>('[data-fbtn]')!;
    const cur = box.querySelector<HTMLElement>('[data-fcur]')!;
    const menu = box.querySelector<HTMLElement>('[data-fmenu]')!;

    const opts = (): HTMLButtonElement[] =>
      Array.from(menu.querySelectorAll<HTMLButtonElement>('.flt-opt'));

    /** 把「当前选中」标到 aria-selected + 按钮文案上（值只认 data-v） */
    const paint = (hit: HTMLButtonElement | undefined): void => {
      for (const o of opts()) o.setAttribute('aria-selected', o === hit ? 'true' : 'false');
      if (hit) cur.textContent = hit.textContent || '全部';
    };

    /**
     * 深链还原：把 state 里的值映射回某一行。
     * 深链的值可能比选项先到（选项还在路上），所以选项就位后必须再对一次；
     * 值不在列表里（数据变过）就退回「全部」，而不是留一个空按钮。
     */
    const restore = (): void => {
      const want = state.filters[f.key] || '';
      const list = opts();
      if (!list.length) return;
      paint(list.find((o) => (o.dataset.v || '') === want) || list[0]);
    };

    const close = (focusBack = false): void => {
      if (menu.hidden) return;
      menu.hidden = true;
      btn.setAttribute('aria-expanded', 'false');
      if (activeBox?.box === box) activeBox = null;
      if (focusBack) btn.focus();
    };

    const loadOptions = async (): Promise<void> => {
      const st = menu.dataset.st;
      if (st === 'loading' || st === 'ready') return;
      // 重建菜单内容会删掉焦点所在的那个节点（按钮 / 「重试」行）：先记下焦点在不在
      // 这一组里，载入完成后据此决定要不要扶回来 —— Tab 走了就别抢回来。
      const hadFocus = box.contains(document.activeElement);
      menu.dataset.st = 'loading';
      menu.innerHTML = '<div class="flt-loading">载入中…</div>';
      try {
        const items = await f.options();
        menu.innerHTML =
          `<button type="button" class="flt-opt" role="option" data-v="" aria-selected="true">全部</button>` +
          items
            .map(
              (it) =>
                // title：菜单宽度是**定宽**（见 styles/list.css 的 --flt-w），极端长的选项
                // 会被省略号收掉，hover 时至少还能看到全文
                `<button type="button" class="flt-opt" role="option" data-v="${esc(
                  it.v,
                )}" aria-selected="false" title="${esc(it.t)}">${esc(it.t)}</button>`,
            )
            .join('');
        menu.dataset.st = 'ready';
      } catch {
        // 清掉状态：下次展开 / 点「重试」都还能再来一次（原来清 dataset.st 的语义）
        menu.dataset.st = '';
        menu.innerHTML =
          `<button type="button" class="flt-opt flt-retry" data-fretry>载入失败，重试</button>`;
      }
      // 选项就位后再对一次深链值（失败时 opts() 为空，restore 自己会退出）
      restore();
      // 菜单开着、焦点是自己弄丢的（掉回 body）→ 扶回选中项（失败时扶到「重试」那行）
      const active = document.activeElement;
      if (menu.hidden || !hadFocus || (active && active !== document.body)) return;
      const back =
        opts().find((o) => o.getAttribute('aria-selected') === 'true') ||
        menu.querySelector<HTMLButtonElement>('[data-fretry]');
      back?.focus();
    };

    /** 按序号聚焦某一项：首尾循环 */
    const focusAt = (i: number): void => {
      const list = opts();
      if (!list.length) return;
      list[(i + list.length) % list.length].focus();
    };

    const open = (): void => {
      if (!menu.hidden) return;
      if (activeBox && activeBox.box !== box) activeBox.close(); // 只留一个
      menu.hidden = false;
      btn.setAttribute('aria-expanded', 'true');
      activeBox = { box, close };
      void loadOptions(); // 首次展开才真去读数据；已就绪时是空转
    };

    // 选中即筛选：与原来的 change 事件逐条等价（回第 1 页 + 整块重画）
    const pick = (opt: HTMLButtonElement): void => {
      paint(opt);
      state.filters[f.key] = opt.dataset.v || '';
      state.page = 1;
      close(true); // 焦点回按钮，读屏接着念新的当前值
      void render();
    };

    btn.addEventListener('click', () => {
      if (menu.hidden) open();
      else close();
    });

    menu.addEventListener('click', (e) => {
      const t = e.target as HTMLElement;
      if (t.closest('[data-fretry]')) {
        void loadOptions(); // 失败后重试
        return;
      }
      const o = t.closest<HTMLButtonElement>('.flt-opt');
      if (o) pick(o);
    });

    // 键盘：方向键在选项间走（首尾循环），Home/End 到首尾，Enter/Space 选中
    menu.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        close(true);
        return;
      }
      if (e.key === 'Tab') {
        close(); // 焦点自然往下走
        return;
      }
      const list = opts();
      const i = list.indexOf(document.activeElement as HTMLButtonElement);
      if (i < 0) return; // 焦点不在某一项上（「载入中…」「重试」），别抢键
      switch (e.key) {
        case 'ArrowDown':
          e.preventDefault();
          focusAt(i + 1);
          break;
        case 'ArrowUp':
          e.preventDefault();
          focusAt(i - 1);
          break;
        case 'Home':
          e.preventDefault();
          focusAt(0);
          break;
        case 'End':
          e.preventDefault();
          focusAt(list.length - 1);
          break;
        case 'Enter':
        case ' ':
          e.preventDefault(); // 别让按钮自己再触发一次 click
          pick(list[i]);
          break;
      }
    });

    // 按钮上的方向键：开菜单并落在当前选中项（键盘用户的第一跳）
    btn.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        if (!menu.hidden) {
          e.preventDefault();
          close();
        }
        return;
      }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
        e.preventDefault();
        open();
        const list = opts();
        if (!list.length) return;
        if (e.key === 'Home') focusAt(0);
        else if (e.key === 'End') focusAt(list.length - 1);
        else {
          const si = list.findIndex((o) => o.getAttribute('aria-selected') === 'true');
          focusAt(si < 0 ? 0 : si);
        }
      }
    });

    // 焦点离开这一组（Tab 走 / 点到别处）就收起菜单。
    // 延后一帧再判断：菜单内容重建（载入完成 / 点「重试」）会让焦点短暂掉回 body，
    // 上面紧接着会把焦点扶回菜单里 —— 那种情况不该被当成「用户走了」。
    box.addEventListener('focusout', (e) => {
      const to = (e as FocusEvent).relatedTarget as Node | null;
      if (to && box.contains(to)) return;
      requestAnimationFrame(() => {
        if (menu.hidden || box.contains(document.activeElement)) return;
        close();
      });
    });

    // 深链带着筛选值时，页面一进来就去拉选项（不等用户点开）
    if (state.filters[f.key]) void loadOptions();
  }

  // 点菜单外的任何地方都收起（pointerdown 比 click 早，拖拽选择也不会漏）
  if (filters.length) {
    document.addEventListener(
      'pointerdown',
      (e) => {
        const a = activeBox;
        if (!a) return;
        const t = e.target as Node | null;
        if (t && a.box.contains(t)) return;
        a.close();
      },
      true,
    );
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
