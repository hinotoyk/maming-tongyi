/**
 * 页面能力表（单一出处）—— 对应 yunji 家族的 front/scripts/features.cjs。
 *
 * 两层分工，别混：
 *   「事实」= front/ 下有没有这个 HTML 文件（pageEntries 扫目录，删页不会让 build 崩）；
 *   「意图」= config/features.json 里这个 cap 是不是 false（缺文件/缺字段 = 启用）。
 *
 * 约束（来自 yunji AGENTS.md §2，本站沿用）：
 *   ① 导航项必须带 data-cap="<id>"，外壳按表过滤，关掉后入口不出现；
 *   ② 页面必须引 /mmt-cap.js（关掉后直连 URL 显示「本站未启用」空态，不是白屏/404）；
 *   ③ 新增页面 = 在 CAPS 登记 + 导航加 data-cap + 页面引 mmt-cap.js。
 * 只能进一步关闭，不能强开依赖缺失的能力。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
export const FRONT = resolve(HERE, '..');
export const ROOT = resolve(FRONT, '..');

/**
 * cap id → 页面文件（相对 front/）+ 导航归属。
 * path 结尾一律带斜杠，与线上 URL 一致；icon = 侧栏导航项左侧的 18px 图标列
 * （yunji 的 nav-item 都有这一列，缺了会让中文直接顶到左边 = 侧栏看起来「不是同一套」）。
 */
export const CAPS = {
  home: { file: 'index.html', url: '', nav: '档案', label: '首页', icon: '🏠' },
  horses: { file: 'horses/index.html', url: 'horses/', nav: '档案', label: '马匹', icon: '🐎' },
  races: { file: 'races/index.html', url: 'races/', nav: '档案', label: '赛事', icon: '🏁' },
  jockeys: { file: 'jockeys/index.html', url: 'jockeys/', nav: '档案', label: '骑手', icon: '🏇' },
  trainers: { file: 'trainers/index.html', url: 'trainers/', nav: '档案', label: '练马师', icon: '🎓' },
  horse: { file: 'horse/index.html', url: 'horse/', nav: '', label: '马匹详情' },
  race: { file: 'race/index.html', url: 'race/', nav: '', label: '赛事详情' },
  person: { file: 'person/index.html', url: 'person/', nav: '', label: '人物详情' },
  editor: { file: 'edit/index.html', url: 'edit/', nav: '编辑', label: '编辑台', icon: '✎' },
};

function readJson(path, fallback) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'));
  } catch {
    return fallback;
  }
}

export const site = readJson(resolve(ROOT, 'config/site.json'), {});
export const features = readJson(resolve(ROOT, 'config/features.json'), {});

/** 能力是否启用：缺文件/缺字段 = 启用（老站与合并过渡期不受影响）。 */
export function enabled(id) {
  const caps = (features && features.caps) || {};
  return caps[id] !== false;
}

/** 目录派生：只登记真实存在的页面文件。返回 [capId]，顺序按 CAPS 声明序。 */
export function existingCaps() {
  return Object.keys(CAPS).filter((id) => {
    try {
      return statSync(resolve(FRONT, CAPS[id].file)).isFile();
    } catch {
      return false;
    }
  });
}

/**
 * Vite 的 rollupOptions.input。key 决定产物路径：
 *   key = ''（首页）→ dist/index.html；key = 'horses/index' → dist/horses/index.html
 * 这样 9 个入口的 URL 形态与 Astro 版**完全一致**（/horses/ 而不是 /horses.html）。
 */
export function pageEntries() {
  const input = {};
  for (const id of existingCaps()) {
    const cap = CAPS[id];
    const key = cap.file.replace(/\.html$/, '').replace(/\/index$/, '/index');
    input[id] = resolve(FRONT, cap.file);
    void key;
  }
  return input;
}

/** 导航（外壳用）：按 nav 分组，过滤掉被关闭的能力。 */
export function navGroups() {
  const order = [];
  const groups = new Map();
  for (const id of existingCaps()) {
    const cap = CAPS[id];
    if (!cap.nav || !enabled(id)) continue;
    if (!groups.has(cap.nav)) {
      groups.set(cap.nav, []);
      order.push(cap.nav);
    }
    groups.get(cap.nav).push({ id, label: cap.label, url: cap.url, icon: cap.icon || '' });
  }
  return order.map((label) => ({ label, items: groups.get(label) }));
}

void readdirSync;
