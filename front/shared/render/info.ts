/**
 * 档案行（Info.astro 的运行期版本）。
 *
 * `v` / `r` 按原组件的契约**允许内联 HTML**（`set:html`）：页面上要挂
 * 徽章（.sex / .lv / .grade）、外链（JBIS / 存档）和链接。所以这两个字段
 * 不在这里转义——**调用方负责**把用户数据 esc 后再拼进 HTML。
 * 只有 `k`（行名，来自页面常量）在这里转义。
 */
import { esc } from '../../lib/format';
export type InfoRow = {
  k: string;
  /** 允许内联 HTML，用于挂链接与徽章 */
  v: string;
  r?: string;
};

export function renderInfo(rows: InfoRow[]): string {
  const body = rows
    .map(
      (r) =>
        `<div class="frow">` +
        `<span class="frow-k">${esc(r.k)}</span>` +
        `<span class="frow-v">${r.v}</span>` +
        (r.r ? `<span class="frow-r">${r.r}</span>` : '') +
        `</div>`,
    )
    .join('');
  return `<div class="info">${body}</div>`;
}
