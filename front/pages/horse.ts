/**
 * 马匹详情页入口 —— 从 src/pages/horse/index.astro 的 <script> 原样迁出，只改了模块前缀：
 *   ../scripts/* → ../shared/*
 *   ../lib/*    → ../lib/*（同级不动）
 */
import { baseUrl, getManifest, loadEntity } from '../shared/data-client';
import { esc, fmtDate, nameCols, primaryName } from '../lib/format';
import { queryUid, renderLoadError, renderPlaceholder, revealApp, setDocTitle } from '../shared/detail';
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

  const pedRight = ped ? (ped.fno ? `JBIS · ${esc(ped.fno)}` : 'JBIS') : '未接入';

  let pedBlock: string;
  if (ped && ped.tree) {
    pedBlock =
      renderInfo([
        { k: '父', v: esc(ped.sire || '—') },
        { k: '母', v: esc(ped.dam || '—') },
        { k: '父父', v: esc(ped.siresire || '—') },
        { k: '母父', v: esc(ped.damsire || '—') },
        {
          k: 'JBIS',
          v: ped.jbis_id
            ? `<a href="https://www.jbis.or.jp/horse/${esc(ped.jbis_id)}/" target="_blank" rel="noopener">${esc(ped.jbis_id)}</a>`
            : '—',
          r: ped.fetched_at ? `${esc(ped.fetched_at)} 抓取` : '',
        },
      ]) +
      renderPedigree(ped, {
        name: h.names.original || primaryName(h.names),
        sex: h.sex,
        birthYear: ped.birth_year ?? h.birth_year,
        color: h.color,
      }) +
      `<div class="srcnote">` +
      `血统图按传统 5 代表画：本体在最左、父系占上半、母系占下半，每代五分向下切；牡浅蓝、牝浅粉，` +
      `空位画斜纹。1–3 代带毛色与 JBIS 直链，四、五代替换马不在本站建条目，点开即 JBIS 原页；` +
      `名字保持 JBIS 原样，不转写、不按罗马字反推假名。` +
      `</div>`;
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

  const rows = h.entries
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
      return (
        `<tr>` +
        `<td>${fmtDate(e.ad ?? null)}</td>` +
        `<td>${raceCell}</td>` +
        `<td class="kind">公告名单 · ${e.no ?? '—'} 号</td>` +
        `<td>${src}</td>` +
        `</tr>`
      );
    })
    .join('');

  return (
    `<div class="crumb">` +
    `<a href="${esc(base)}">名称档案</a><span>/</span>` +
    `<a href="${esc(listHref)}">马匹</a><span>/</span>${esc(primaryName(h.names))}` +
    `</div>` +
    (pending
      ? `<div class="warn"><span class="warn-i">!</span><div>` +
        `<b>本区译名未纳入维护。</b>` +
        `${esc(h.country)}马只保留公告里的港译与拉丁原名，不生成自译、不接血统；事实字段与出处照常记录。` +
        `</div></div>`
      : '') +
    `<div class="sec">名称 · <span class="en">NAMES</span>` +
    `<span class="sec-right">${pending ? '<span class="lv lv-l3">待确认</span>' : '<span class="lv lv-l1">已确定</span>'}</span>` +
    `</div>` +
    renderNames(cols) +
    renderAliases(h.names) +
    `<div class="sec">档案 · <span class="en">PROFILE</span></div>` +
    renderInfo(facts) +
    `<div class="sec">血统 · <span class="en">PEDIGREE</span>` +
    `<span class="sec-right">${pedRight}</span></div>` +
    pedBlock +
    `<div class="sec">出处记录 · <span class="en">SOURCES</span>` +
    `<span class="sec-right">${h.entries.length} 场公告</span></div>` +
    `<div class="card"><table>` +
    `<thead><tr>` +
    `<th style="width:112px">公告日</th><th>赛事</th>` +
    `<th style="width:120px">出现形式</th><th style="width:132px">原件</th>` +
    `</tr></thead>` +
    `<tbody>${rows || '<tr><td colspan="4" class="nores">暂无公告记录。</td></tr>'}</tbody>` +
    `</table></div>` +
    `<div class="srcnote">` +
    `这里只记「这匹马出现在哪份公告」，不做赛果、名次与生涯统计——战绩维护是后续阶段的事，现在留空比填占位数字更可信。` +
    `</div>`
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
