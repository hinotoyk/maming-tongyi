/**
 * 简称行（Aliases.astro 的运行期版本）。
 *
 * 与组件同样的取舍：没有简称就**不输出整个块**（返回空串），
 * 因为 `.aliasline` 自带 margin-top，空块会在名称栏下面留一条空白。
 */
import { esc } from '../../lib/format';
import type { Names } from '../../lib/types';

export function renderAliases(names: Pick<Names, 'alias'>): string {
  const list = names.alias ?? [];
  if (list.length === 0) return '';
  const chips = list
    .map(
      (a) =>
        // 组件写的是 title={a.note || undefined}：note 为空时整条属性不输出
        `<span class="chip"${a.note ? ` title="${esc(a.note)}"` : ''}>${esc(a.text)}</span>`,
    )
    .join('');
  return `<div class="aliasline"><span class="aliasline-k">简称</span><div class="chips">${chips}</div></div>`;
}
