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

// ── 最近赛事：与赛事列表同列（共用 race-columns），只放 8 行 ──
// 8 行 + 页内紧凑刻度（index.html 的首页样式）让桌面首页收在一屏内，不出现竖向滚动条；
// 窄屏卡片的排法（赛事名当标题、其余五列两栏落格）也在这份列定义里，首页不另抄一套。
{
  const root = document.getElementById('recent-list');
  if (root) {
    let rows: Record<string, unknown>[] | null = null;
    mountList({
      root,
      columns: raceColumns,
      pageSize: 8,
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
// 四格：马匹 / 赛事 / 骑手 / 练马师。每格只有一个数字，不挂副标题。
// 骑手与练马师的计数来自产物侧 manifest 的 roles（s6c 派生），真源 manifest 没有这个字段。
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
    if (typeof m.roles?.jockey === 'number') set('jockeys', n(m.roles.jockey));
    if (typeof m.roles?.trainer === 'number') set('trainers', n(m.roles.trainer));
  })
  .catch(() => {
    // 清单拿不到就保持「—」，不整页白屏
  });
