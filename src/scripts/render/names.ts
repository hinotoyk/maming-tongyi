/**
 * 名称栏（Names.astro 的运行期版本）。
 *
 * 为什么不用组件：详情页是「静态壳 + 运行期渲染」，数据到浏览器才拿到，
 * Astro 组件在客户端不执行。DOM 层级与 class 名必须与组件逐字一致，
 * 否则 global.css 里的 .names / .ncol / .nsep 全部失效。
 *
 * 与组件的一处差别：`.nsep` 只在第 2 栏起出现（组件里用 `i > 0` 判断），
 * 这里同样处理；class:list 里为 false 的项组件不输出，这里 filter 掉。
 */
import { esc } from '../../lib/format';

export type NameCol = {
  lbl: string;
  v: string;
  big?: boolean;
  empty?: boolean;
};

export function renderNames(cols: NameCol[]): string {
  const parts: string[] = [];
  cols.forEach((c, i) => {
    if (i > 0) parts.push('<span class="nsep">/</span>');
    // 顺序与 Names.astro 的 class:list 一致：ncol → ncol-big → ncol-empty
    const cls = ['ncol', c.big ? 'ncol-big' : '', c.empty ? 'ncol-empty' : ''].filter(Boolean).join(' ');
    parts.push(
      `<div class="${cls}">` +
        `<span class="ncol-lbl">${esc(c.lbl)}</span>` +
        `<span class="ncol-v">${esc(c.v)}</span>` +
        `</div>`,
    );
  });
  return `<div class="names">${parts.join('')}</div>`;
}
