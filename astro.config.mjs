import { defineConfig } from 'astro/config';
import tailwindcss from '@tailwindcss/vite';
import { readFileSync } from 'node:fs';

/**
 * 站点身份单一出处 = config/site.json（id / name / url / base / repo）。
 * 这里只做「读文件 → 喂给 Astro」，不再写死域名与子路径；
 * serve.py 读同一份文件的 base，保证本地与线上的子路径一致。
 *
 * 绑自定义域名时：改 config/site.json 的 base 为 "/"（或用 SITE_BASE 环境变量临时覆盖），
 * 并把域名写进 public/CNAME。SITE_BASE 仍然优先——CI 切根路径不必改文件。
 */
const site = JSON.parse(readFileSync(new URL('./config/site.json', import.meta.url), 'utf8'));
const base = process.env.SITE_BASE || site.base;

/**
 * v4 之后 `public/data/` 里**全部**是运行期资产：
 *   data/manifest.json、data/index/…（列表索引）、data/{horses,races,persons}/…（一实体一文件）
 * 页面在浏览器里 fetch 它们，所以必须原样进 dist/。
 *
 * v3 时代的分片是构建期原料（import.meta.glob 读），拷进去白白占 41 MB，
 * 所以当时关掉了 Vite 的整目录拷贝、改成按黑名单手工拷 public/。
 * 分片没了，那套机制反而会把真正要用的资产挡在 dist 外面，一并删掉，
 * 恢复 Vite 默认行为（复制整个 public/）。
 */
export default defineConfig({
  site: site.url,
  base,
  // 目录页 /horses/ 与文件页 /horse/?uid= 都存在，结尾斜杠不再统一改写
  trailingSlash: 'ignore',
  // 端口是约定不是偏好：四兄弟站 yunji 9090 / kzn 9091 / jbis-sire-rank-history 9092
  // / racing-calendar 9093，本站在其后固定 9094。
  // 本地预览入口已改为 serve.py（serve.config.json 是端口的唯一出处，带 no-cache + CORS）；
  // 下面两个 port 只影响 `astro dev` / `astro preview` 的兜底行为，别在这里换号。
  server: { port: 9094 },
  preview: { port: 9094 },
  vite: {
    plugins: [tailwindcss()],
  },
});
