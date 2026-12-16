/**
 * 人物详情页入口 —— 从 src/pages/person/index.astro 的 <script> 原样迁出，只改了模块前缀：
 *   ../scripts/* → ../shared/*
 *   ../lib/*    → ../lib/*（同级不动）
 */
import { baseUrl, loadEntity } from '../shared/data-client';
import { esc, nameCols, primaryName } from '../lib/format';
import { queryUid, renderBack, renderLoadError, renderPlaceholder, revealApp, setDocTitle, setNav } from '../shared/detail';
import { renderAliases } from '../shared/render/aliases';
import { renderInfo } from '../shared/render/info';
import { renderNames } from '../shared/render/names';
import type { PersonView } from '../shared/render/types';

const root = document.getElementById('app');
const base = baseUrl();
const listHref = `${base}jockeys/`;

/** 每页 20 条：窄屏卡片化后一页就是十几屏，再长翻页条反而够不着 */
const PAGE = 20;
/** 不超过一页时不摆翻页条（= 页面条数 ≤ 1） */
const PAGER_MIN = PAGE;

let person: PersonView | null = null;
let page = 1;

function pageCount(n: number): number {
  return Math.max(1, Math.ceil(n / PAGE));
}

/** 关联马匹表的行（当前页）：番号用全表序号，翻页后不归零 */
function horseRows(): string {
  if (!person) return '';
  const from = (page - 1) * PAGE;
  return person.horses
    .slice(from, from + PAGE)
    .map((uid, i) => {
      const name = person?.horse_names?.[from + i] ?? null;
      // 窄屏卡片（.mbcards）里：马名当标题（td.mb-title），序号留作标题下的
      // 一档弱值（data-label 取表头「#」），一张卡两行读完，不横滚。
      return (
        `<tr>` +
        `<td class="num" data-label="#" style="width:56px;color:var(--color-muted-foreground)">${from + i + 1}</td>` +
        `<td class="mb-title" data-label="马名"><a href="${base}horse/?uid=${encodeURIComponent(uid)}">${esc(name || uid)}</a></td>` +
        `</tr>`
      );
    })
    .join('');
}

function pagerHtml(): string {
  if (!person) return '';
  const total = person.horses.length;
  if (total <= PAGER_MIN) return '';
  const pages = pageCount(total);
  const from = (page - 1) * PAGE + 1;
  const to = Math.min(total, page * PAGE);
  const dis = (on: boolean) => (on ? ' disabled' : '');
  return (
    `<div class="pager">` +
    `<span class="listrange">显示 ${from}–${to} / ${total} 匹</span>` +
    `<span class="pgs">` +
    `<button class="pg" data-go="first"${dis(page <= 1)}>首页</button>` +
    `<button class="pg" data-go="prev"${dis(page <= 1)}>上一页</button>` +
    `<span class="pgn">第 <b>${page}</b> / <b>${pages}</b> 页</span>` +
    `<button class="pg" data-go="next"${dis(page >= pages)}>下一页</button>` +
    `<button class="pg" data-go="last"${dis(page >= pages)}>末页</button>` +
    `</span></div>`
  );
}

/** 只换表格与分页条，不动其它区块（免得整页重排） */
function paintTable(): void {
  if (!root || !person) return;
  const tb = root.querySelector<HTMLElement>('[data-hrows]');
  if (tb) tb.innerHTML = horseRows();
  const pg = root.querySelector<HTMLElement>('[data-hpager]');
  if (pg) pg.innerHTML = pagerHtml();
}

/** 翻页只改 p 参数：uid 是要保留的，否则刷新就落到占位档案上 */
function syncUrl(): void {
  const p = new URLSearchParams(location.search);
  if (page > 1) p.set('p', String(page));
  else p.delete('p');
  const qs = p.toString();
  history.replaceState(null, '', location.pathname + (qs ? `?${qs}` : ''));
}

function goto(next: number): void {
  if (!person) return;
  const pages = pageCount(person.horses.length);
  const clamped = Math.min(Math.max(1, next), pages);
  if (clamped === page) return;
  page = clamped;
  paintTable();
  syncUrl();
}

function renderPerson(p: PersonView): string {
  const cols = nameCols(p.names);
  const main = primaryName(p.names);
  const total = p.horses.length;
  const pages = pageCount(total);
  const paginated = total > PAGER_MIN;
  // 初始页码来自 ?p=（越界收口到末页），与列表页的深链规则一致
  const want = Number(new URLSearchParams(location.search).get('p') || '1');
  page = Number.isFinite(want) && want >= 1 ? Math.min(Math.floor(want), pages) : 1;

  // 归一并进来的旧写法 + 日文名（片假名/日文汉字）：只陈列，不当主名，不进分级
  const variants = (p.names.variants ?? []).filter(
    (v) => v.field === 'en' || v.field === 'hk' || v.field === 'ja',
  );
  // 同名跨角色（既骑且练）：两条档案互链，不合并。api 里不给名字，用「同人另一身份」当链接文案。
  const others = p.counterpart ?? [];

  const facts = [
    { k: '身份', v: esc(p.role_cn), r: p.role === 'jockey' ? 'Jockey' : 'Trainer' },
    { k: '国籍', v: esc(p.nationality_cn || '—'), r: p.nationality ? esc(p.nationality) : '' },
    { k: '关联马匹', v: `${total} 匹` },
  ];

  const variantBlock =
    variants.length > 0
      ? `<div class="aliasline"><span class="aliasline-k">其他写法</span><div class="chips">` +
        variants.map((v) => `<span class="chip">${esc(v.value)}</span>`).join('') +
        `</div></div>`
      : '';

  const otherBlock =
    others.length > 0
      ? `<p class="srcnote">` +
        others
          .map((uid) => `<a href="${base}person/?uid=${encodeURIComponent(uid)}">同人另一身份 →</a>`)
          .join(' · ') +
        `</p>`
      : '';

  // 回列表：骑手回 /jockeys/，练马师回 /trainers/（同一份档案，两个入口）
  const backHref = `${base}${p.role === 'trainer' ? 'trainers/' : 'jockeys/'}`;

  return (
    renderBack(backHref, `返回${p.role_cn}`) +
    `<div class="crumb">` +
    `<a href="${esc(base)}">名称档案</a><span>/</span>` +
    `<a href="${esc(base)}${p.role === 'trainer' ? 'trainers/' : 'jockeys/'}">${esc(p.role_cn)}</a>` +
    `<span>/</span>${esc(main)}` +
    `</div>` +
    `<div class="sec">名称 · <span class="en">NAMES</span>` +
    `<span class="sec-right"><span class="lv lv-or">${esc(p.role_cn)}</span></span></div>` +
    renderNames(cols) +
    renderAliases(p.names) +
    variantBlock +
    otherBlock +
    `<div class="sec">档案 · <span class="en">PROFILE</span></div>` +
    renderInfo(facts) +
    `<div class="sec">关联马匹 · <span class="en">HORSES</span>` +
    `<span class="sec-right">${total} 匹${paginated ? ` · 每页 ${PAGE} 条` : ''}</span></div>` +
    `<div class="card mbcards"><table>` +
    `<thead><tr><th style="width:56px" class="num">#</th><th>马名</th></tr></thead>` +
    `<tbody data-hrows>${horseRows() || '<tr><td colspan="2" class="mb-full nores">暂无关联马匹。</td></tr>'}</tbody>` +
    `</table></div>` +
    `<div data-hpager>${pagerHtml()}</div>` +
    `<div class="sec">参与赛事 · <span class="en">RACES</span></div>` +
    `<div class="srcnote">` +
    `<a href="${esc(base)}races/?q=${encodeURIComponent(main)}">在赛事列表中检索「${esc(main)}」→</a>` +
    `</div>`
  );
}

async function mount(uid: string): Promise<void> {
  if (!root) return;
  let p: PersonView | null;
  try {
    p = await loadEntity<PersonView>('person', uid);
  } catch {
    root.innerHTML = renderLoadError();
    revealApp();
    return;
  }
  if (!p) {
    root.innerHTML = renderPlaceholder({ kindCn: '人物', listHref, uid });
    revealApp();
    return;
  }
  person = p;
  root.innerHTML = renderPerson(p);
  revealApp();
  setDocTitle(p.names);
  // 壳里写死 jockeys：练马师要挪到 trainers，否则侧栏一直亮着骑手
  setNav(p.role === 'trainer' ? 'trainers' : 'jockeys');
}

// 翻页按钮：委托在 #app 上，表格重绘后依然有效
root?.addEventListener('click', (e) => {
  const b = (e.target as HTMLElement).closest<HTMLButtonElement>('[data-go]');
  if (!b || !person) return;
  const go = b.dataset.go;
  const pages = pageCount(person.horses.length);
  if (go === 'first') goto(1);
  else if (go === 'prev') goto(page - 1);
  else if (go === 'next') goto(page + 1);
  else if (go === 'last') goto(pages);
});

const uid = queryUid();
if (!uid) {
  if (root) {
    root.innerHTML = renderPlaceholder({ kindCn: '人物', listHref, uid });
    revealApp();
  }
} else {
  void mount(uid);
}
