/**
 * 外壳共用入口：所有页面都会加载（shell.html 里 type=module）。
 * 只做一件事——侧栏底部口径。数字来自 manifest.counts，不在模板里写死
 * （数据每天重导，写死的数字第二次就会骗人）。
 */
import { getManifest } from '../shared/data-client';

const el = document.getElementById('sidefoot-count');
if (el) {
  getManifest()
    .then((m) => {
      const n = (v: number) => v.toLocaleString('zh-CN');
      el.textContent = `${n(m.counts.horses)} 匹马 · ${n(m.counts.races)} 场赛事 · ${n(m.counts.persons)} 位人物`;
    })
    .catch(() => {
      el.textContent = '名称索引未能加载';
    });
}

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
      '<p>这个页面在当前站点配置里已关闭。</p></div></div>';
  } catch {
    // 拿不到配置就按「启用」处理：缺了只是少一块，不能把正常页面打成空态
  }
})();
