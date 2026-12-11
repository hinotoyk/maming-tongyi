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

async function boot(): Promise<void> {
  if (!(await gate())) return;

  const panes: Record<Tab, HTMLElement> = {
    names: document.getElementById('pane-names') as HTMLElement,
    merge: document.getElementById('pane-merge') as HTMLElement,
  };
  const tabs = Array.from(document.querySelectorAll<HTMLButtonElement>('.tabs .tab'));
  /** 已经初始化过的 tab：没人看的 tab 不预加载（改名要 7 MB，复核要读候选文件） */
  const started = new Set<Tab>();

  function activate(tab: Tab) {
    for (const t of tabs) {
      const mine = t.dataset.tab === tab;
      t.setAttribute('aria-selected', String(mine));
    }
    for (const key of ['names', 'merge'] as Tab[]) panes[key].hidden = key !== tab;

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

  for (const t of tabs) {
    t.addEventListener('click', () => activate((t.dataset.tab as Tab) || 'names'));
  }

  // 首屏：?tab=merge 直接进复核，其余一律当改名（含 ?q=/?page= 这类旧深链）
  activate((new URLSearchParams(location.search).get('tab') as Tab) === 'merge' ? 'merge' : 'names');
}

void boot();
