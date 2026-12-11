/**
 * 编辑台 · 批量改名（`/edit/?tab=names`，默认 tab）
 *
 * 为什么单独一个模块：同一路由下现在还有「归一复核」一整套状态（自己的草稿 Map、
 * 自己的筛选），两套 900 行塞进一个 `<script>` 只会互相踩变量。这里只管改名，
 * 复核那套在 `edit-merge.ts`，两者唯一的共享物是 URL。
 *
 * 数据改为**运行期**取 `data/edit/names.json`（s5_export.py 生成）。
 * 行对象与旧 `search/rows.json` 的 items **逐字段同构**（k/uid/cn/f/o/e/h/s/w/a/c/cc/st/cls），
 * 所以下面的 `Row` 类型、筛选、分页、patch 口径一行都没改。
 * 写回方式不变：页面只生成 JSON 补丁，人工合并进 `data-src/name-overrides.json`。
 */
import { baseUrl } from './data-client';
import { putMerged } from './edit-gate';

/** 每页条数：与导出侧的 rows 顺序无关，纯前端切片。改这里不用改管线 */
const PAGE = 200;

type Row = {
  k: string; uid: string; cn: string; f: string;
  o: string | null; e: string | null; h: string | null; s: string | null; w: string | null;
  a: string[]; c: string; cc: string; st: string; cls: string;
};
type Draft = { hk: string; own: string; alias: string };

const esc = (s: string | null | undefined) =>
  (s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]!);
const norm = (s: string) => s.toLowerCase().replace(/\s+/g, '');

/** 简称：顿号 / 逗号 / 空格都当分隔符，规范化后再比较，避免「多敲一个空格」算改动 */
const aliasList = (raw: string) =>
  raw.split(/[、,，;；\s]+/).map((x) => x.trim()).filter(Boolean);

export function initNames(): void {
  // 元素 id 一律加 `n` 前缀：两个 tab 在同一个文档里，`q` / `seg` / `panel` 这类短 id
  // 重名会让 getElementById 拿到另一个 tab 的节点（这是合并两页最容易踩的坑）。
  const q = document.getElementById('nq') as HTMLInputElement;
  const onlyEmpty = document.getElementById('nOnlyEmpty') as HTMLInputElement;
  const seg = document.getElementById('nSeg')!;
  const tbody = document.getElementById('nRows') as HTMLTableSectionElement;
  const fromEl = document.getElementById('nFrom')!;
  const toEl = document.getElementById('nTo')!;
  const cntTotal = document.getElementById('nCntTotal')!;
  const pageN = document.getElementById('nPageN')!;
  const pageT = document.getElementById('nPageT')!;
  const pgFirst = document.getElementById('nPgFirst') as HTMLButtonElement;
  const pgPrev = document.getElementById('nPgPrev') as HTMLButtonElement;
  const pgNext = document.getElementById('nPgNext') as HTMLButtonElement;
  const pgLast = document.getElementById('nPgLast') as HTMLButtonElement;
  const dirtyN = document.getElementById('nDirtyN')!;
  const bar = document.getElementById('nBar')!;
  const panel = document.getElementById('nPanel') as HTMLDivElement;
  const patch = document.getElementById('nPatch')!;
  if (!q || !tbody || !seg) return;

  const BASE = baseUrl();
  const dataUrl = (p: string) => BASE + 'data/' + p.replace(/^\/+/, '');

  let kind = 'all';
  let page = 1;
  let allRows: Row[] | null = null;
  let rowsP: Promise<void> | null = null;
  /** 当前筛选下的全量结果，翻页只切它 */
  let view: Row[] = [];
  /** 并发保护：快速输入时只认最后一次渲染 */
  let seq = 0;

  /** 未保存的改动：uid → 当前输入值。翻页会重建 DOM，靠它把改动留在内存里 */
  const drafts = new Map<string, Draft>();
  /** 原值快照：算 patch 用，不受重绘影响 */
  const base = new Map<string, Draft>();

  const trs = () => Array.from(tbody.querySelectorAll<HTMLTableRowElement>('tr[data-uid]'));
  const field = (tr: HTMLTableRowElement, f: string) =>
    (tr.querySelector(`input[data-f="${f}"]`) as HTMLInputElement).value.trim();

  const orig = (tr: HTMLTableRowElement): Draft => ({
    hk: tr.dataset.hk || '',
    own: tr.dataset.own || '',
    alias: tr.dataset.alias || '',
  });

  const same = (a: Draft, b: Draft) =>
    a.hk === b.hk && a.own === b.own && aliasList(a.alias).join('|') === aliasList(b.alias).join('|');

  function refresh() {
    dirtyN.textContent = String(drafts.size);
    bar.classList.toggle('on', drafts.size > 0);
  }

  function rowHtml(r: Row) {
    // 详情页已改成查询串路由（/horse/?uid=xxx），再拼 `/{uid}/` 会 404；
    // uid 里有汉字（如 jra-2026-日本盃），必须 encodeURIComponent 后再拼
    const path =
      (r.k === 'person' ? 'person/' : r.k === 'race' ? 'race/' : 'horse/') +
      '?uid=' +
      encodeURIComponent(r.uid);
    const alias = r.a.join('、');
    const cc = r.cc ? `<span class="orig${r.cc === 'JPN' ? ' orig-jp' : ''}">${esc(r.cc)}</span>` : '';
    return (
      `<tr data-uid="${esc(r.uid)}" data-kind="${r.f}" data-cc="${esc(r.cc)}" data-hk="${esc(r.h)}" data-own="${esc(r.w)}" ` +
      `data-alias="${esc(alias)}">` +
      `<td class="kind">${esc(r.cn)}</td>` +
      `<td><div class="tname"><a class="tzh" href="${BASE}${path}">${esc(r.o || r.e || '—')}</a>` +
      (r.e && r.e !== r.o ? `<span class="ten">${esc(r.e)}</span>` : '') +
      `</div></td>` +
      `<td class="kind">${esc(r.c)}${cc}</td>` +
      `<td><input class="editin" data-f="hk" value="${esc(r.h)}" placeholder="未收录" aria-label="港译" /></td>` +
      `<td class="ro">${r.s ? esc(r.s) : '—'}</td>` + // 简体列：港译的派生结果，只读、不参与写回
      `<td><input class="editin" data-f="own" value="${esc(r.w)}" placeholder="待填" aria-label="自译" /></td>` +
      `<td><input class="editin" data-f="alias" value="${esc(alias)}" placeholder="未录入" aria-label="简称" /></td>` +
      `<td class="ro">${r.st === '已确定' ? '<span class="kk">已确定</span>' : `<span class="lv ${esc(r.cls)}">${esc(r.st)}</span>`}</td>` +
      `</tr>`
    );
  }

  function notice(text: string) {
    tbody.innerHTML = `<tr><td colspan="8" class="dim">${esc(text)}</td></tr>`;
  }

  /**
   * names.json 是交错序（五条队列按 3/2/1/1/1 轮转，导出侧 WEIGHTS），这里重排成
   * 「维护队列 → 其他」，与旧页 SSR 首屏同一顺序。分区是稳定的，所以每次重排结果一致。
   */
  function editOrder(rows: Row[]): Row[] {
    const ch: Row[] = [], oh: Row[] = [], race: Row[] = [], jockey: Row[] = [], trainer: Row[] = [];
    for (const r of rows) {
      if (r.k === 'horse') (r.st === '已确定' ? ch : oh).push(r);
      else if (r.k === 'race') race.push(r);
      else if (r.f === 'jockey') jockey.push(r);
      else trainer.push(r);
    }
    return [...ch, ...oh, ...race, ...jockey, ...trainer];
  }

  /** 三类计数直接由行算，不另存一份：manifest 的 counts 是另一条来源，两处对不上时以行为准 */
  function paintCounts(list: Row[]) {
    const n = (f: string) => list.filter((r) => r.f === f).length;
    const map: Record<string, number> = {
      all: list.length, horse: n('horse'), race: n('race'), jockey: n('jockey'), trainer: n('trainer'),
    };
    for (const b of Array.from(seg.querySelectorAll<HTMLButtonElement>('button[data-kind]'))) {
      const el = b.querySelector('b');
      if (el) el.textContent = String(map[b.dataset.kind || 'all'] ?? '—');
    }
  }

  function ensureRows(quiet = false): Promise<void> {
    if (allRows) return Promise.resolve();
    if (!rowsP) {
      if (!quiet) notice('正在加载编辑索引…（约 7 MB，只加载一次）');
      rowsP = fetch(dataUrl('edit/names.json'))
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then((d) => {
          allRows = editOrder((d.items || []) as Row[]);
          paintCounts(allRows);
        })
        .catch(() => {
          rowsP = null;
          notice('编辑索引加载失败，请刷新重试。');
          throw new Error('edit/names');
        });
    }
    return rowsP;
  }

  const qkey = (r: Row) => norm([r.o, r.e, r.h, r.s, r.w, r.c, r.cc, ...r.a].filter(Boolean).join(' '));

  /** 画一页，并把草稿回填进去（翻页不丢改动） */
  function paint(list: Row[]) {
    tbody.innerHTML = list.map(rowHtml).join('');
    for (const tr of trs()) {
      const d = drafts.get(tr.dataset.uid!);
      if (!d) continue;
      (tr.querySelector('input[data-f="hk"]') as HTMLInputElement).value = d.hk;
      (tr.querySelector('input[data-f="own"]') as HTMLInputElement).value = d.own;
      (tr.querySelector('input[data-f="alias"]') as HTMLInputElement).value = d.alias;
      tr.classList.add('dirty');
    }
    refresh();
  }

  /**
   * 只改自己这几个键：`tab` 归本模块声明，`mq/mk/mopen` 是复核 tab 的参数，
   * 切过去再切回来要能还原，所以不能整串重写。
   */
  function syncUrl() {
    const p = new URLSearchParams(location.search);
    p.set('tab', 'names');
    const text = q.value.trim();
    if (text) p.set('q', text); else p.delete('q');
    if (kind !== 'all') p.set('kind', kind); else p.delete('kind');
    if (onlyEmpty.checked) p.set('empty', '1'); else p.delete('empty');
    if (page > 1) p.set('page', String(page)); else p.delete('page');
    history.replaceState(null, '', location.pathname + '?' + p.toString());
  }

  /** 当前筛选下的全量行（render 与翻页共用） */
  function collect(): Row[] {
    const s = norm(q.value.trim());
    let list = allRows!;
    if (kind !== 'all') list = list.filter((r) => r.f === kind);
    if (s) list = list.filter((r) => qkey(r).includes(s));
    if (onlyEmpty.checked) list = list.filter((r) => !r.w);
    return list;
  }

  async function render(sync = true) {
    const my = ++seq;
    try {
      await ensureRows();
    } catch {
      return;
    }
    if (my !== seq) return;

    view = collect();

    const pages = Math.max(1, Math.ceil(view.length / PAGE));
    page = Math.min(Math.max(1, page), pages);

    const start = (page - 1) * PAGE;
    const slice = view.slice(start, start + PAGE);
    paint(slice);

    fromEl.textContent = String(view.length ? start + 1 : 0);
    toEl.textContent = String(start + slice.length);
    cntTotal.textContent = String(view.length);
    pageN.textContent = String(page);
    pageT.textContent = String(pages);
    pgFirst.disabled = pgPrev.disabled = page <= 1;
    pgNext.disabled = pgLast.disabled = page >= pages;

    if (sync) syncUrl();
  }

  /** 首屏没有 SSR 行（数据改运行期取），所以初始化就是第一次 render */
  async function goto(p: number) {
    try {
      await ensureRows();
    } catch {
      return;
    }
    const pages = Math.max(1, Math.ceil(view.length / PAGE));
    const next = Math.min(Math.max(1, p), pages);
    if (next === page) return;
    page = next;
    render();
    (tbody.closest('.card') as HTMLElement | null)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  pgFirst.addEventListener('click', () => goto(1));
  pgPrev.addEventListener('click', () => goto(page - 1));
  pgNext.addEventListener('click', () => goto(page + 1));
  pgLast.addEventListener('click', () => goto(Number.MAX_SAFE_INTEGER));

  // 每次输入立刻进草稿：翻页、筛选、重绘都靠它保住改动
  tbody.addEventListener('input', (e) => {
    const tr = (e.target as HTMLElement).closest('tr') as HTMLTableRowElement | null;
    if (!tr) return;
    const uid = tr.dataset.uid!;
    if (!base.has(uid)) base.set(uid, orig(tr));
    const now: Draft = { hk: field(tr, 'hk'), own: field(tr, 'own'), alias: field(tr, 'alias') };
    if (same(now, base.get(uid)!)) drafts.delete(uid);
    else drafts.set(uid, now);
    tr.classList.toggle('dirty', drafts.has(uid));
    refresh();
    panel.hidden = true;
  });

  seg.addEventListener('click', (e) => {
    const b = (e.target as HTMLElement).closest('button');
    if (!b) return;
    kind = b.dataset.kind || 'all';
    page = 1;
    seg.querySelectorAll('button').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
    render();
  });

  let timer: number | undefined;
  q.addEventListener('input', () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      page = 1;
      render();
    }, 150);
  });
  onlyEmpty.addEventListener('change', () => {
    page = 1;
    render();
  });

  // 深链：?tab=names&q= 关键词、?kind=horse|race|jockey|trainer、?empty=1、?page=4
  // （tab 由外层壳读，这里只管自己这几个键；别的键原样留着）
  const preset = new URLSearchParams(location.search);
  const preKind = preset.get('kind');
  if (preKind && seg.querySelector(`button[data-kind="${preKind}"]`)) {
    kind = preKind;
    seg.querySelectorAll('button').forEach((x) =>
      x.setAttribute('aria-pressed', String(x.getAttribute('data-kind') === kind)),
    );
  }
  if (preset.get('empty') === '1') onlyEmpty.checked = true;
  const preQ = preset.get('q');
  if (preQ) q.value = preQ;
  const prePage = Number(preset.get('page') || 0);
  if (prePage > 1) page = prePage;

  render(false);
  refresh();

  document.getElementById('nUndo')!.addEventListener('click', () => {
    drafts.clear();
    base.clear();
    for (const tr of trs()) {
      const o = orig(tr);
      (tr.querySelector('input[data-f="hk"]') as HTMLInputElement).value = o.hk;
      (tr.querySelector('input[data-f="own"]') as HTMLInputElement).value = o.own;
      (tr.querySelector('input[data-f="alias"]') as HTMLInputElement).value = o.alias;
      tr.classList.remove('dirty');
    }
    refresh();
    panel.hidden = true;
  });

  document.getElementById('nSave')!.addEventListener('click', async () => {
    const entries: Record<string, Record<string, string | string[]>> = {};
    for (const [uid, d] of drafts) {
      const o = base.get(uid);
      if (!o) continue;
      const row: Record<string, string | string[]> = {};
      if (d.hk !== o.hk) row.hk = d.hk;
      if (d.own !== o.own) row.own = d.own;
      if (aliasList(d.alias).join('|') !== aliasList(o.alias).join('|')) row.alias = aliasList(d.alias);
      if (Object.keys(row).length) entries[uid] = row;
    }
    const doc = {
      _meta: { schema: 'name-overrides/v2', updated: new Date().toISOString().slice(0, 10) },
      entries,
    };
    patch.textContent = JSON.stringify(doc, null, 2);
    panel.hidden = false;
    panel.scrollIntoView({ behavior: 'smooth', block: 'start' });

    // 直写仓库：提交的是「本次改动」，远端同文件的其它条目由 putMerged 合并保留
    const btn = document.getElementById('nSave') as HTMLButtonElement;
    const n = Object.keys(entries).length;
    if (!n) return;
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = '提交中…';
    const r = await putMerged('data-src/name-overrides.json', doc, `names: 编辑台提交 ${n} 条`);
    btn.disabled = false;
    btn.textContent = label;

    let st = document.getElementById('nSubmitMsg') as HTMLParagraphElement | null;
    if (!st) {
      st = document.createElement('p');
      st.id = 'nSubmitMsg';
      st.className = 'srcnote';
      st.setAttribute('role', 'status');
      panel.prepend(st);
    }
    st.textContent = r.msg;
    st.classList.toggle('err', !r.ok);
    if (r.ok) {
      drafts.clear();
      base.clear();
      refresh();
    }
  });
}
