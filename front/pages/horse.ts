/**
 * 马匹详情页入口 —— 从 src/pages/horse/index.astro 的 <script> 原样迁出，只改了模块前缀：
 *   ../scripts/* → ../shared/*
 *   ../lib/*    → ../lib/*（同级不动）
 */
import { baseUrl, getManifest, loadEntity } from '../shared/data-client';
import { esc, fmtDate, nameCols, primaryName } from '../lib/format';
import { queryUid, renderBack, renderLoadError, renderPlaceholder, revealApp, setDocTitle } from '../shared/detail';
import { renderAliases } from '../shared/render/aliases';
import { renderInfo } from '../shared/render/info';
import { renderNames } from '../shared/render/names';
import { renderPedigree } from '../shared/render/pedigree';
import type { HorseView } from '../shared/render/types';

const root = document.getElementById('app');
const base = baseUrl();
const listHref = `${base}horses/`;

/**
 * 出生日期：JBIS 给到日就写日，只有年就写「年生」，都没有留空——
 * 不按年龄倒推具体日期（那是编数据）。
 */
function birthText(h: HorseView): string {
  const d = h.pedigree?.birth_date ?? h.birth_date;
  if (d) return fmtDate(d);
  if (h.birth_year) return `${h.birth_year} 年生`;
  return '—';
}

function renderHorse(h: HorseView): string {
  const ped = h.pedigree;
  const pending = h.curation === 'pending';
  const cols = nameCols(h.names);

  // 档案只留三行：产地 / 性别 / 出生日期。
  // 练马师、骑手、本场号位是「某一场」的事实，不是马的属性，放在赛事的名单里看。
  const facts = [
    {
      k: '产地',
      v: `${esc(h.country)}${h.origin ? ` <span class="orig${h.origin === 'JPN' ? ' orig-jp' : ''}">${esc(h.origin)}</span>` : ''}`,
    },
    {
      k: '性别',
      // 配色与血统图一致：牡蓝、牝粉，一眼对上格子
      v: h.sex_cn ? `<span class="sex ${h.sex === 'F' ? 'sex-f' : 'sex-m'}">${esc(h.sex_cn)}</span>` : '—',
      r: h.color ? esc(h.color) : '',
    },
    { k: '出生日期', v: birthText(h) },
  ];

  // JBIS 直链挂在「档案」区块标题右侧，形制照抄 yunji 的档案外链小链接：
  // 自托管官方 favicon（front/public/favicons/jbis.png → 构建后位于站点根）+「JBIS」+ 弱化 ↗。
  // **不显示编号**：jbis_id（0001321488）是内部主键，读者要的是「去 JBIS 看这匹马」，
  // 10 位数字只让这一行变重；FNo（A13）另有去处——血统图上方那行小字。
  const jbisChip = ped?.jbis_id
    ? `<a class="seclink" href="https://www.jbis.or.jp/horse/${esc(ped.jbis_id)}/" target="_blank" rel="noopener" title="在新标签打开 JBIS 档案页">` +
      `<img class="seclink-ico" src="${base}favicons/jbis.png" alt="" width="14" height="14" loading="lazy" onerror="this.style.display='none'">` +
      `JBIS<span class="seclink-ar" aria-hidden="true">↗</span></a>`
    : '';
  // 血统区块右侧只在「这匹马没有血统档案」时说话；有档案时图上方的 FNo / クロス 已经够了
  const pedRight = ped ? '' : '未接入';

  let pedBlock: string;
  if (ped && ped.tree) {
    // 血统区只留一张图。原来前面还有一张 父/母/父父/母父/JBIS 的 renderInfo 小表，
    // 2026-12-12 删掉：这四项就是图里第 1、2 代的头两格，表格等于把同一份数据再抄一遍。
    // JBIS 的行号与直链改由区块标题右侧的 .seclink 承担（见 pedRight）。
    pedBlock = renderPedigree(ped);
  } else {
    pedBlock =
      `<div class="empty">` +
      `<b>${pending ? '本区暂不维护血统' : 'JBIS 待补全'}</b>` +
      (pending
        ? '非日本籍马匹的 pedigree 字段与日本马同形，扩区时回填数据即可，页面自动展开，不需要改模板。'
        : '日本籍马匹按 JBIS 检索页 → 基本情報页 → 5 代血統页逐匹补全（10 秒一匹，排队跑）。抓取未完成时留空，不按罗马字反推假名。') +
      // 进度数字来自 manifest，数据每周重导，不在模板里写死
      (!pending ? `<div class="srcnote" data-ped-progress style="margin-top:8px">补全进度：读取中…</div>` : '') +
      `</div>`;
  }

  // 公告日升序（最早→最晚）。数据里的顺序是「按赛事 uid」来的——同一个赛事日的几份公告
  // 挨在一起，日期却是跳的（2020.11.26 排在 2020.10.24 前面）。这一列既叫「出处记录」，
  // 读者就是按时间线回看这匹马出现在哪几场，所以按 ad 排，缺日期的排最后。
  const rows = [...h.entries]
    .sort((a, b) => {
      const x = a.ad ?? '';
      const y = b.ad ?? '';
      if (!x) return y ? 1 : 0;
      if (!y) return -1;
      return x.localeCompare(y);
    })
    .map((e) => {
      // 原件列：有存档指回放，没存档给该场公告的**原站**地址并标「未存档」。
      // 两者都没有（极少：公告页已下线）才写死一句话，不渲染成错误。
      const src = e.a
        ? `<a href="${esc(e.a)}" target="_blank" rel="noopener">存档 ↗</a>`
        : e.au
          ? `<a href="${esc(e.au)}" target="_blank" rel="noopener">原站 ↗</a>` +
            '<span class="dim"> · 未存档</span>'
          : '原件未存档';
      const raceCell = e.rn
        ? `<a href="${base}race/?uid=${encodeURIComponent(e.race_uid)}">${esc(e.rn)}</a>`
        : '—';
      // 窄屏卡片（mobile.css 的 .mbcards）：一行 = 一张卡。赛事名当标题（它才是这一行
      // 的可点主体，与列表页「首列 = 标题」同一口径）；公告日 / 出现形式 两项并排；
      // 原件（外链 + 「未存档」标注）通栏，长链接不许被挤进半格。
      return (
        `<tr>` +
        `<td data-label="公告日">${fmtDate(e.ad ?? null)}</td>` +
        `<td class="mb-title">${raceCell}</td>` +
        `<td class="kind" data-label="出现形式">公告名单 · ${e.no ?? '—'} 号</td>` +
        `<td class="mb-full" data-label="原件">${src}</td>` +
        `</tr>`
      );
    })
    .join('');

  // 出处记录：有公告的马照旧逐场列（公告日 → 赛事 → 出现形式 → 原件）。
  // 没有公告的不是「查无出处」：核对台选中导入的历史马（data-src/legacy-horse-seed.csv，1,287 匹）
  // 本来就不在赛马会公告里，出处是网络公开资料——右注与正文直接写明「数据来源于网络」，
  // 不摆一张四列空表（公告日/赛事/出现形式/原件）去说「暂无公告记录」。
  // 当前数据里 entries 为空 ⇔ 这批历史马（1,287/1,287 已核对）；以后若有其它来源的无公告马，
  // 要先在实体上补出处字段，不能再靠 entries 为空推断。
  const sourcesBlock = rows
    ? `<div class="sec">出处记录 · <span class="en">SOURCES</span>` +
      `<span class="sec-right">${h.entries.length} 场公告</span></div>` +
      // mbcards = 窄屏一行一卡的开关（styles/mobile.css 只认这个 class，桌面无任何规则）
      `<div class="card mbcards"><table>` +
      `<thead><tr>` +
      `<th style="width:112px">公告日</th><th>赛事</th>` +
      `<th style="width:120px">出现形式</th><th style="width:132px">原件</th>` +
      `</tr></thead>` +
      `<tbody>${rows}</tbody>` +
      `</table></div>`
    : `<div class="sec">出处记录 · <span class="en">SOURCES</span>` +
      `<span class="sec-right">数据来源于网络</span></div>` +
      `<div class="empty"><b>数据来源于网络</b>该马匹暂无赛马会公告记录，档案整理自维基百科、WPStud 等网络公开资料。</div>`;

  return (
    renderBack(listHref, '返回马匹') +
    `<div class="crumb">` +
    `<a href="${esc(base)}">名称档案</a><span>/</span>` +
    `<a href="${esc(listHref)}">马匹</a><span>/</span>${esc(primaryName(h.names))}` +
    `</div>` +
    (pending
      ? `<div class="warn"><span class="warn-i">!</span><div>` +
        `<b>本区译名未纳入血统验证。</b>` +
        `${esc(h.country)}马只保留公告里的港译与拉丁原名` +
        `</div></div>`
      : '') +
    `<div class="sec">名称 · <span class="en">NAMES</span>` +
    `<span class="sec-right">${pending ? '<span class="lv lv-l3">待确认</span>' : '<span class="lv lv-l1">已确定</span>'}</span>` +
    `</div>` +
    renderNames(cols) +
    renderAliases(h.names) +
    // JBIS 紧跟标题（不推到最右）：它是给「档案」这一节配的出口，与标题同一口气读完；
    // 推到行尾会变成左右两个焦点，读者先看到远处的图标才回头找它属于哪一节。
    `<div class="sec">档案 · <span class="en">PROFILE</span>${jbisChip}</div>` +
    renderInfo(facts) +
    `<div class="sec">血统 · <span class="en">PEDIGREE</span>` +
    (pedRight ? `<span class="sec-right">${pedRight}</span>` : '') +
    `</div>` +
    pedBlock +
    sourcesBlock
  );
}

async function mount(uid: string): Promise<void> {
  if (!root) return;
  let h: HorseView | null;
  try {
    h = await loadEntity<HorseView>('horse', uid);
  } catch {
    // 404 之外（断网 / 数据重导）不能吞成「条目不存在」，否则最难查
    root.innerHTML = renderLoadError();
    revealApp();
    return;
  }
  if (!h) {
    root.innerHTML = renderPlaceholder({ kindCn: '马匹', listHref, uid });
    revealApp();
    return;
  }
  root.innerHTML = renderHorse(h);
  revealApp();
  setDocTitle(h.names);

  // 血统未接入时的进度条：manifest 已在本次取数中拉过（缓存命中），这里直接读
  if (!h.pedigree && h.curation !== 'pending') {
    void getManifest()
      .then((m) => {
        const el = root?.querySelector('[data-ped-progress]');
        if (el) el.textContent = `补全进度：${m.counts.pedigree} / ${m.curation.curated} 匹日本马已接血统图。`;
      })
      .catch(() => {
        /* 读不到就保留「读取中…」，不影响正文 */
      });
  }
}

const uid = queryUid();
if (!uid) {
  if (root) {
    root.innerHTML = renderPlaceholder({ kindCn: '马匹', listHref, uid });
    revealApp();
  }
} else {
  void mount(uid);
}
