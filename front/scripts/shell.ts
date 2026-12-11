/**
 * 外壳共用入口：所有页面都会加载（shell.html 里 type=module）。
 *
 * 三件事：
 *   ① 侧栏底部口径 —— 数字来自 manifest.counts，不在模板里写死
 *      （数据每天重导，写死的数字第二次就会骗人）。
 *   ② 窄屏抽屉 —— 汉堡 → 遮罩 → 滑入（yunji 同款交互）；桌面侧栏常驻，按钮不出现。
 *   ③ 站群导航 —— 由 shared/site-nav.ts 渲染到侧栏挂载点。
 */
import { getManifest } from '../shared/data-client';
import '../shared/site-nav';

const el = document.getElementById('sidefoot-count');
if (el) {
  getManifest()
    .then((m) => {
      const n = (v: number) => v.toLocaleString('zh-CN');
      // 三段各自成一个不可断的块，换行只发生在段与段之间：
      // 分隔符由 flex 间距承担（不写「·」），否则 188px 宽的侧栏底会出现行尾孤零零一个「·」
      el.innerHTML = [
        `${n(m.counts.horses)} 匹马`,
        `${n(m.counts.races)} 场赛事`,
        `${n(m.counts.persons)} 位人物`,
      ]
        .map((t) => `<span>${t}</span>`)
        .join('');
    })
    .catch(() => {
      el.textContent = '名称索引未能加载';
    });
}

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
