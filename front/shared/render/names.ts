/**
 * 名称栏（Names.astro 的运行期版本）。
 *
 * 为什么不用组件：详情页是「静态壳 + 运行期渲染」，数据到浏览器才拿到，
 * Astro 组件在客户端不执行。DOM 层级与 class 名必须与组件逐字一致，
 * 否则 global.css 里的 .names / .ncol / .nsep 全部失效。
 *
 * 与组件的一处差别：`.nsep` 只在第 2 栏起出现（组件里用 `i > 0` 判断），
 * 这里同样处理；class:list 里为 false 的项组件不输出，这里 filter 掉。
 *
 * 点击复制（2026-12-12）：有真值的格多挂 `ncp` + `data-copy` + `role="button"`
 * + `tabindex="0"`，委托在 front/lib/copy.ts、由 shared/detail.ts 的 revealApp()
 * 绑一次；缺栏（值就是「—」）保持纯展示，不加任何可点击痕迹。
 * `data-copy` 里放 `esc()` 过的**原值**——不要改成读 `.ncol-v` 的 textContent，
 * 那里会临时多出「已复制」胶囊，第二次点就会把胶囊文字一起复制走。
 * `.ncol-lbl` / `.ncol-v` / `.nsep` 的 class 与顺序是三个详情页 + 两份骨架页共用的
 * 契约，除了 div 上多出的属性与 `ncp` 这一个类，其余一个字节都没动。
 */
import { esc } from '../../lib/format';

export type NameCol = {
  lbl: string;
  v: string;
  /** 已废弃：港译不再放大（2026-12-12），五栏同尺寸同色，没人再传 true，也不再映射到 class。 */
  big?: boolean;
  empty?: boolean;
};

export function renderNames(cols: NameCol[]): string {
  const parts: string[] = [];
  cols.forEach((c, i) => {
    if (i > 0) parts.push('<span class="nsep">/</span>');
    // 可复制 = 有真值：`empty` 标记的缺栏，值就是占位破折号，复制它没有意义
    const copyable = !c.empty && !!c.v && c.v !== '—';
    // 与 Names.astro 的 class:list 一致：只输出 ncol → ncol-empty → ncp
    const cls = ['ncol', c.empty ? 'ncol-empty' : '', copyable ? 'ncp' : ''].filter(Boolean).join(' ');
    // 属性只在可复制时出现；顺序固定，方便肉眼比对产物
    const attrs = copyable
      ? ` data-copy="${esc(c.v)}" title="点击复制" role="button" tabindex="0"`
      : '';
    parts.push(
      `<div class="${cls}"${attrs}>` +
        `<span class="ncol-lbl">${esc(c.lbl)}</span>` +
        `<span class="ncol-v">${esc(c.v)}</span>` +
        `</div>`,
    );
  });
  return `<div class="names">${parts.join('')}</div>`;
}
