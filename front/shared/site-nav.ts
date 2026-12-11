/**
 * 站群导航：在侧栏底部渲染友链（注册表 = config/friend-links.json）。
 *
 * 为什么构建期内联 JSON 而不是运行期 fetch：
 *   侧栏在每一页都要立刻成型，运行期再拉一份会闪一次空白；
 *   注册表只随部署变化，内联进 shell chunk 的代价是几百字节。
 *
 * 结构与字段**照抄 yunji 的 friend-links.js（skinYJ）**：
 *   - 主名+副名合计 ≤10 字才拼成「主名 · 副名」，否则只显示主名（窄列不截断）；
 *   - 第二行固定是 desc，10.5px / 75% 不透明度；
 *   - logo = 26px 方块，底色取该条的 color（缺省主色），白字 12.5px 700；
 *   - hover 时条目换 muted/40 底、文字转前景色，右侧 ↗ 浮现。
 * 字段语义与兄弟站同名 json 一致，站群之间可以整段互搬。
 *
 * 约定：
 *   - 挂载点 [data-sitelinks]，data-site = 本站 site.id，同名条目**不渲染**（别把自己列成友链）；
 *   - 注册表为空 / 缺文件 / 挂载点不存在 → 分组整体不出现，不留空壳（CSS 有 .sgnav:empty）；
 *   - 外链一律新标签页 + noopener：各站都是带页内状态的工具，跳走不该丢当前筛选。
 */
import links from '../../config/friend-links.json';

type SiteLink = {
  id: string;
  logo?: string;
  color?: string;
  name: string;
  sub?: string;
  desc?: string;
  url: string;
};

const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string);

/** 展示名：主副名合计 ≤10 字才拼「主名 · 副名」，否则窄列会截断（拉丁名宽度 ≈ 全角一半） */
const labelOf = (s: SiteLink): string => {
  const sub = s.sub || '';
  if (sub && s.name.length + sub.length <= 10) return `${s.name} · ${sub}`;
  return s.name;
};

const mount = document.querySelector<HTMLElement>('[data-sitelinks]');
const list = ((links as { sites?: SiteLink[] }).sites || []).filter(Boolean);
const self = mount?.dataset.site || 'maming-tongyi';
const others = list.filter((s) => s.id !== self && s.url);

if (mount && others.length) {
  mount.innerHTML =
    '<div class="sgnav-k">站群导航</div>' +
    others
      .map(
        (s) =>
          `<a class="sgitem" href="${esc(s.url)}" target="_blank" rel="noopener"` +
          ` title="站群导航 · 新标签页打开">` +
          `<span class="sglogo" aria-hidden="true" style="background:${esc(s.color || '#0aa7a0')}">` +
          `${esc(s.logo || s.name.slice(0, 1))}</span>` +
          `<span class="sgname"><b>${esc(labelOf(s))}</b>` +
          `<small>${esc(s.desc || '')}</small></span>` +
          `<span class="sgarrow" aria-hidden="true">↗</span>` +
          `</a>`,
      )
      .join('');
}
