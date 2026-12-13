/**
 * 详情页三兄弟共用的运行期小工具。
 *
 * 只放「三个页面逐字相同」的东西：取 ?uid、改标题、占位档案、加载失败。
 * 每个页面自己的版式在各自的页面脚本里——三页的区块顺序差别很大，
 * 抽成一个通用渲染器只会变成一堆 if (kind === ...)。
 */
import { baseUrl } from './data-client';
import { bindNameCopy } from '../lib/copy';
import { esc, primaryName } from '../lib/format';
import type { Names } from '../lib/types';

/** `?uid=`：去空白；没有就是空串（占位档案要区分「缺 uid」与「查不到」） */
export function queryUid(): string {
  return (new URLSearchParams(location.search).get('uid') ?? '').trim();
}

/**
 * 标题：`主名（原名）· 马名通译`。
 * 原名缺失或与主名同字（人物/赛事常见）时不摆一对空括号。
 */
export function setDocTitle(names: Names | null | undefined): void {
  if (!names) return;
  const main = primaryName(names);
  const orig = names.original;
  document.title = orig && orig !== main ? `${main}（${orig}）· 马名通译` : `${main} · 马名通译`;
}

/**
 * 占位档案：未知 uid / 缺 uid 都走这里。
 *
 * 为什么不跳转、不返回 404：详情页是纯静态壳，HTTP 状态在构建时就定死了；
 * 运行期再「跳回列表」会让分享出去的链接变成一次静默重定向，用户看不到
 * 「你给的 uid 是什么」。占位档案把请求的 uid 原样摆出来，是可诊断的。
 */
export function renderPlaceholder(opts: { kindCn: string; listHref: string; uid: string }): string {
  const { kindCn, listHref, uid } = opts;
  const base = baseUrl();
  const tail = uid ? esc(uid) : '未指定';
  const body = uid
    ? `请求的 uid：<code>${esc(uid)}</code>`
    : '请求地址里没有 <code>uid</code> 参数。';
  return (
    `<div class="crumb">` +
    `<a href="${esc(base)}">名称档案</a><span>/</span>` +
    `<a href="${esc(listHref)}">${esc(kindCn)}</a><span>/</span>${tail}` +
    `</div>` +
    `<div class="sec">档案 · <span class="en">NOT FOUND</span></div>` +
    `<div class="empty">` +
    `<b>该条目尚未收录</b>` +
    `${body}` +
    `<div style="margin-top:6px">数据每日重导：这条可能刚下线，或链接里的 uid 拼写有误。</div>` +
    `<div style="margin-top:12px"><a class="btn btn-ghost" href="${esc(listHref)}">返回列表</a></div>` +
    `</div>`
  );
}

/**
 * 详情页顶部那颗「回列表」。固定在 #app 最前面、面包屑之上。
 *
 * 为什么是指向列表页的固定链接，而不是 history.back()：详情页是分享单元，
 * 深链打开时没有上一页，back() 会把人送到站外或原地不动。固定链接任何入口
 * 都对得上（侧栏菜单、搜索结果、外部分享），代价是丢掉列表页的筛选与页码——
 * 那两者都在列表页的 URL 上，用户回退浏览器历史仍然拿得回来。
 */
export function renderBack(href: string, label: string): string {
  return (
    `<a class="backlink" href="${esc(href)}">` +
    `<i class="backlink-ar" aria-hidden="true">←</i>${esc(label)}` +
    `</a>`
  );
}

/** 网络/解析失败（不是 404）：给刷新入口，不假装「条目不存在」 */export function renderLoadError(): string {
  return (
    `<div class="sec">档案 · <span class="en">ERROR</span></div>` +
    `<div class="empty"><b>数据未能加载</b>` +
    `检查网络后刷新重试；一直失败的话，可能是数据正在重导。` +
    `<div style="margin-top:12px"><a class="btn btn-ghost" href="${esc(location.href)}">刷新</a></div>` +
    `</div>`
  );
}

/**
 * 侧栏高亮切换：人物页的壳只能写死一个 nav（jockeys），
 * 数据到了才知道是骑师还是练马师，这里按角色挪一次 aria-current。
 */
export function setNav(key: 'horses' | 'races' | 'jockeys' | 'trainers'): void {
  const target = `${baseUrl()}${key}/`;
  document.querySelectorAll<HTMLAnchorElement>('.nav .nitem').forEach((a) => {
    if (a.getAttribute('href') === target) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
}

/**
 * 整块替换 #app 之后的入场：260ms 上浮淡入（`.view-in`，见 global.css）。
 *
 * 先 remove、强制回流、再 add —— 与 yunji profile 页同一套写法：只有真的
 * 「重新挂一次类」动画才会重播；少了这层，「占位档案 → 真档案」这类第二次
 * 替换在浏览器看来类没变，动画不会重跑。
 *
 * 为什么由脚本挂而不是直接写在 HTML 上：骨架在首屏就存在，若 #app 一开局
 * 就带 .view-in，用户看到的是骨架自己在淡入；数据到了再挂，才是「内容入场」。
 * 骨架那条 riseIn 已在 detail.css 里对 `#app:not(.view-in)` 关掉，不双动画叠加。
 *
 * 为什么「名字格点击复制」也挂在这里（2026-12-12）：三个详情页各写各的渲染，
 * 但**数据到齐之后必然走到 revealApp()**（成功/占位/加载失败三条路都调，见各页 mount），
 * 这是三兄弟唯一逐字相同的运行期交汇点。而且它是 document 级委托（front/lib/copy.ts
 * 里的 `bound` 幂等），挂一次就管后续所有 innerHTML 重绘——所以不要挪到三个页面脚本里
 * 各绑一遍，也别改成绑在具体格子上（重绘即失效）。绑定放在 `#app` 判断之前：
 * 万一壳缺了 #app，复制能力也不该跟着没了。
 */
export function revealApp(): void {
  bindNameCopy();
  const el = document.getElementById('app');
  if (!el) return;
  el.classList.remove('view-in');
  void el.offsetWidth;
  el.classList.add('view-in');
}
