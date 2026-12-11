import { defineConfig } from 'vite';
import tailwindcss from '@tailwindcss/vite';
import { readFileSync, mkdirSync, copyFileSync, existsSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { pageEntries, navGroups, CAPS, site } from './scripts/features.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');

/**
 * base 的唯一出处 = config/site.json（与 astro.config、serve.py 同源）。
 * 线上是 /maming-tongyi/ 子路径，**必须是绝对 base**：页面 URL 形如 /horse/?uid=x
 * （末尾不是目录），相对 base 会把 ./data 解析成 /horse/data ✗。
 */
const base = process.env.SITE_BASE || site.base || '/';

/**
 * 外壳插件：把 front/*.html 的正文包进 shell.html。
 *
 * 为什么不用「每页复制一遍侧栏」：9 页重复外壳，改导航要改 9 处；
 * Astro 的 Base.astro 就是干这个的，迁移后要把这份能力补回来，而不是退化成复制粘贴。
 *
 * 页面文件只写正文 + 一行元信息注释：
 *   <!--mmt {"title":"骑手","nav":"jockeys","cap":"jockeys"}-->
 * 插件负责注入站名/副标题/导航（导航按 config/features.json 过滤）/页脚。
 * order:'pre' —— 先把外壳拼好，再交回 Vite 处理新出现的 <link>/<script>，否则它们不会被打包。
 */
function shellPlugin() {
  const shell = readFileSync(resolve(HERE, 'shell.html'), 'utf8');
  const nav = navGroups()
    .map(
      (g) =>
        `<div class="nlabel">${g.label}</div>` +
        g.items
          .map(
            (it) =>
              // 图标列与 yunji 的 nav-item 同构：18px 定宽、居中、opacity .9，
              // 缺失时文案会顶到 10px 内距上，整条侧栏的节奏就和兄弟站对不上。
              `<a class="nitem" href="${base}${it.url}" data-cap="${it.id}">` +
              `<span class="n-ico" aria-hidden="true">${it.icon || ''}</span>${it.label}</a>`
          )
          .join('')
    )
    .join('');

  const fill = (tpl, map) =>
    tpl.replace(/\{\{([A-Z_]+)\}\}/g, (m, k) => (k in map ? map[k] : m));

  return {
    name: 'mmt-shell',
    enforce: 'pre',
    transformIndexHtml: {
      order: 'pre',
      handler(html, ctx) {
        const p = (ctx && ctx.path) || '/index.html';
        const hit = Object.entries(CAPS).find(([, v]) => '/' + v.file === p);
        const capId = hit ? hit[0] : '';
        const meta = (() => {
          const m = html.match(/<!--mmt\s*([\s\S]*?)-->/);
          if (!m) return {};
          try {
            return JSON.parse(m[1]);
          } catch {
            return {};
          }
        })();
        const title = meta.title || (hit ? hit[1].label : '');
        // 正文也要过一遍 fill：页面里写的是 {{BASE}}xxx（禁止写死 '/'），
        // 只在 shell 上替换会漏掉正文里的站内链接（面包屑、返回列表这类）。
        const body = fill(html.replace(/<!--mmt\s*[\s\S]*?-->/, '').trim(), { BASE: base });

        const out = fill(shell, {
          BASE: base,
          CAP: meta.cap || capId,
          // 页面自带主标题（.sec / hero）时不再重复外壳标题：写 "hideTitle": true
          BODYCLASS: meta.hideTitle ? ' no-ptitle' : '',
          TITLE: title,
          NAV: nav,
          NARROW: meta.narrow ? ' narrow' : '',
          SITE_NAME: site.name || '',
          SITE_TAGLINE: site.tagline || '',
          SITE_DESC: site.description || '',
          SITE_LANG: site.lang || 'zh-Hans',
          SITE_THEME: site.theme_color || '',
        }).replace('<!--CONTENT-->', body);

        return out.replace(
          new RegExp(`<a class="nitem" href="${base}${(hit ? hit[1].url : '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}"`),
          `<a class="nitem" aria-current="page" href="${base}${hit ? hit[1].url : ''}"`
        );
      },
    },
  };
}

/**
 * 运行期站点配置：把 config/{site,features}.json 落到 dist/data/ 下。
 *
 * 为什么不能构建期内联：能力开关要能「改了配置重部署就生效」，而页面里直连 URL 的门禁
 * （front/scripts/shell.ts）是在浏览器里判的；内联进 JS chunk 会让每次改配置都要重打包所有页。
 * 放 data/ 下还有一个好处：与产物同域，CORS 与缓存策略一致。
 */
function runtimeConfigPlugin() {
  return {
    name: 'mmt-runtime-config',
    apply: 'build',
    closeBundle() {
      const out = resolve(ROOT, 'dist/data');
      mkdirSync(out, { recursive: true });
      for (const f of ['site.json', 'features.json']) {
        const src = resolve(ROOT, 'config', f);
        if (existsSync(src)) copyFileSync(src, resolve(out, f));
      }
    },
  };
}

export default defineConfig({
  root: HERE,
  base,
  // 静态资源仍是项目根 public/：data/（运行期产物）+ favicon.svg + review/。
  // 交给 Vite 整目录复制，不写拷贝插件（Astro 版删掉的黑名单机制不要复活）。
  // COPY_DATA=skip 跳过整目录拷贝（162 MB / 28K 文件），只给「验证页面结构」用：
  //   COPY_DATA=skip npx vite build --config front/vite.config.js --outDir ../tmp/dist-x
  publicDir: process.env.COPY_DATA === 'skip' ? false : resolve(ROOT, 'public'),
  server: {
    // dev 不是预览入口（预览走 serve.py / 9094）：dev 占默认端口，绝不和约定端口抢号
    port: 5173,
    strictPort: true,
  },
  preview: { port: 9094, strictPort: true },
  plugins: [tailwindcss(), shellPlugin(), runtimeConfigPlugin()],
  build: {
    outDir: resolve(ROOT, 'dist'),
    emptyOutDir: true,
    rollupOptions: { input: pageEntries() },
  },
});
