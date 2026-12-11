/**
 * 首页入口 —— 从 src/pages/index.astro 的 <script> 原样迁出，只改了模块前缀：
 *   ../scripts/* → ../shared/*（Astro 版的目录名在 Vite 版叫 shared，避免和构建脚本混在一起）
 *   ../lib/*    → ../lib/*（同级不动）
 */
import { mountList } from '../shared/list-view';
import { raceColumns } from '../shared/race-columns';
import { baseUrl, getManifest, loadEntity, loadRecent, rowsAsObjects, searchNames } from '../shared/data-client';
import type { SearchHit } from '../shared/data-client';
import { esc, primaryName } from '../lib/format';
import type { Names } from '../lib/types';

// ── 最近赛事：与赛事列表同列（共用 race-columns），只有 20 行，不需要翻页 ──
{
  const root = document.getElementById('recent-list');
  if (root) {
    let rows: Record<string, unknown>[] | null = null;
    mountList({
      root,
      columns: raceColumns,
      pageSize: 20,
      source: {
        total: () => rows?.length ?? 0,
        async page(offset, limit) {
          if (!rows) rows = rowsAsObjects(await loadRecent()) as unknown as Record<string, unknown>[];
          return rows.slice(offset, offset + limit);
        },
      },
      rowHref: (r) => `${baseUrl()}race/?uid=${encodeURIComponent(String(r.uid))}`,
      emptyText: '最近赛事索引未能加载。',
    });
  }
}

// ── 统计条 + 按地区 ────────────────────────────────────────────────
/**
 * 地区链接的目标：先在马匹索引里找同名地区，找不到再去赛事索引，都没有就落到赛事列表。
 *
 * 为什么用表而不是现场读索引：首页为了 13 个地区名去拉 1.9 MB 的马匹索引不值当；
 * 这张表的键取自 `data/index/horses/*.json` 与 `races.json` 的实际取值（2026-12 导出版本），
 * 地区口径变化时同步更新。即便表过时，落到的列表页对未知 `?r=` 只会显示空态，不会 404。
 */
const HORSE_REGION: Record<string, string> = {
  日本: '日本',
  法国: '法国',
  南非: '南非',
  韩国: '韩国',
  '澳洲/新西兰': '澳洲',
  '英国/爱尔兰': '英国',
  '美国/加拿大': '美国',
  '德国/欧洲其他': '德国',
};
const RACE_REGION: Record<string, string> = {
  日本: '日本',
  法国: '法国',
  南非: '南非',
  韩国: '韩国',
  新加坡: '新加坡',
  南美: '南美',
  '澳洲/新西兰': '澳洲',
  '英国/爱尔兰': '英国',
  '美国/加拿大': '美国',
  '德国/欧洲其他': '德国',
  '中东（杜拜/沙特）': '阿联酋',
  香港: '中国香港',
};

getManifest()
  .then((m) => {
    const n = (v: number) => v.toLocaleString('zh-CN');
    const set = (k: string, v: string) => {
      const el = document.querySelector<HTMLElement>(`[data-s="${k}"]`);
      if (el) el.textContent = v;
    };
    set('horses', n(m.counts.horses));
    set('races', n(m.counts.races));
    set('persons', n(m.counts.persons));
    set('names', n(m.counts.names));
    set('curated', n(m.curation.curated));
    set('pending', n(m.curation.pending));

    const regions = document.getElementById('regions');
    if (regions) {
      regions.innerHTML = m.curation.regions
        .map((r) => {
          const hr = HORSE_REGION[r.region];
          const ra = RACE_REGION[r.region];
          const url = hr
            ? `${baseUrl()}horses/?r=${encodeURIComponent(hr)}`
            : ra
              ? `${baseUrl()}races/?r=${encodeURIComponent(ra)}`
              : `${baseUrl()}races/`;
          return `<a class="chip chip-link" href="${esc(url)}">${esc(r.region)} <b>${r.announcements}</b></a>`;
        })
        .join('');
    }
  })
  .catch(() => {
    const regions = document.getElementById('regions');
    if (regions) regions.innerHTML = '<span class="chip">数据未能加载，请刷新重试</span>';
  });

// ── 全局搜索：跨三类实体，下拉最多 20 条 ───────────────────────────
const gq = document.getElementById('gq') as HTMLInputElement | null;
const gsug = document.getElementById('gsug') as HTMLDivElement | null;

if (gq && gsug) {
  let hits: SearchHit[] = [];
  let active = -1;
  let seq = 0;
  let timer: number | undefined;

  const hitHref = (h: SearchHit) => {
    const dir = h.kind === 'person' ? 'person' : h.kind === 'race' ? 'race' : 'horse';
    return `${baseUrl()}${dir}/?uid=${encodeURIComponent(h.uid)}`;
  };
  // 人物索引里的 uid 以 j-/t- 开头（骑手 / 练马师），据此给出准确的角色标签
  const kindLabel = (h: SearchHit) =>
    h.kind === 'horse' ? '马匹' : h.kind === 'race' ? '赛事' : h.uid.startsWith('t-') ? '练马师' : '骑手';

  const close = () => {
    gsug.hidden = true;
    active = -1;
  };

  const mark = (i: number) => {
    const items = [...gsug.querySelectorAll<HTMLElement>('.gsug-item')];
    if (!items.length) return;
    active = (i + items.length) % items.length;
    items.forEach((el, k) => el.classList.toggle('on', k === active));
    items[active]?.scrollIntoView({ block: 'nearest' });
  };

  async function suggest(): Promise<void> {
    const text = gq!.value.trim();
    const my = ++seq;
    if (!text) {
      gsug!.innerHTML = '';
      close();
      return;
    }
    let found: SearchHit[];
    try {
      found = await searchNames(text, 20);
    } catch {
      return;
    }
    if (my !== seq) return;

    hits = found;
    active = -1;
    if (!found.length) {
      gsug.innerHTML = '<div class="gsug-empty">没有匹配的名称，换个写法试试</div>';
      gsug.hidden = false;
      return;
    }
    // 搜索索引只存 uid，名称要读实体文件；先占位，解析出来的逐条替换
    gsug.innerHTML = found
      .map(
        (h, i) =>
          `<a class="gsug-item" role="option" href="${esc(hitHref(h))}" data-i="${i}">` +
          `<span class="gsug-kind k-${h.kind}">${esc(kindLabel(h))}</span>` +
          `<span class="gsug-name" data-nm>${esc(h.uid)}</span></a>`,
      )
      .join('');
    gsug.hidden = false;

    found.forEach((h, i) => {
      void loadEntity(h.kind, h.uid)
        .then((e) => {
          if (my !== seq) return;
          const el = gsug.querySelector<HTMLElement>(`[data-i="${i}"] [data-nm]`);
          if (el && e) el.textContent = primaryName((e as { names: Names }).names);
        })
        .catch(() => {
          // 单条读失败就保留 uid 占位，不影响其余结果
        });
    });
  }

  gq.addEventListener('input', () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => void suggest(), 200);
  });

  gq.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      const target = hits[active >= 0 ? active : 0];
      if (target) {
        e.preventDefault();
        location.href = hitHref(target);
      }
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      mark(active + 1);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      mark(active - 1);
    } else if (e.key === 'Escape') {
      close();
    }
  });

  document.getElementById('gbtn')?.addEventListener('click', () => {
    const target = hits[active >= 0 ? active : 0];
    if (target) location.href = hitHref(target);
    else void suggest();
  });

  // 点空白处收起下拉；点下拉里的项交给 <a> 自己跳转
  document.addEventListener('click', (e) => {
    const t = e.target as Node;
    if (t === gq || gsug.contains(t)) return;
    close();
  });
}
