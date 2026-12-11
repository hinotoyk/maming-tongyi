/**
 * 编辑台 · 归一复核（`/edit/?tab=merge`）
 *
 * 从旧 `src/pages/edit/merge.astro` 搬过来：数据仍取 `public/review/merge.json`
 * （s3b_identity.py 生成，不进 git），判定仍存 localStorage（`maming.merge.v1`），
 * 仍只在页面上生成两段 JSON，由人贴回
 *   data-src/entity-merges.json（确认合并）
 *   data-src/person-splits.json（确认永不合并）
 *
 * 判定 Map 与改名 tab 的草稿 Map **完全分开**（这里是 `judged`，那边是 `drafts`），
 * 切 tab 不会互相清空；localStorage 键也照旧，刷新后判定还在。
 */
import { baseUrl } from './data-client';
import { putMerged } from './edit-gate';

type Member = {
  uid: string;
  name: string;
  names: string[];
  hk: string;
  races: number;
  first: string;
  last: string;
  sample: string[];
};
type Group = {
  key: string;
  hk: string;
  role: string;
  verdict: 'auto' | 'review' | 'split';
  reason: string;
  canonical: string;
  members: Member[];
};
type Judge = { keep: boolean; canonical: string; off: string[] };

const ROLE: Record<string, string> = { jockey: '骑手', trainer: '练马师' };
/** localStorage 键沿用旧页的值：用户之前判过的组不该因为换路由就丢 */
const STORE = 'maming.merge.v1';

export function initMerge(): void {
  // id 加 `m` 前缀，理由同 edit-names：两个 tab 同文档，短 id 会撞。
  const q = document.getElementById('mq') as HTMLInputElement;
  const onlyOpen = document.getElementById('mOnlyOpen') as HTMLInputElement;
  const seg = document.getElementById('mSeg')!;
  const list = document.getElementById('mList')!;
  const empty = document.getElementById('mEmpty') as HTMLDivElement;
  const emptyMsg = document.getElementById('mEmptyMsg')!;
  const bar = document.getElementById('mBar')!;
  const doneN = document.getElementById('mDoneN')!;
  const panel = document.getElementById('mPanel') as HTMLDivElement;
  const outMerges = document.getElementById('mOutMerges')!;
  const outSplits = document.getElementById('mOutSplits')!;
  const meta = document.getElementById('mMeta')!;
  if (!q || !list || !seg) return;

  const BASE = baseUrl();

  let groups: Group[] = [];
  let kind = 'review';
  /** 人做过的判定：key → keep（合并）/ canonical / off（勾掉、永不合并） */
  const judged = new Map<string, Judge>();

  const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]!);
  const norm = (s: string) => s.toLowerCase().replace(/[\u2018\u2019]/g, "'").replace(/\s+/g, '');

  function persist() {
    const raw: Record<string, Judge> = {};
    for (const [k, v] of judged) raw[k] = v;
    localStorage.setItem(STORE, JSON.stringify(raw));
  }

  function restore() {
    try {
      const raw = JSON.parse(localStorage.getItem(STORE) || '{}') as Record<string, Judge>;
      for (const [k, v] of Object.entries(raw)) judged.set(k, v);
    } catch {
      /* 本地缓存坏了就当没有，不影响复核 */
    }
  }

  function paintMeta() {
    const review = groups.filter((g) => g.verdict === 'review').length;
    const auto = groups.filter((g) => g.verdict === 'auto').length;
    document.getElementById('mNAll')!.textContent = String(groups.length);
    document.getElementById('mNReview')!.textContent = String(review);
    document.getElementById('mNAuto')!.textContent = String(auto);
    document.getElementById('mNDone')!.textContent = String(judged.size);
    doneN.textContent = String(judged.size);
    bar.classList.toggle('on', judged.size > 0);
  }

  function rowHtml(g: Group, m: Member) {
    const j = judged.get(g.key);
    const keep = j ? !j.off.includes(m.uid) : true;
    const canon = j ? j.canonical : g.canonical;
    const nm = m.names.length ? m.names.map(esc).join('<br>') : esc(m.name || '—');
    return (
      `<tr data-uid="${esc(m.uid)}">` +
      `<td><input type="checkbox" class="cb" ${keep ? 'checked' : ''} aria-label="保留这条写法"></td>` +
      `<td><input type="radio" name="c-${esc(g.key)}" class="rd" ${m.uid === canon ? 'checked' : ''} aria-label="设为主名"></td>` +
      `<td class="nm">${nm}<div class="uid">${esc(m.uid)}</div></td>` +
      `<td>${esc(m.hk || '—')}</td>` +
      `<td>${m.races}</td>` +
      `<td>${esc(m.first)} → ${esc(m.last)}</td>` +
      `<td>${m.sample.map(esc).join(' · ') || '—'}</td>` +
      `</tr>`
    );
  }

  function cardHtml(g: Group) {
    const j = judged.get(g.key);
    const badge = j
      ? `<span class="grp-done">${j.off.length ? '已判：部分合并' : '已判：合并'}</span>`
      : g.verdict === 'auto'
        ? '<span class="grp-ok">已自动合并</span>'
        : `<span class="grp-why">${esc(g.reason)}</span>`;
    return (
      `<div class="grp" data-key="${esc(g.key)}" data-verdict="${g.verdict}">` +
      `<div class="grp-h"><span class="grp-hk">${esc(g.hk || '(无港译)')}</span>` +
      `<span class="grp-r">${ROLE[g.role] || g.role} · ${g.members.length} 条写法</span>${badge}</div>` +
      `<table class="mem"><thead><tr><th style="width:26px">留</th><th style="width:34px">主</th>` +
      `<th>拉丁写法</th><th style="width:74px">港译</th><th style="width:44px">场次</th>` +
      `<th style="width:150px">起止</th><th>示例赛事</th></tr></thead><tbody>` +
      g.members.map((m) => rowHtml(g, m)).join('') +
      `</tbody></table>` +
      `<div class="acts">` +
      `<button class="btn mini" data-act="confirm">确认这一组</button>` +
      `<button class="btn-ghost mini" data-act="split">全部不合并</button>` +
      (g.verdict === 'auto' ? '<button class="btn-ghost mini" data-act="undo">撤销自动合并</button>' : '') +
      `<button class="btn-ghost mini" data-act="clear">清除这一组的判定</button>` +
      `</div></div>`
    );
  }

  function visible() {
    const s = norm(q.value.trim());
    return groups.filter((g) => {
      if (kind !== 'all' && kind !== 'done' && g.verdict !== kind) return false;
      if (kind === 'done' && !judged.has(g.key)) return false;
      if (onlyOpen.checked && kind === 'all' && judged.has(g.key)) return false;
      if (!s) return true;
      const hay = norm([g.hk, g.reason, ...g.members.flatMap((m) => [m.uid, ...m.names])].join(' '));
      return hay.includes(s);
    });
  }

  function render() {
    const rows = visible();
    list.innerHTML = rows.map(cardHtml).join('');
    empty.hidden = rows.length > 0;
    emptyMsg.textContent = groups.length ? '没有匹配的分组。' : '没有候选：先跑 python pipeline/s3b_identity.py。';
    paintMeta();
  }

  /** 只改自己的键（mq/mk/mopen），保住改名 tab 的 q/kind/empty/page */
  function syncUrl() {
    const p = new URLSearchParams(location.search);
    p.set('tab', 'merge');
    const text = q.value.trim();
    if (text) p.set('mq', text); else p.delete('mq');
    if (kind !== 'review') p.set('mk', kind); else p.delete('mk');
    if (!onlyOpen.checked) p.set('mopen', '0'); else p.delete('mopen');
    history.replaceState(null, '', location.pathname + '?' + p.toString());
  }

  list.addEventListener('click', (e) => {
    const btn = (e.target as HTMLElement).closest('button[data-act]') as HTMLButtonElement | null;
    if (!btn) return;
    const card = btn.closest('.grp') as HTMLDivElement;
    const key = card.dataset.key!;
    const g = groups.find((x) => x.key === key);
    if (!g) return;
    const trs = Array.from(card.querySelectorAll<HTMLTableRowElement>('tbody tr'));
    const picked = trs.filter((tr) => (tr.querySelector('.cb') as HTMLInputElement).checked).map((tr) => tr.dataset.uid!);
    const canonEl = trs.find((tr) => (tr.querySelector('.rd') as HTMLInputElement).checked);
    const canonical = canonEl?.dataset.uid || g.canonical;

    if (btn.dataset.act === 'confirm') {
      if (!picked.includes(canonical)) picked.push(canonical);
      judged.set(key, { keep: picked.length > 1, canonical, off: g.members.map((m) => m.uid).filter((u) => !picked.includes(u)) });
    } else if (btn.dataset.act === 'split') {
      judged.set(key, { keep: false, canonical, off: g.members.map((m) => m.uid) });
    } else if (btn.dataset.act === 'undo') {
      judged.set(key, { keep: false, canonical, off: g.members.map((m) => m.uid) });
    } else if (btn.dataset.act === 'clear') {
      judged.delete(key);
    }
    persist();
    render();
    syncUrl();
    panel.hidden = true;
  });

  seg.addEventListener('click', (e) => {
    const b = (e.target as HTMLElement).closest('button');
    if (!b) return;
    kind = b.dataset.kind || 'all';
    seg.querySelectorAll('button').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
    render();
    syncUrl();
  });

  let timer: number | undefined;
  q.addEventListener('input', () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      render();
      syncUrl();
    }, 150);
  });
  onlyOpen.addEventListener('change', () => {
    render();
    syncUrl();
  });

  document.getElementById('mUndo')!.addEventListener('click', () => {
    judged.clear();
    persist();
    panel.hidden = true;
    render();
  });

  document.getElementById('mSave')!.addEventListener('click', async () => {
    const today = new Date().toISOString().slice(0, 10);
    const entries: Record<string, { merge: string[]; note: string; decided_at: string }> = {};
    const pairs: string[][] = [];
    for (const [key, j] of judged) {
      const g = groups.find((x) => x.key === key);
      if (!g) continue;
      const off = j.off.filter((u) => u !== j.canonical);
      const others = g.members.map((m) => m.uid).filter((u) => u !== j.canonical && !off.includes(u));
      if (j.keep && others.length) {
        entries[j.canonical] = {
          merge: others,
          note: `复核页确认：${g.hk}（${ROLE[g.role] || g.role}）`,
          decided_at: today,
        };
      }
      for (const u of off) pairs.push([j.canonical, u].sort());
    }
    const mergesDoc = {
      _meta: { schema: 'entity-merges/v1', updated: today, note: '人工确认的人物合并（由 /edit/?tab=merge 生成）' },
      entries,
    };
    const splitsDoc = {
      _meta: { schema: 'person-splits/v1', updated: today, note: '人工否决的合并对，优先级高于任何自动规则' },
      pairs: pairs.sort((a, b) => a[0].localeCompare(b[0])),
    };
    outMerges.textContent = JSON.stringify(mergesDoc, null, 2);
    outSplits.textContent = JSON.stringify(splitsDoc, null, 2);
    panel.hidden = false;
    panel.scrollIntoView({ behavior: 'smooth', block: 'start' });

    // 直写仓库：两份文件各自与远端合并（merges 按 uid 映射、splits 按成对数组去重）
    const btn = document.getElementById('mSave') as HTMLButtonElement;
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = '提交中…';
    const r1 = await putMerged(
      'data-src/entity-merges.json',
      mergesDoc,
      `merge: 确认 ${Object.keys(entries).length} 组`,
      'entries'
    );
    const r2 = await putMerged(
      'data-src/person-splits.json',
      splitsDoc,
      `splits: 否决 ${pairs.length} 对`,
      'pairs'
    );
    btn.disabled = false;
    btn.textContent = label;

    let st = document.getElementById('mSubmitMsg') as HTMLParagraphElement | null;
    if (!st) {
      st = document.createElement('p');
      st.id = 'mSubmitMsg';
      st.className = 'srcnote';
      st.setAttribute('role', 'status');
      panel.prepend(st);
    }
    st.textContent = `entity-merges：${r1.msg} ／ person-splits：${r2.msg}`;
    st.classList.toggle('err', !r1.ok || !r2.ok);
  });

  document.querySelectorAll<HTMLButtonElement>('button[data-copy]').forEach((b) => {
    b.addEventListener('click', async () => {
      const text = (b.dataset.copy === 'merges' ? outMerges : outSplits).textContent || '';
      try {
        await navigator.clipboard.writeText(text);
        b.textContent = '已复制';
        window.setTimeout(() => (b.textContent = '复制'), 1200);
      } catch {
        b.textContent = '复制失败，手动选';
      }
    });
  });

  // 深链：?tab=merge&mk=auto|done|all、?mopen=0、?mq=关键词
  const preset = new URLSearchParams(location.search);
  const preKind = preset.get('mk');
  if (preKind && seg.querySelector(`button[data-kind="${preKind}"]`)) {
    kind = preKind;
    seg.querySelectorAll('button').forEach((x) =>
      x.setAttribute('aria-pressed', String(x.getAttribute('data-kind') === kind)),
    );
  }
  if (preset.get('mopen') === '0') onlyOpen.checked = false;
  const preQ = preset.get('mq');
  if (preQ) q.value = preQ;

  restore();
  fetch(BASE + 'review/merge.json')
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
    .then((d) => {
      groups = d.groups || [];
      const m = d._meta || {};
      meta.textContent = `人物 ${m.persons ?? '—'} · 分组 ${m.groups ?? 0} · 自动 ${m.auto ?? 0} / 待判 ${m.review ?? 0} · ${m.updated ?? ''}`;
      render();
    })
    .catch(() => {
      meta.textContent = '候选文件未生成';
      empty.hidden = false;
      emptyMsg.textContent = '读不到 review/merge.json：先跑 python pipeline/s3b_identity.py。';
    });
}
