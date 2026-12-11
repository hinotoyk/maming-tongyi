/**
 * 名称 / 日期 / 检索键的纯函数。
 *
 * 从 data.ts 里搬出来，是因为这些函数页面**运行期**也要用（字符串模板拼 DOM），
 * 而 data.ts 会把整份数据打进包里。这里只依赖 types.ts，没有任何副作用。
 *
 * 与 pipeline/common.py 的对应关系写在每个函数头上——两处规则分叉，
 * 就会出现「索引里叫 A、详情页叫 B」或「搜得到却点不到」。
 */
import type { Names } from './types';

/** 主名：优先港译，其次原文，再次英文。索引的 `name` 列就是它算出来的。 */
export function primaryName(n: Names): string {
  return n.hk || n.original || n.en || '—';
}

/**
 * 名称栏 → 名称表格的六列。两处「同形转灰」：英文与原文相同、简体与港译相同
 * （只是字形没变，不算新信息）。
 *
 * 与 data.ts:nameCols 原样一致——页面渲染六栏要用。
 */
export function nameCols(n: Names) {
  const enDup = !!n.original && n.original === n.en;
  const scDup = !!n.hk && n.hk === n.sc;
  return [
    { lbl: '原文', v: n.original || '—', empty: !n.original },
    { lbl: '英文', v: n.en || '—', empty: !n.en || enDup },
    { lbl: '港译', v: n.hk || '—', big: true, empty: !n.hk },
    { lbl: '简体', v: n.sc || '—', empty: !n.sc || scDup },
    { lbl: '自译', v: n.own || '—', empty: !n.own },
  ];
}

/** 日期显示：2026-11-20 → 2026.11.20（同 data.ts） */
export function fmtDate(date: string | null): string {
  return date ? date.replaceAll('-', '.') : '—';
}

/**
 * 撇号族的**全部**成员（与 pipeline/common.py 的 _APOSTROPHES 一致）。
 * 只覆盖 `’` 一种是不够的：抓来的公告里混着 `‘` `′` `` ` `` `´`，漏一个就多一套检索键。
 */
const APOSTROPHES = /[\u2018\u2019\u201a\u201b\u2032\u02bc\u02b9`\u00b4]/g;

/**
 * 检索归一键，必须与 pipeline/common.py:norm_key 等价：
 *   NFKC → 撇号统一成 `'` → 全角空格/不换行空格转普通空格 → 小写 → 去掉所有空白。
 *
 * **不做**繁简转换：search/all.json 的键已由管线侧 norm_variants 展开过繁简两套，
 * 前端再转一次只会把 `O'Brien` 的撇号转成怪符号（管线踩过这个坑）。
 */
export function normKey(s: string | null | undefined): string {
  if (!s) return '';
  return s
    .normalize('NFKC')
    .replace(APOSTROPHES, "'")
    .replace(/[\u00a0\u3000]/g, ' ')
    .toLowerCase()
    .replace(/\s+/g, '');
}

const ESC_MAP: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

/** HTML 转义：页面用字符串模板拼 DOM 时统一走它（属性值同样要用）。 */
export function esc(s: string | null | undefined): string {
  return (s ?? '').replace(/[&<>"']/g, (c) => ESC_MAP[c]);
}
