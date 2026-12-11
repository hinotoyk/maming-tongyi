/**
 * 站群导航：在侧栏底部渲染友链（注册表 = config/friend-links.json）。
 *
 * 为什么构建期内联 JSON 而不是运行期 fetch：
 *   侧栏在每一页都要立刻成型，运行期再拉一份会闪一次空白；
 *   注册表只随部署变化，内联进 shell chunk 的代价是几百字节。
 *
 * 约定（与 yunji 的 friend-links.js 同语义）：
 *   - 挂载点 [data-sitelinks]，data-site = 本站 site.id，同名条目**不渲染**（别把自己列成友链）；
 *   - 注册表为空 / 缺文件 / 挂载点不存在 → 分组整体不出现，不留空壳（CSS 有 .sgnav:empty）；
 *   - 外链一律 noopener，不传 referrer（友站不欠本站一个来源统计）。
 */
import links from '../../config/friend-links.json';

type SiteLink = { id: string; logo?: string; name: string; sub?: string; url: string };

const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string);

const mount = document.querySelector<HTMLElement>('[data-sitelinks]');
const list = ((links as { sites?: SiteLink[] }).sites || []).filter(Boolean);
const self = mount?.dataset.site || 'maming-tongyi';
const others = list.filter((s) => s.id !== self && s.url);

if (mount && others.length) {
  mount.innerHTML =
    '<div class="sgnav-k">站群</div>' +
    others
      .map(
        (s) =>
          `<a class="sgitem" href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">` +
          `<span class="sglogo" aria-hidden="true">${esc(s.logo || s.name.slice(0, 1))}</span>` +
          `<span class="sgname">${esc(s.name)}${s.sub ? `<small>${esc(s.sub)}</small>` : ''}</span>` +
          `</a>`,
      )
      .join('');
}
