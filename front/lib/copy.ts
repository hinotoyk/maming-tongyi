/**
 * 名称栏「点一下复制」——一个动作、两种输入（鼠标 / 键盘）。
 *
 * 为什么单独成模块而不是做成组件/类：需求只有「把 .ncp 上的 data-copy 写进剪贴板，
 * 在值槽尾巴挂一个 1.25 秒的胶囊」。名字格是运行期字符串拼出来的（shared/render/names.ts），
 * 每次整块重绘 #app，逐个格子绑事件必然绑到已经消失的节点上；所以这里只有
 * **一次 document 级委托**，重绘多少次都不用重新绑（`bound` 幂等）。
 *
 * 与兄弟站 yunji 的 yj-cp 同一套交互（profile.html §158）：值槽尾部浮「已复制」，
 * 空值不复制。区别是那边取 `.yj-cp-v` 的 textContent，这里取 `dataset.copy`——
 * 因为 textContent 里还挂着自己刚插进去的「已复制」胶囊，取它等于把那几个字也复制了。
 */

const OK_TEXT = '已复制';
const FAIL_TEXT = '复制失败';
/** 胶囊存活时间（与 yunji 的 1250ms 一致，长短刚好够瞥一眼又不挡阅读） */
const HOLD_MS = 1250;

function legacyCopy(text: string): boolean {
  // 兜底：非安全上下文（http / 老 WebView）里 navigator.clipboard 直接不存在
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.cssText = 'position:fixed;top:0;left:-9999px;opacity:0';
  try {
    document.body.appendChild(ta);
    ta.select();
    ta.setSelectionRange(0, text.length);
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    ta.remove();
  }
}

/**
 * 写剪贴板：优先异步 Clipboard API，失败（权限被拒 / 非安全上下文）退 execCommand。
 * 永远 resolve 成 boolean，不抛——调用方只需要知道「挂不挂胶囊」。
 */
export function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    try {
      return navigator.clipboard.writeText(text).then(
        () => true,
        () => legacyCopy(text),
      );
    } catch {
      // 个别环境（iframe / 已被回收的权限）在调用时就同步抛，不能漏到调用方
      return Promise.resolve(legacyCopy(text));
    }
  }
  return Promise.resolve(legacyCopy(text));
}

/** 在值槽尾部挂一枚临时胶囊；同一格重复点时先撤旧的，否则会叠出好几个 */
function flash(cell: HTMLElement, text: string): void {
  const slot = cell.querySelector<HTMLElement>('.ncol-v');
  if (!slot) return;
  slot.querySelectorAll('.ncp-ok').forEach((n) => n.remove());
  const tag = document.createElement('span');
  tag.className = 'ncp-ok';
  tag.textContent = text;
  slot.appendChild(tag);
  window.setTimeout(() => tag.remove(), HOLD_MS);
}

/** click 与 keydown 共用的那一条路径：认定格子 → 取原值 → 写剪贴板 → 挂胶囊 */
function activate(target: EventTarget | null): void {
  const el = target instanceof Element ? target : null;
  if (!el) return;
  // 名称格里目前没有链接，但将来挂了（比如外部档案直达）也不该由复制抢走点击
  if (el.closest('a')) return;
  const cell = el.closest<HTMLElement>('.ncp');
  if (!cell) return;
  const text = cell.dataset.copy ?? '';
  if (!text || text === '—') return;
  void copyText(text).then((ok) => flash(cell, ok ? OK_TEXT : FAIL_TEXT));
}

let bound = false;

/**
 * 一次性委托：click 负责鼠标，keydown 负责 `role="button"` + `tabindex="0"` 的那条键盘路径
 * （div 不会自己把 Enter / Space 变成 click，必须自己接，接完还要 preventDefault——
 * 否则 Space 会把页面往下滚，Enter 在表单里会提交）。
 */
export function bindNameCopy(): void {
  if (bound) return;
  bound = true;

  document.addEventListener('click', (e) => {
    activate(e.target);
  });

  document.addEventListener('keydown', (e) => {
    if (e.repeat) return; // 按住不放不要连续写剪贴板
    if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return;
    const el = e.target;
    if (!(el instanceof HTMLElement) || !el.classList.contains('ncp')) return;
    e.preventDefault();
    activate(el);
  });
}
