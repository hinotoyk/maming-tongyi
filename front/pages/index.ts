/**
 * 首页入口 —— 统计总览，不做跨实体聚合搜索。
 *
 * 首屏只有两份数据：manifest.json（各项计数 + 人物按角色计数）与 index/recent.json（最近赛事）。
 * 首页不再有输入即查的搜索框：那样每敲一次键都要检索名称索引、再逐条读实体，是整站最重的请求。
 * 检索交给马匹 / 赛事列表页的关键词框，首屏只管"有多少、怎么构成"。
 */
import { mountList } from '../shared/list-view';
import { raceColumns } from '../shared/race-columns';
import { baseUrl, getManifest, loadRecent, rowsAsObjects } from '../shared/data-client';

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

// ── 计数 ──────────────────────────────────────────────────────────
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
    set('names', n(m.counts.names));
    // data-s="curated" 只剩马匹卡副标题那一处（「含日本籍 N 匹已逐条核对」）
    set('curated', n(m.curation.curated));

    // 人物：清单里带了按角色的派生计数（roles 是产物侧字段，真源 manifest 没有）就分开列，
    // 否则退化成只显示合计 —— 绝不摆两个「—」。
    const jockeys = m.roles?.jockey;
    const trainers = m.roles?.trainer;
    const split = document.getElementById('persons-split');
    if (split && typeof jockeys === 'number' && typeof trainers === 'number') {
      set('jockeys', n(jockeys));
      set('trainers', n(trainers));
      split.style.display = 'flex';
      document.querySelectorAll<HTMLElement>('[data-s="persons"]').forEach((el) => {
        el.style.display = 'none';
      });
    } else {
      set('persons', n(m.counts.persons));
    }
  })
  .catch(() => {
    // 清单拿不到就保持「—」，不整页白屏
  });
