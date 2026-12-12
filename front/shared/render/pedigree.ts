/**
 * 血统图（Pedigree.astro 的运行期版本）。
 *
 * 格位算法**原样**搬自组件：ROWS=32、cells()、split()。这不是可以重写的
 * 展示逻辑，而是「传统 5 代表」的几何——父系占上半（1–16 行）、母系占下半
 * （17–32 行），每代向下二分，5 代正好 1 行。改成「算百分比」之类会立刻
 * 出现 16.5 行这种被浏览器整条丢弃的 grid 值。
 *
 * 与组件的差别：
 *   1. 返回字符串而不是 JSX（Astro 组件不跑在浏览器里）；
 *   2. 所有文本走 esc()——原来的 JSX 由 Astro 自动转义，字符串模板没有这层保护；
 *   3. **不再画本体列**（2026-12-12，见 renderPedigree 的注释）。
 * 结构与 class 名逐字一致（.ped / .ped-hd / .ped-key / .km / .kf / .pgrid /
 * .pin / .pr1 / .pname / .pmeta / .pctry / .pyr / .pcell / .x），
 * 对应样式已进 global.css（组件作用域样式会随组件一起下架）。
 */
import { esc } from '../../lib/format';
import type { Pedigree, PedigreeNode } from '../../lib/types';

/** 总行数取 32：每代跨度 32 / 2^g 都是整数，写成 16.5 浏览器会整条丢掉 */
const ROWS = 32;

type Cell = { col: number; row: string; node: PedigreeNode | null; g: number };

function cells(ped: Pedigree, side: '父' | '母'): Cell[] {
  const offset = side === '母' ? ROWS / 2 : 0;
  const out: Cell[] = [];
  const rows = ped.tree?.[side] ?? [];
  for (let g = 1; g <= 5; g++) {
    const span = ROWS / 2 ** g;
    const row = rows[g - 1] ?? [];
    for (let i = 0; i < 2 ** (g - 1); i++) {
      const start = 1 + offset + i * span;
      out.push({ col: g, row: `${start} / ${start + span}`, node: row[i] ?? null, g });
    }
  }
  return out;
}

/** JBIS 的名字自带产地后缀（`Bois Roussel(FR)`），拆出来单独用浅一档的颜色画 */
function split(name: string): [string, string] {
  const m =
    /^(.*?)(\((?:JPN|USA|GB|IRE|FR|GER|ARG|CAN|AUS|NZ|BRZ|CHI|ITY|SAF|IND|KOR|UAE|TUR|SWE|DEN|NOR|POL|CZE|HUN|RUS|URU|PER|VEN|MEX|PUR|JAM|SIN|MAL|HK)\))$/.exec(
      name,
    );
  return m ? [m[1], m[2]] : [name, ''];
}

const sides: ('父' | '母')[] = ['父', '母'];

/**
 * 血统图（传统 5 代表，**不含本体列**）。
 *
 * 本体不画（2026-12-12 定）：标题那一行已经写着这匹马的名字，最左再摆一格 32 行高的
 * 自己，只是把同一行字放大一遍，还白占掉 1/6 的横向宽度。图从左往右就是 1–5 代，
 * 父系占上半（1–16 行）、母系占下半（17–32 行），每代向下二分。
 * 样式里 `.pgrid` 因此是 `repeat(5, 1fr)`；col = g（不再是 1 + g）。
 */
export function renderPedigree(ped: Pedigree): string {
  // 拍平：父系在上半、母系在下半，名字先拆成「本体 + 产地」，后面不再做分支
  const all = sides.flatMap((side) =>
    cells(ped, side).map((c) => {
      if (!c.node) return { ...c, nm: '', ctry: '' };
      const [nm, ctry] = split(c.node.n);
      return { ...c, nm, ctry };
    }),
  );

  const head: string[] = [];
  if (ped.fno) head.push(`<span><b>FNo</b> ${esc(ped.fno)}</span>`);
  if (ped.cross) head.push(`<span><b>クロス</b> ${esc(ped.cross)}</span>`);
  head.push('<span class="ped-key"><i class="km"></i>牡<i class="kf"></i>牝</span>');

  const grid = all
    .map(({ col, row, node, g, nm, ctry }) => {
      if (!node) return `<div class="pcell x" style="grid-column:${col};grid-row:${row}"></div>`;
      const title = [node.n, node.y ? `${node.y} 年生` : '', node.c].filter(Boolean).join(' · ');
      // 1–3 代带自身 JBIS id：四、五代替换马不在本站建条目，点开即 JBIS 原页
      const nameEl = node.id
        ? `<a class="pname" href="https://www.jbis.or.jp/horse/${esc(node.id)}/" target="_blank" rel="noopener">${esc(nm)}</a>`
        : `<span class="pname">${esc(nm)}</span>`;
      const meta = node.c
        ? `<div class="pmeta">${esc([node.y ?? '', node.c].filter(Boolean).join(' · '))}</div>`
        : '';
      return (
        `<div class="pcell ${node.s === '牝' ? 'f' : 'm'} g${g}" style="grid-column:${col};grid-row:${row}" title="${esc(title)}">` +
        `<div class="pin">` +
        `<div class="pr1">` +
        nameEl +
        (ctry ? `<span class="pctry">${esc(ctry)}</span>` : '') +
        // 有毛色时年份让给 .pmeta（一行放不下两行小字）；没有毛色才单独出 .pyr
        (!node.c && node.y ? `<span class="pyr">${esc(String(node.y))}</span>` : '') +
        `</div>` +
        meta +
        `</div></div>`
      );
    })
    .join('');

  return (
    `<div class="ped">` +
    `<div class="ped-hd">${head.join('')}</div>` +
    `<div class="pgrid">${grid}</div>` +
    `</div>`
  );
}
