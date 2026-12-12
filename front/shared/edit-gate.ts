/**
 * 编辑台门禁 + GitHub PAT 写回 —— 等价 yunji 的 yj-edit-gate.js。
 *
 * 三层，别混：
 *   ① **前台可见性门禁**（本文件 gate()）：未解锁时整页换成解锁卡片。这是体验与防误触，
 *      不是安全边界——编辑页是公开静态文件，谁都能看源码。
 *   ② **身份与权限**：真正把守写权限的是 GitHub PAT（repo 的 contents:write），
 *      没有 PAT 就写不进去，这才是边界。
 *   ③ **仓库地址**：单一出处 = config/site.json 的 repo，空值 = 编辑功能整体关闭
 *      （fail-closed：不回退到任何默认仓库）。
 *
 * 写回目标只有 data-src/ 下的人工图层（几百 KB 的小文件）：
 *   name-overrides.json（改名）/ entity-merges.json（确认合并）/ person-splits.json（确认不合并）
 * 绝不去写 data/ 产物——产物由管线重建，人工结论只落人工层（SCHEMA §2.1.1–2.1.2）。
 */
import siteConfig from '../../config/site.json';

const PAT_KEY = 'mmt.pat'; // 站点前缀：同源多站时不与兄弟站的 PAT 互串
const API = 'https://api.github.com';

export const repo = (siteConfig as { repo?: string }).repo || '';

/** 编辑能力是否可用：repo 为空 = 整体关闭（fail-closed） */
export const editEnabled = () => Boolean(repo);

export const patGet = (): string => {
  try {
    return localStorage.getItem(PAT_KEY) || '';
  } catch {
    return '';
  }
};

export const patSet = (v: string): void => {
  try {
    localStorage.setItem(PAT_KEY, v.trim());
  } catch {
    /* 隐私模式写不进去：本次会话仍可用，只是下次要重填 */
  }
};

export const patClear = (): void => {
  try {
    localStorage.removeItem(PAT_KEY);
  } catch {
    /* 同上 */
  }
};

const gh = (pat: string, init: RequestInit = {}): Promise<Response> =>
  fetch(init.url ? String(init.url) : '', {
    ...init,
    headers: {
      Accept: 'application/vnd.github+json',
      Authorization: `Bearer ${pat}`,
      'X-GitHub-Api-Version': '2022-11-28',
      ...(init.headers || {}),
    },
  });

/**
 * 校验 PAT：既要「这个 token 有效」，也要「对本仓有写权限」。
 * 只验 token 不验仓库，会出现「能解锁但一点保存就 404」的假成功，所以两步都做。
 */
export async function verifyPat(pat: string): Promise<{ ok: boolean; msg: string }> {
  if (!editEnabled()) return { ok: false, msg: '本站在 config/site.json 里没有配置 repo，编辑功能已关闭。' };
  if (!pat.trim()) return { ok: false, msg: '请填写 Personal Access Token（需要该仓库的 contents:write）。' };
  const headers = {
    Accept: 'application/vnd.github+json',
    Authorization: `Bearer ${pat.trim()}`,
    'X-GitHub-Api-Version': '2022-11-28',
  };
  try {
    // 判定的关键一步是「对本仓有写权限」。/user 只用来显示登录名：
    // 细粒度 token 没开 read:user 时它会 403，不能因此判死一个能写的 token。
    const rp = await fetch(`${API}/repos/${repo}`, { headers });
    if (rp.status === 401) return { ok: false, msg: 'Token 无效或已过期（GitHub 返回 401）。' };
    if (!rp.ok) return { ok: false, msg: `读不到仓库 ${repo}（${rp.status}）：Token 可能没有该仓权限。` };
    const info = (await rp.json()) as { permissions?: { push?: boolean } };
    if (!info.permissions?.push) {
      return { ok: false, msg: `这个 Token 对 ${repo} 没有写权限（需要 contents:write）。` };
    }

    let login = '';
    try {
      const me = await fetch(`${API}/user`, { headers });
      if (me.ok) login = ((await me.json()) as { login?: string }).login || '';
    } catch {
      /* 拿不到名字不影响写权限判定 */
    }
    return { ok: true, msg: login ? `已解锁：${login} → ${repo}` : `已解锁：${repo}` };
  } catch (e) {
    return { ok: false, msg: `网络错误：${(e as Error).message}` };
  }
}

/** base64 → UTF-8（Contents API 回来的 content 带换行，先剥掉） */
function b64dec(b64: string): string {
  const bin = atob(b64.replace(/\s/g, ''));
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

/**
 * 写入「以 entries 为映射」的人工图层（name-overrides / entity-merges / person-splits）。
 *
 * 为什么必须合并而不是覆盖：编辑台只提交**本次改动**（patch 里只有改过的 uid），
 * 直接 PUT 会把文件里其他实体的条目抹掉——上线后第一次保存就会静默丢数据。
 * 所以：读远端 → entries 深合并（本次覆盖同名键）→ 写回（带 sha 乐观锁）。
 */
export async function putMerged(
  path: string,
  patch: { _meta?: Record<string, unknown>; entries?: Record<string, unknown>; pairs?: string[][] },
  message: string,
  /** mode='pairs' 时按「成对数组去重并集」合并（person-splits 用），默认按 entries 映射合并 */
  mode: 'entries' | 'pairs' = 'entries'
): Promise<{ ok: boolean; msg: string }> {
  const pat = patGet();
  if (!editEnabled()) return { ok: false, msg: '编辑功能已关闭（未配置 repo）。' };
  if (!pat) return { ok: false, msg: '未解锁：先填 PAT。' };

  const url = `${API}/repos/${repo}/contents/${path}`;
  const headers = {
    Accept: 'application/vnd.github+json',
    Authorization: `Bearer ${pat}`,
    'X-GitHub-Api-Version': '2022-11-28',
  };

  let sha: string | undefined;
  let remote: { _meta?: Record<string, unknown>; entries?: Record<string, unknown>; pairs?: string[][] } = {};
  try {
    const cur = await fetch(`${url}?ref=main`, { headers });
    if (cur.ok) {
      const j = (await cur.json()) as { sha?: string; content?: string };
      sha = j.sha;
      if (j.content) remote = JSON.parse(b64dec(j.content));
    } else if (cur.status !== 404) {
      return { ok: false, msg: `读现状失败：${cur.status}（PAT 可能没有 contents:read）。` };
    }
  } catch (e) {
    return { ok: false, msg: `读取失败：${(e as Error).message}` };
  }

  const merged: Record<string, unknown> = {
    ...remote,
    _meta: { ...((remote as { _meta?: Record<string, unknown> })._meta || {}), ...(patch._meta || {}) },
  };
  if (mode === 'pairs') {
    const cur = Array.isArray((remote as { pairs?: string[][] }).pairs) ? ((remote as { pairs: string[][] }).pairs) : [];
    const seen = new Set(cur.map((p) => p.join('|')));
    const add = (patch.pairs || []).filter((p) => !seen.has(p.join('|')));
    merged.pairs = [...cur, ...add].sort((a, b) => (a[0] === b[0] ? a[1].localeCompare(b[1]) : a[0].localeCompare(b[0])));
  } else {
    merged.entries = {
      ...((remote as { entries?: Record<string, unknown> }).entries || {}),
      ...(patch.entries || {}),
    };
  }

  const body = JSON.stringify({
    message,
    content: b64(JSON.stringify(merged, null, 2) + '\n'),
    branch: 'main',
    ...(sha ? { sha } : {}),
  });

  try {
    const res = await fetch(url, { method: 'PUT', headers: { ...headers, 'Content-Type': 'application/json' }, body });
    if (res.status === 409) return { ok: false, msg: '文件刚被别人改过（409），刷新页面重来。' };
    if (res.status === 401 || res.status === 403) return { ok: false, msg: `没有写权限（${res.status}），检查 PAT 的 contents:write。` };
    if (!res.ok) {
      const t = await res.text();
      return { ok: false, msg: `写入失败 ${res.status}：${t.slice(0, 180)}` };
    }
    const j = (await res.json()) as { commit?: { html_url?: string } };
    const kept =
      mode === 'pairs'
        ? ((remote as { pairs?: string[][] }).pairs || []).length
        : Object.keys((remote as { entries?: Record<string, unknown> }).entries || {}).length;
    const sent =
      mode === 'pairs' ? (patch.pairs || []).length : Object.keys(patch.entries || {}).length;
    return { ok: true, msg: `已提交 ${sent} 条（文件原有 ${kept} 条保留）：${j.commit?.html_url ?? path}` };
  } catch (e) {
    return { ok: false, msg: `网络错误：${(e as Error).message}` };
  }
}

/** UTF-8 → base64（btoa 只吃 latin-1，中文直接 btoa 会抛异常） */
function b64(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let bin = '';
  const CH = 0x8000;
  for (let i = 0; i < bytes.length; i += CH) {
    bin += String.fromCharCode(...bytes.subarray(i, i + CH));
  }
  return btoa(bin);
}

/**
 * 写一个 JSON 文件到仓库（Contents API）。
 * 带上当前 sha 做乐观锁：同时改同一文件会 409 而不是静默覆盖。
 * 返回 { ok, msg }，UI 直接显示 msg。
 */
export async function putJson(
  path: string,
  obj: unknown,
  message: string
): Promise<{ ok: boolean; msg: string }> {
  const pat = patGet();
  if (!editEnabled()) return { ok: false, msg: '编辑功能已关闭（未配置 repo）。' };
  if (!pat) return { ok: false, msg: '未解锁：先填 PAT。' };

  const url = `${API}/repos/${repo}/contents/${path}`;
  const headers = {
    Accept: 'application/vnd.github+json',
    Authorization: `Bearer ${pat}`,
    'X-GitHub-Api-Version': '2022-11-28',
  };

  let sha: string | undefined;
  try {
    const cur = await fetch(`${url}?ref=main`, { headers });
    if (cur.ok) {
      const j = (await cur.json()) as { sha?: string };
      sha = j.sha;
    } else if (cur.status !== 404) {
      return { ok: false, msg: `读现状失败：${cur.status}（PAT 可能没有 contents:read）。` };
    }
  } catch (e) {
    return { ok: false, msg: `读取失败：${(e as Error).message}` };
  }

  const body = JSON.stringify({
    message,
    content: b64(JSON.stringify(obj, null, 2) + '\n'),
    branch: 'main',
    ...(sha ? { sha } : {}),
  });

  try {
    const res = await fetch(url, { method: 'PUT', headers: { ...headers, 'Content-Type': 'application/json' }, body });
    if (res.status === 409) return { ok: false, msg: '文件刚被别人改过（409），刷新页面重来。' };
    if (res.status === 401 || res.status === 403) return { ok: false, msg: `没有写权限（${res.status}），检查 PAT 的 contents:write。` };
    if (!res.ok) {
      const t = await res.text();
      return { ok: false, msg: `写入失败 ${res.status}：${t.slice(0, 180)}` };
    }
    const j = (await res.json()) as { commit?: { html_url?: string } };
    return { ok: true, msg: `已提交：${j.commit?.html_url ?? path}` };
  } catch (e) {
    return { ok: false, msg: `网络错误：${(e as Error).message}` };
  }
}

/**
 * 门禁：未解锁时把整页换成解锁卡片，返回 false 让调用方停止初始化。
 * 判定顺序：repo 空 → 关闭态；有 PAT 且本会话已验过 → 放行；否则渲染卡片。
 */
let unlocked = false;

export async function gate(): Promise<boolean> {
  if (!editEnabled()) {
    renderLock({
      title: '本站未开放编辑',
      body: '这个部署没有配置写入仓库（<code>config/site.json</code> 的 <code>repo</code> 为空），编辑台已关闭。',
      form: false,
    });
    return false;
  }
  if (unlocked) return true;

  const pat = patGet();
  if (pat) {
    const r = await verifyPat(pat);
    if (r.ok) {
      unlocked = true;
      // 侧栏「编辑台」入口认的是 html[data-pat]（global.css 里默认隐藏）：从编辑台直连解锁
      // 也要把菜单显回来，否则用户在别的页面还是看不到入口，以为没解锁成功。
      document.documentElement.dataset.pat = '1';
      renderWho(r.msg);
      return true;
    }
    patClear();
    // PAT 已失效：侧栏入口跟着收回去（否则菜单一直在，点进来才发现是坏的）。
    // 键删掉即可，dataset 里留个空串会让 html[data-pat="1"] 依然匹配不上，但显式删更干净。
    delete document.documentElement.dataset.pat;
  }
  renderLock({
    title: '编辑台需要解锁',
    body: `写入目标是 <code>${repo}</code> 的 <code>main</code> 分支。填一个对该仓有 <b>contents:write</b> 权限的 Personal Access Token，只存在本机浏览器（<code>localStorage</code>），不上传任何服务器。`,
    form: true,
  });
  return false;
}

function renderWho(msg: string): void {
  const el = document.getElementById('edit-who');
  if (el) el.innerHTML = `<span class="kk">已解锁</span> ${msg}`;
}

function renderLock(opts: { title: string; body: string; form: boolean }): void {
  // 只换 .wrap 里的内容，不重写整个 main：main 里还挂着页脚（免责声明 / 署名），
  // 整块替换会把页脚从 DOM 里抹掉——锁屏态是公开访客最常看到的编辑台形态。
  const wrap = document.querySelector<HTMLElement>('main.content > .wrap');
  if (!wrap) return;
  wrap.classList.add('narrow');
  const form = opts.form
    ? `<div class="gate-form">
         <input id="gate-pat" type="password" autocomplete="off" placeholder="ghp_… 或 github_pat_…" />
         <button class="btn" id="gate-go" type="button">解锁</button>
       </div>
       <p class="gate-msg" id="gate-msg"></p>`
    : '';
  wrap.insertAdjacentHTML(
    'afterbegin',
    `<div class="gate">` + `<h1>${opts.title}</h1><p>${opts.body}</p>${form}` + `</div>`,
  );
  // 页面自带的编辑台正文（tab / 表格）在锁屏态一律撤掉，避免露出半截空表
  for (const el of [...wrap.children]) {
    if (!el.classList.contains('gate') && !el.classList.contains('foot')) el.remove();
  }

  if (!opts.form) return;
  const input = document.getElementById('gate-pat') as HTMLInputElement | null;
  const msg = document.getElementById('gate-msg');
  const go = async () => {
    if (!input) return;
    if (msg) msg.textContent = '校验中…';
    const r = await verifyPat(input.value);
    if (msg) msg.textContent = r.msg;
    if (r.ok) {
      patSet(input.value);
      unlocked = true;
      document.documentElement.dataset.pat = '1'; // 同上：解锁后侧栏入口立刻显回
      location.reload();
    }
  };
  document.getElementById('gate-go')?.addEventListener('click', () => void go());
  input?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') void go();
  });
  input?.focus();
}

void gh;
