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

async function boot(): Promise<void> {
  if (!(await gate())) return;

  const panes: Record<Tab, HTMLElement> = {
    names: document.getElementById('pane-names') as HTMLElement,
    merge: document.getElementById('pane-merge') as HTMLElement,
  };
  const tabs = Array.from(document.querySelectorAll<HTMLButtonElement>('.tabs .tab'));
  /** 已经初始化过的 tab：没人看的 tab 不预加载（改名要 7 MB，复核要读候选文件） */
  const started = new Set<Tab>();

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
