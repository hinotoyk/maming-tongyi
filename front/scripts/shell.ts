/**
 * 外壳共用入口：所有页面都会加载（shell.html 里 type=module）。
 *
 * 三件事：
 *   ① 窄屏抽屉 —— 汉堡 → 遮罩 → 滑入（yunji 同款交互）；桌面侧栏常驻，按钮不出现。
 *   ② 站群导航 —— 由 shared/site-nav.ts 渲染到侧栏挂载点。
 *   ③ 编辑台暗门 —— 1 秒内三击站名 → PAT 弹窗 → 验过才让「编辑台」菜单项出现。
 *
 * （曾经还有④：从 manifest 回填侧栏底部的马匹 / 赛事 / 人物计数。2026-12-11 撤掉，
 *   那三行和首页的总览卡重复，侧栏底只留一行「数据仅供分享交流」。）
 */
import '../shared/site-nav';
// PAT 逻辑只有一份（键名 mmt.pat、repo 出处、校验规则都在这里），外壳不另写一套。
// 代价是这份小模块随外壳进每个页面；换来的是「三击弹窗」和「编辑台解锁卡」行为完全一致。
import { editEnabled, patGet, patSet, repo, verifyPat } from '../shared/edit-gate';

/* ── 抽屉 ─────────────────────────────────────────────────────
 * 状态只放在 body[data-nav] 与按钮 aria-expanded 上，CSS 负责表现。
 * 关抽屉的三个入口：遮罩点击、× 按钮、Esc；打开时锁 body 滚动。
 * 桌面（>860px）按钮不可见，但 Esc / 遮罩仍可能触发，一律按当前状态取反，不做尺寸判断。 */
const toggle = document.getElementById('navToggle');
const closeBtn = document.getElementById('navClose');
const sidebar = document.getElementById('sidebar');
const backdrop = document.getElementById('backdrop');

const isOpen = () => document.body.dataset.nav === 'open';

function setNav(open: boolean): void {
  document.body.dataset.nav = open ? 'open' : 'closed';
  document.body.style.overflow = open ? 'hidden' : '';
  if (sidebar) sidebar.dataset.open = String(open);
  if (backdrop) backdrop.dataset.show = String(open);
  toggle?.setAttribute('aria-expanded', String(open));
  if (open) {
    (sidebar?.querySelector('.nitem') as HTMLElement | null)?.focus({ preventScroll: true });
  } else if (document.activeElement === closeBtn) {
    toggle?.focus({ preventScroll: true });
  }
}

toggle?.addEventListener('click', () => setNav(!isOpen()));
closeBtn?.addEventListener('click', () => setNav(false));
backdrop?.addEventListener('click', () => setNav(false));
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && isOpen()) setNav(false);
});

/* 从抽屉里点走一个导航项后要收起来：否则返回上一页时抽屉还开着，
 * 掩盖了「已经换页」这件事。改成整页跳转前先收起，视觉上是「点了就关」。 */
document.querySelector('.nav')?.addEventListener('click', (e) => {
  if (!(e.target as HTMLElement).closest('a')) return;
  if (isOpen()) setNav(false);
});

/**
 * 能力门禁：body[data-cap] 对应的能力若被 config/features.json 关掉，
 * 整页换成「本站未启用」空态卡（不是白屏 / 404）——yunji 的 yj-cap.js 同语义。
 * 构建期已经把关闭的能力从导航里摘掉了，这里兜住「直连 URL」这一路。
 */
void (async () => {
  const cap = document.body.dataset.cap;
  if (!cap) return;
  try {
    const res = await fetch(`${import.meta.env.BASE_URL}data/features.json`, { cache: 'no-store' });
    if (!res.ok) return;
    const caps = (await res.json()).caps || {};
    if (caps[cap] !== false) return;
    document.body.innerHTML =
      '<div class="wrap narrow"><div class="empty"><b>本站未启用</b>' +
      '<p>这个页面在当前配置里已关闭。</p></div></div>';
  } catch {
    // 拿不到配置就按「启用」处理：缺了只是少一块，不能把正常页面打成空态
  }
})();

/* ── 编辑台暗门：三击站名 → PAT 弹窗 ─────────────────────────────
 *
 * 「编辑台」这条导航默认谁都看不见（global.css 里 .nitem[data-cap="editor"] 是 display:none），
 * 只有 html[data-pat="1"] 时才显回来。属性和 PAT 一一对应：
 *   有 PAT（本机 localStorage 有值）→ 页面加载就置 1 → 菜单出现；
 *   没 PAT                          → 属性不存在 → 菜单不出现，也没有任何可见提示。
 * 入口是暗门，所以**不要**给它加文案 / 图标 / 「点三下解锁」之类的暗示。
 *
 * 与构建期那层别混：config/features.json 的 editor 管「这一页在不在」，是构建期过滤；
 * 这里管「这位访客有没有钥匙」，是运行期。关掉 features 里的 editor = 整页构建不出来。 */
const TAP_WINDOW = 1000; // ms：同一个目标 1 秒内连点 3 次算命中
const TAP_NAV_DELAY = 350; // ms：单击站名要等一下，确认不是三击的第一下

const dlg = document.getElementById('patDialog');
const dlgForm = document.getElementById('patForm') as HTMLFormElement | null;
const dlgInput = document.getElementById('patInput') as HTMLInputElement | null;
const dlgMsg = document.getElementById('patMsg');
const dlgGo = document.getElementById('patGo') as HTMLButtonElement | null;
const dlgRepos = document.querySelectorAll<HTMLElement>('[data-pat-repo]');
let busy = false; // 校验在飞：挡住重复提交

/** 三击计数器：各自一个窗口（.brand 与 .topbar-name 不互相凑数）。 */
function makeTapCounter(): () => boolean {
  const taps: number[] = [];
  return () => {
    const now = Date.now();
    while (taps.length && now - taps[0] > TAP_WINDOW) taps.shift(); // 滑窗：只数最近 1 秒
    taps.push(now);
    if (taps.length < 3) return false;
    taps.length = 0; // 命中即清零，第四次点击不会又触发一次
    return true;
  };
}

function openPatDialog(): void {
  if (!dlg || !editEnabled()) return; // fail-closed：config/site.json 的 repo 为空 = 不弹
  // 抽屉与弹窗互斥：否则同一个 Esc 会先关抽屉、弹窗还留在屏上，滚动锁也会两头抢
  if (isOpen()) setNav(false);
  for (const el of dlgRepos) el.textContent = repo;
  if (dlgInput) dlgInput.value = '';
  if (dlgMsg) {
    dlgMsg.textContent = '';
    delete dlgMsg.dataset.state;
  }
  dlg.hidden = false;
  document.body.style.overflow = 'hidden'; // 与抽屉共用这一个属性，见 closePatDialog
  dlgInput?.focus({ preventScroll: true });
}

function closePatDialog(): void {
  if (!dlg || dlg.hidden) return;
  dlg.hidden = true;
  // 抽屉还开着就把滚动锁交回抽屉，否则清掉——body.style.overflow 只有一份
  document.body.style.overflow = isOpen() ? 'hidden' : '';
}

/* 侧栏站名是 <a href>:三击的前两下若各自跳走就永远到不了第三下，
 * 所以点击一律 preventDefault，由这里自己决定「跳页」还是「开弹窗」：
 * 单击 → TAP_NAV_DELAY 后跳；连点 → 取消待跳；凑满三下 → 弹窗。 */
const brand = document.querySelector<HTMLAnchorElement>('.brand');
const brandTap = makeTapCounter();
let brandTimer = 0;
brand?.addEventListener('click', (e) => {
  // 修饰键 / 非左键交给浏览器原生行为（新标签页打开等），不参与三击判定
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
  // .brand 里套着窄屏的「×」关抽屉按钮：点它不算点站名，否则关个抽屉还会被拖去首页
  if ((e.target as Element | null)?.closest('.sidebar-close')) return;
  e.preventDefault();
  window.clearTimeout(brandTimer);
  if (brandTap()) {
    openPatDialog();
    return;
  }
  brandTimer = window.setTimeout(() => {
    const href = brand.getAttribute('href');
    if (href) location.assign(href);
  }, TAP_NAV_DELAY);
});

/* 窄屏顶栏站名不是链接，直接数点击即可（桌面端 topbar 隐藏，收不到事件）。 */
const topName = document.querySelector<HTMLElement>('.topbar-name');
const topNameTap = makeTapCounter();
topName?.addEventListener('click', () => {
  if (topNameTap()) openPatDialog();
});

document.getElementById('patCancel')?.addEventListener('click', closePatDialog);
dlg?.querySelector('[data-pat-close]')?.addEventListener('click', closePatDialog);
document.addEventListener('keydown', (e) => {
  // 抽屉的 Esc 在上面处理；弹窗开着时抽屉已收起，这里只管弹窗
  if (e.key === 'Escape' && dlg && !dlg.hidden) closePatDialog();
});

dlgForm?.addEventListener('submit', (e) => {
  e.preventDefault();
  if (!dlgGo || !dlgMsg || busy) return; // busy：回车连按时按钮虽已禁用，表单仍可能再 submit
  busy = true;
  const pat = dlgInput?.value.trim() || '';
  const label = dlgGo.textContent || '验证并解锁';
  dlgGo.disabled = true;
  dlgGo.textContent = '验证中…';
  dlgMsg.textContent = '';
  delete dlgMsg.dataset.state;

  void (async () => {
    const r = await verifyPat(pat);
    busy = false;
    dlgGo.disabled = false;
    dlgGo.textContent = label;
    if (!r.ok) {
      // 失败不关弹窗：用户多半是粘错了 token，就地改比重开一遍省事
      dlgMsg.textContent = r.msg;
      dlgMsg.dataset.state = 'err';
      dlgInput?.focus({ preventScroll: true });
      return;
    }
    patSet(pat);
    // 菜单项立刻显回：CSS 认的是这个属性，不用等下一次页面加载
    document.documentElement.dataset.pat = '1';
    dlgMsg.textContent = r.msg;
    dlgMsg.dataset.state = 'ok';
    closePatDialog();
    location.assign(`${import.meta.env.BASE_URL}edit/`);
  })();
});

/* 页面加载：本机已有 PAT 就把菜单显回来。
 * 刻意**不**在这里调 GitHub 校验——那是每页一次 API 请求、还会因网络抖动把菜单藏回去；
 * 真正校验留给进编辑台时 gate() 做（它验不过会 patClear 并显示解锁卡）。 */
if (patGet()) document.documentElement.dataset.pat = '1';
