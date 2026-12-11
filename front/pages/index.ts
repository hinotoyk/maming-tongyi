/**
 * 首页入口 —— 统计总览，不做跨实体聚合搜索。
 *
 * 首屏只有两份数据：manifest.json（各项计数 + 地区公告数）与 index/recent.json（最近赛事）。
 * 首页不再有输入即查的搜索框：那样每敲一次键都要检索名称索引、再逐条读实体，是整站最重的请求。
 * 检索交给马匹 / 赛事列表页的关键词框，首屏只管"有多少、分布在哪"。
 */
import { mountList } from '../shared/list-view';
import { raceColumns } from '../shared/race-columns';
import { baseUrl, getManifest, loadRecent, rowsAsObjects } from '../shared/data-client';
import { esc } from '../lib/format';

// ── 最近赛事：与赛事列表同列（共用 race-columns），只放 12 行 ──
{
  const root = document.getElementById('recent-list');
  if (root) {
    let rows: Record<string, unknown>[] | null = null;
    mountList({
      root,
      columns: raceColumns,
      pageSize: 12,
      source: {
        total: () => rows?.length ?? 0,
        async page(offset, limit) {
          if (!rows) rows = rowsAsObjects(await loadRecent()) as unknown as Record<string, unknown>[];
          return rows.slice(offset, offset + limit);
        },
      },
      rowHref: (r) => `${baseUrl()}race/?uid=${encodeURIComponent(String(r.uid))}`,
      emptyText: '最近赛事索引未能加载。',
      // 首页「最近赛事」是一屏速览：不摆翻页条，要看更多点上面「全部赛事 →」
      withPager: false,
    });
  }
}

// ── 计数 + 档案构成 + 按地区 ────────────────────────────────────────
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
      document.querySelectorAll<HTMLElement>(`[data-s="${k}"]`).forEach((el) => {
        el.textContent = v;
      });
    };

    set('horses', n(m.counts.horses));
    set('races', n(m.counts.races));
    set('persons', n(m.counts.persons));
    set('names', n(m.counts.names));
    set('curated', n(m.curation.curated));
    set('pending', n(m.curation.pending));
    set('updated', m.updated);

    // 构成条：两段宽度按数量占比分，青绿 = curated，浅灰 = pending
    const all = m.curation.curated + m.curation.pending;
    const curatedPct = all > 0 ? (m.curation.curated / all) * 100 : 0;
    set('ratio', all > 0 ? `${curatedPct.toFixed(1)}%` : '—');
    for (const [key, pct] of [
      ['curated', curatedPct],
      ['pending', all > 0 ? 100 - curatedPct : 0],
    ] as const) {
      const seg = document.querySelector<HTMLElement>(`[data-seg="${key}"]`);
      if (seg) seg.style.width = `${pct}%`;
    }

    const regions = document.getElementById('regions');
    if (!regions) return;
    const list = [...m.curation.regions].sort((a, b) => b.announcements - a.announcements);
    if (!list.length) {
      regions.innerHTML = '<div class="ov-sub">清单里还没有地区数据。</div>';
      return;
    }
    const max = Math.max(...list.map((r) => r.announcements), 1);
    regions.innerHTML = list
      .map((r) => {
        const hr = HORSE_REGION[r.region];
        const ra = RACE_REGION[r.region];
        const url = hr
          ? `${baseUrl()}horses/?r=${encodeURIComponent(hr)}`
          : ra
            ? `${baseUrl()}races/?r=${encodeURIComponent(ra)}`
            : `${baseUrl()}races/`;
        const pct = (r.announcements / max) * 100;
        const pending = r.status !== 'curated' ? ' is-pending' : '';
        return (
          `<div class="regionrow${pending}">` +
          `<a class="region-k" href="${esc(url)}">${esc(r.region)}</a>` +
          `<div class="region-track" aria-hidden="true"><i style="width:${pct.toFixed(1)}%"></i></div>` +
          `<div class="region-v">${n(r.announcements)} 公告</div>` +
          `</div>`
        );
      })
      .join('');
  })
  .catch(() => {
    // 清单拿不到就保持「—」，只在地区块说明原因，不整页白屏
    const regions = document.getElementById('regions');
    if (regions) regions.innerHTML = '<div class="ov-sub">数据未能加载，请刷新重试</div>';
  });
