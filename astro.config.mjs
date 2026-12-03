import { defineConfig } from 'astro/config';
import tailwindcss from '@tailwindcss/vite';
import { copyFileSync, existsSync, mkdirSync, readdirSync, rmSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

// 项目页部署在 https://hinotoyk.github.io/maming-tongyi/ 的子路径下。
// 绑自定义域名后：把 SITE_BASE 设为 '/'，并在 public/CNAME 写入域名。
const base = process.env.SITE_BASE || '/maming-tongyi/';

const PUBLIC_DIR = fileURLToPath(new URL('./public', import.meta.url));

/**
 * 只服务构建期的目录，不进部署产物。
 *
 * 实体分片是 SSG 的**原料**：src/lib/data.ts 用 `import.meta.glob(..., { eager: true })`
 * 在构建期一次读进来，生成 2.8 万个静态页；客户端从头到尾只 fetch
 * `data/search/rows.json` 与 `data/search/all.json`，从不请求分片。
 *
 * 但 public/ 是「原样拷贝」目录——分片躺在里面就会被整个塞进 dist/（41 MB）。
 * 所以关掉 Vite 的整目录拷贝，改由本文件按黑名单手工拷。
 */
const BUILD_ONLY = ['data/horses', 'data/races', 'data/persons'];

function copyPublic(outDir, logger) {
  if (!existsSync(PUBLIC_DIR)) return;
  // 上一次构建（旧配置）可能已经把分片拷进 dist，先清掉，免得下面的断言误报
  for (const rel of BUILD_ONLY) rmSync(join(outDir, rel), { recursive: true, force: true });

  let files = 0;
  let bytes = 0;
  const walk = (rel) => {
    for (const name of readdirSync(join(PUBLIC_DIR, rel))) {
      const r = rel ? `${rel}/${name}` : name;
      if (BUILD_ONLY.includes(r)) continue;
      const abs = join(PUBLIC_DIR, r);
      const st = statSync(abs);
      if (st.isDirectory()) {
        walk(r);
        continue;
      }
      mkdirSync(dirname(join(outDir, r)), { recursive: true });
      copyFileSync(abs, join(outDir, r));
      files += 1;
      bytes += st.size;
    }
  };
  walk('');
  logger.info(`public → dist：${files} 个文件 ${(bytes / 1e6).toFixed(1)} MB（跳过 ${BUILD_ONLY.join('、')}）`);
}

export default defineConfig({
  site: 'https://hinotoyk.github.io',
  base,
  trailingSlash: 'ignore',
  // 端口是约定不是偏好：四兄弟站 yunji 9090 / kzn 9091 / jbis-sire-rank-history 9092
  // / racing-calendar 9093，本站在其后固定 9094。这里的 server.port 是唯一出处；
  // 端口被占用时直接报错退出，不要改成自动顺延（跨站引用会静默失配）。
  server: { port: 9094 },
  preview: { port: 9094 },
  vite: {
    plugins: [tailwindcss()],
    // 关掉 Vite 对 public/ 的整目录拷贝，交给下面 astro:build:done 手工处理
    build: { copyPublicDir: false },
  },
  integrations: [
    {
      name: 'public-minus-shards',
      hooks: {
        'astro:build:done': ({ dir, logger }) => {
          const out = fileURLToPath(dir);
          copyPublic(out, logger);
          // 一旦跳过逻辑写错，分片会悄悄回到产物里（体积翻 4 倍）。让它响。
          for (const rel of BUILD_ONLY) {
            if (existsSync(join(out, rel))) {
              throw new Error(`${rel}/ 不该进部署产物：检查 astro.config.mjs 的 BUILD_ONLY`);
            }
          }
        },
      },
    },
  ],
});
