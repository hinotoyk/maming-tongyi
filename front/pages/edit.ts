/**
 * 编辑台入口（两 tab：批量改名 / 归一复核）。
 *
 * 与 Astro 版的唯一差别：初始化前先过一道**门禁**——没有 PAT 或站点没配 repo 时，
 * 整页换成解锁卡片，下面的 tab 逻辑根本不会跑（也就不会去拉 7 MB 的编辑索引）。
 * 门禁与写回在 shared/edit-gate.ts（前台可见性 ≠ 安全边界，写权限由 PAT 兜）。
 */
import { initNames } from '../shared/edit-names';
import { initMerge } from '../shared/edit-merge';
import { gate } from '../shared/edit-gate';

type Tab = 'names' | 'merge';

const ORDER: Tab[] = ['names', 'merge'];

/* ── 窄屏卡片化的标记层（≤780px 由 styles/mobile.css 接管） ────────────────
 * 两个面板的行都是 shared/edit-names.ts / shared/edit-merge.ts 用 innerHTML 拼的，
 * 那边不认移动端。这里只在**渲染之后**补三样 mobile.css 认的东西：
 *   data-label（列名，卡片里显示成「列名 + 值」）、mb-title（卡片标题）、mb-full（通栏）。
 * 之所以放在页面入口而不是那两个模块：它们同时服务桌面重表，不该为窄屏分叉；
 * 也之所以不用 CSS 补：mb-title/mb-full 是标记契约，样式层已经写好了。
 * 观察器只盯 childList，改 class/dataset 不会自我触发。 */

/** 表头文字下放到每个 td：列数与文字都取自 thead，不在这里再抄一份八列名单 */
function labelCells(table: HTMLTableElement): void {
  const heads = Array.from(table.querySelectorAll('thead th')).map((th) => (th.textContent || '').trim());
  for (const tr of Array.from(table.querySelectorAll('tbody tr'))) {
    Array.from(tr.children).forEach((cell, i) => {
      const td = cell as HTMLTableCellElement;
      // colspan 的占位行（「正在加载编辑索引…」）没有对应列，跳过
      if (td.tagName !== 'TD' || td.colSpan > 1 || !heads[i]) return;
      td.dataset.label = heads[i];
    });
  }
}

/** 改名表：实体列当标题，三个可编辑格通栏（否则手机上 input 只剩半格宽） */
function decorateNames(): void {
  const table = document.querySelector<HTMLTableElement>('#pane-names table.edittbl');
  if (!table) return;
  labelCells(table);
  for (const td of Array.from(table.querySelectorAll<HTMLTableCellElement>('tbody td'))) {
    if (td.colSpan > 1) continue;
    if (td.querySelector('.tname')) td.classList.add('mb-title');
    if (td.querySelector('input.editin')) td.classList.add('mb-full');
  }
}

/** 复核卡片：.grp 本身就是一张卡，成员表在窄屏再摊成子卡 */
function decorateMerge(): void {
  for (const grp of Array.from(document.querySelectorAll<HTMLElement>('#mList .grp'))) {
    grp.classList.add('mbcards'); // mobile.css 的卡片规则只认 .mbcards 的后代
    const table = grp.querySelector<HTMLTableElement>('table.mem');
    if (!table) continue;
    labelCells(table);
    for (const td of Array.from(table.querySelectorAll<HTMLTableCellElement>('tbody td'))) {
      if (td.classList.contains('nm')) td.classList.add('mb-title'); // 拉丁写法
      if (td === td.parentElement?.lastElementChild) td.classList.add('mb-full'); // 示例赛事
    }
  }
}

/** 面板一旦重绘（翻页 / 筛选 / 判定）就重新标注；首帧也跑一次 */
function watch(target: HTMLElement | null, paint: () => void): void {
  if (!target) return;
  new MutationObserver(paint).observe(target, { childList: true, subtree: true });
  paint();
}

async function boot(): Promise<void> {
  if (!(await gate())) return;

  const panes: Record<Tab, HTMLElement> = {
    names: document.getElementById('pane-names') as HTMLElement,
    merge: document.getElementById('pane-merge') as HTMLElement,
  };
  const tabs = Array.from(document.querySelectorAll<HTMLButtonElement>('.tabs .tab'));
  /** 已经初始化过的 tab：没人看的 tab 不预加载（改名要 7 MB，复核要读候选文件） */
  const started = new Set<Tab>();

  // 卡片化标记：两个面板的行随时重绘，挂一次观察器即可
  watch(document.getElementById('nRows'), decorateNames);
  watch(document.getElementById('mList'), decorateMerge);

  function activate(tab: Tab, focus = false) {
    for (const t of tabs) {
      const mine = t.dataset.tab === tab;
      t.setAttribute('aria-selected', String(mine));
      // 漫游 tabindex：整组只占一个 Tab 停靠点，组内用左右方向键走
      t.tabIndex = mine ? 0 : -1;
      if (mine && focus) t.focus();
    }
    for (const key of ORDER) panes[key].hidden = key !== tab;

    // tab 切换：面板整块淡入一次（.view-in 定义在 global.css，260ms）。
    // 先摘后挂并强制回流，否则同一帧内重复切 tab 不会重启动画。
    const pane = panes[tab];
    pane.classList.remove('view-in');
    void pane.offsetWidth;
    pane.classList.add('view-in');

    if (!started.has(tab)) {
      started.add(tab);
      if (tab === 'names') initNames();
      else initMerge();
    }

    // 记进 URL：刷新后回到同一个 tab。用 replaceState 而不是 pushState——
    // 切 tab 是「同一页换个视角」，不该在浏览器历史里堆一堆条目，返回键仍直接离开编辑台。
    const p = new URLSearchParams(location.search);
    p.set('tab', tab);
    history.replaceState(null, '', location.pathname + '?' + p.toString());
  }

  const current = (): Tab | null => {
    const t = tabs.find((x) => x.getAttribute('aria-selected') === 'true');
    return (t?.dataset.tab as Tab) || null;
  };

  for (const t of tabs) {
    t.addEventListener('click', () => activate((t.dataset.tab as Tab) || 'names'));
  }

  // role=tab 的键盘约定：左右方向键在分区之间移动并立刻切换（Home / End 跳首尾）。
  // 只挂在本页 tablist 上，不污染别处。
  document.getElementById('tabs')?.addEventListener('keydown', (e) => {
    const key = e.key;
    if (key !== 'ArrowLeft' && key !== 'ArrowRight' && key !== 'Home' && key !== 'End') return;
    const now = current();
    if (!now) return;
    const i = ORDER.indexOf(now);
    const step = key === 'ArrowRight' ? 1 : -1;
    const next: Tab =
      key === 'Home'
        ? ORDER[0]
        : key === 'End'
          ? ORDER[ORDER.length - 1]
          : ORDER[(i + step + ORDER.length) % ORDER.length];
    e.preventDefault();
    if (next !== now) activate(next, true);
  });

  // 首屏：?tab=merge 直接进复核，其余一律当改名（含 ?q=/?page= 这类旧深链）
  activate((new URLSearchParams(location.search).get('tab') as Tab) === 'merge' ? 'merge' : 'names');
}

void boot();
