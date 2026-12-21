/**
 * 赛事详情页入口 —— 从 src/pages/race/index.astro 的 <script> 原样迁出，只改了模块前缀：
 *   ../scripts/* → ../shared/*
 *   ../lib/*    → ../lib/*（同级不动）
 */
import { baseUrl, loadEntity } from '../shared/data-client';
import { esc, fmtDate, nameCols, primaryName } from '../lib/format';
import { queryUid, renderBack, renderLoadError, renderPlaceholder, revealApp, setDocTitle } from '../shared/detail';
import { renderAliases } from '../shared/render/aliases';
import { renderInfo } from '../shared/render/info';
import { renderNames } from '../shared/render/names';
import type { RaceAnnouncementView, RaceEntry, RaceView } from '../shared/render/types';

const root = document.getElementById('app');
const base = baseUrl();
const listHref = `${base}races/`;

/** 赛事名单只给 M/F/G 三个码，中文按马档案同一套口径（雄 / 雌 / 骟） */
const SEX_CN: Record<string, string> = { M: '雄', F: '雌', G: '骟' };

/** 公告类型的短标签（从公告标题派生，标题本身仍完整显示） */
function annKind(title: string): string {
  const t = (title || '').replace(/\s+/g, '');
  if (/報名/.test(t) && !/(宣佈|出賽|獲選)/.test(t)) return '報名表';
  if (/獲選/.test(t)) return '獲選名單';
  if (/(宣佈|出賽|排位)/.test(t)) return '出賽表';
  return '公告名單';
}

function sexCell(sex: string | null): string {
  const cn = sex ? SEX_CN[sex] : '';
  if (!cn) return '—';
  const cls = sex === 'F' ? 'sex sex-f' : sex === 'M' ? 'sex sex-m' : 'sex';
  return `<span class="${cls}">${cn}</span>`;
}

const TABLE_HEAD =
  '<thead><tr>' +
  '<th style="width:64px" class="num">号</th><th style="width:64px" class="num">排位</th><th>马名</th>' +
  '<th style="width:132px">骑师</th><th style="width:140px">练马师</th>' +
  '<th style="width:76px" class="num">磅重</th><th style="width:62px" class="num">评分</th>' +
  '<th style="width:56px">性别</th><th style="width:56px" class="num">年龄</th>' +
  '</tr></thead>';

function renderEntryRows(entries: RaceEntry[]): string {
  if (!entries.length) {
    return '<tr><td colspan="9" class="nores mb-full">公告里没有名单行。</td></tr>';
  }
  return entries
    .map((e) => {
      const horse = e.horse_uid
        ? `<a href="${base}horse/?uid=${encodeURIComponent(e.horse_uid)}">${esc(e.hn || '—')}</a>`
        : '—';
      const jockey = e.jockey_uid
        ? `<a href="${base}person/?uid=${encodeURIComponent(e.jockey_uid)}">${esc(e.jn || '—')}</a>`
        : '—';
      const trainer = e.trainer_uid
        ? `<a href="${base}person/?uid=${encodeURIComponent(e.trainer_uid)}">${esc(e.tn || '—')}</a>`
        : '—';
      // 减磅 / 超磅按公告写法：-3 → (-3)，+1 → (+1)；未标就不加括号
      const claim =
        typeof e.claim === 'number'
          ? `<span class="orig">(${e.claim > 0 ? '+' : ''}${e.claim})</span>`
          : '';
      // data-label = 窄屏卡片的列名（styles/mobile.css 的 .mbcards 只认这个属性）；
      // 马名当卡片标题（mb-title 通栏、无列名、order:-2 排到最前）。DOM 顺序不动：
      // 号|排位、骑师|练马师、磅重|评分、性别|年龄 正好落进两列栅格的两两成对。
      return (
        `<tr>` +
        `<td class="num" data-label="号" style="font-weight:600">${e.no ?? '—'}</td>` +
        `<td class="num" data-label="排位">${e.draw ?? '—'}</td>` +
        `<td class="mb-title" data-label="马名">${horse}</td>` +
        `<td data-label="骑师">${jockey}</td>` +
        `<td data-label="练马师" style="color:var(--color-muted-foreground)">${trainer}</td>` +
        `<td class="num" data-label="磅重">${e.lb ?? '—'}${claim}</td>` +
        `<td class="num" data-label="评分">${e.rating ?? '—'}</td>` +
        `<td data-label="性别">${sexCell(e.sex)}</td>` +
        `<td class="num" data-label="年龄">${e.age ?? '—'}</td>` +
        `</tr>`
      );
    })
    .join('');
}

function renderRace(r: RaceView): string {
  const cols = nameCols(r.names);
  const gradeCls = r.grade ? `grade-${r.grade.toLowerCase()}` : 'grade-open';
  const anns: RaceAnnouncementView[] = Array.isArray(r.announcements) ? r.announcements : [];
  const multi = anns.length > 1;
  const dates = Array.from(new Set(anns.map((a) => a.announce_date).filter(Boolean)));
  const dateText = dates.length ? dates.map((d) => fmtDate(d)).join(' · ') : fmtDate(r.announce_date);

  // 六行全部来自公告表头：赛期 / 级别 / 马场 / 途程·场地类型 / 场次 / 公告日
  const facts = [
    { k: '赛期', v: `${fmtDate(r.race_date)}${r.race_time ? ` · ${esc(r.race_time)}` : ''}`, r: '公告表头' },
    {
      k: '级别',
      v: r.grade ? `<span class="grade ${esc(gradeCls)}">${esc(r.grade)}</span>` : '—',
      r: r.grade_cn ? esc(r.grade_cn) : '',
    },
    { k: '马场', v: esc(r.course || r.venue || '—'), r: r.venue_country ? esc(r.venue_country) : '' },
    { k: '途程', v: `${esc(r.distance || '—')} · ${esc(r.surface || '—')}`, r: '公告表头' },
    { k: '场次', v: esc(r.session || '—') },
    {
      k: '公告日',
      v: esc(dateText),
      r: multi ? `${anns.length} 篇公告 · 并集 ${r.entries.length} 匹` : `${r.entries.length} 匹名单`,
    },
  ];

  // 来源：优先 Internet Archive 快照（回放地址不会随原站改版失效），没有快照就退回
  // **原站直链**并标注「未存档」。站内不转载公告正文（只记事实字段），外链只是出处指引——
  // 2026-12 之前这里只肯渲染回放地址，结果没存档的场次整行只剩「原件未存档」，用户看不到出处。
  const srcLink = (url: string, label: string, title?: string): string =>
    `<a href="${esc(url)}" title="${esc(title || url)}" target="_blank" rel="noopener">${label} ↗</a>`;
  /** 一行的「值 + 右侧说明」：存档优先，其次原站，两者都没有才说没出处。
   *  说明只留短标注——390px 下一行要同时放「行名 · 值 · 出处」，长句会把箭头挤到第二行。 */
  const srcCell = (url: string, archived: string, label: string, missing: string) => {
    if (archived) return { v: srcLink(archived, label), r: 'Internet Archive' };
    if (url) return { v: srcLink(url, '原站链接'), r: '未存档' };
    return { v: '<span class="lv lv-l3">无出处</span>', r: missing };
  };

  // 按公告分表：一篇公告一个可折叠区块，按公告日升序（報名表在前、正式出賽表在后）。
  // 同一匹马在多篇公告都出现时，两边的表里都会出现（原表逐篇保留，不拿并集去重）。
  const renderAnnouncement = (a: RaceAnnouncementView): string => {
    const art = a.source?.article;
    const att = a.source?.attachment;
    const srcParts: string[] = [];
    if (art?.url) {
      srcParts.push(srcLink(art.url, '原站'));
      if (art.archive_url) srcParts.push(srcLink(art.archive_url, '存档回放'));
      else srcParts.push('<span class="ann-note">未存档</span>');
    }
    if (att?.url) {
      const name = att.url.split('/').pop() || '名单附件';
      srcParts.push(srcLink(att.archive_url || att.url, '名单附件', name));
    }
    if (!srcParts.length) srcParts.push('<span class="lv lv-l3">无出处</span>');
    return (
      `<details class="ann-group" open>` +
      `<summary class="ann-head">` +
      `<span class="ann-date">${esc(fmtDate(a.announce_date))}</span>` +
      `<span class="ann-kind">${esc(annKind(a.title))}</span>` +
      `<span class="ann-title" title="${esc(a.title)}">${esc(a.title || '未命名公告')}</span>` +
      `<span class="ann-count">${a.entries.length} 匹</span>` +
      `<span class="ann-chev" aria-hidden="true">▾</span>` +
      `</summary>` +
      `<div class="ann-body">` +
      `<div class="ann-src"><span class="ann-src-k">出处</span>${srcParts.join('<span class="ann-dot">·</span>')}</div>` +
      `<div class="card mbcards"><table>${TABLE_HEAD}<tbody>${renderEntryRows(a.entries)}</tbody></table></div>` +
      `</div>` +
      `</details>`
    );
  };

  const entriesBlock = anns.length
    ? anns.map(renderAnnouncement).join('')
    : `<div class="card mbcards"><table>${TABLE_HEAD}<tbody>${renderEntryRows(r.entries)}</tbody></table></div>`;

  const sourceRows: { k: string; v: string; r?: string }[] = [];
  if (anns.length) {
    for (const a of anns) {
      const art = a.source?.article;
      const att = a.source?.attachment;
      const dateTag = multi ? `${fmtDate(a.announce_date)} · ` : '';
      const artCell = srcCell(art?.url ?? '', art?.archive_url ?? '', '公告原件', '无地址');
      sourceRows.push({ k: '公告原件', v: artCell.v, r: `${dateTag}${artCell.r}` });
      if (att?.url || att?.archive_url) {
        const attCell = srcCell(att?.url ?? '', att?.archive_url ?? '', '名单附件', '无附件');
        // 右侧说明换成文件名：附件本身不对外分发，只有公告页/存档页是可点的。
        // 附件名最长 68 字符、且没有空格可断行 —— 390px 下只给前 19 个字符，全名进 title。
        const fileName = att?.url ? att.url.split('/').pop() ?? '' : '';
        const shown = fileName.length > 20 ? `${fileName.slice(0, 19)}…` : fileName;
        sourceRows.push({
          k: '名单附件',
          v: attCell.v,
          r: `${dateTag}${shown ? `<span title="${esc(fileName)}">${esc(shown)}</span>` : attCell.r}`,
        });
      }
    }
  } else {
    const art = r.source?.article;
    const att = r.source?.attachment;
    const fileName = att?.url ? att.url.split('/').pop() ?? '' : '';
    sourceRows.push({ k: '公告原件', ...srcCell(art?.url ?? '', art?.archive_url ?? '', '公告原件', '无地址') });
    if (att?.url || att?.archive_url) {
      const attCell = srcCell(att?.url ?? '', att?.archive_url ?? '', '名单附件', '无附件');
      const shown = fileName.length > 20 ? `${fileName.slice(0, 19)}…` : fileName;
      sourceRows.push({
        k: '名单附件',
        v: attCell.v,
        r: shown ? `<span title="${esc(fileName)}">${esc(shown)}</span>` : attCell.r,
      });
    }
  }
  sourceRows.push({ k: '本地校验', v: '<code>cache/</code>', r: 'sha256 已核' });

  return (
    renderBack(listHref, '返回赛事') +
    `<div class="crumb">` +
    `<a href="${esc(base)}">名称档案</a><span>/</span>` +
    `<a href="${esc(listHref)}">赛事</a><span>/</span>${esc(primaryName(r.names))}` +
    `</div>` +
    `<div class="sec">名称 · <span class="en">NAMES</span>` +
    `<span class="sec-right"><span class="lv lv-src">公告直取</span></span></div>` +
    renderNames(cols) +
    renderAliases(r.names) +
    // 公告日放在名称之后、档案之前：它是这一页的「出处时间戳」，不是赛期
    `<div class="subline"><span>公告 ${esc(dateText)}</span>` +
    `<span class="sep">·</span><span>${esc(r.venue || r.course || '—')}</span>` +
    `<span class="sep">·</span><span>${multi ? `${anns.length} 篇 · 并集 ` : ''}${r.entries.length} 匹名单</span></div>` +
    `<div class="sec">比赛页记录 · <span class="en">RACE SHEET</span></div>` +
    renderInfo(facts) +
    `<div class="sec">公告名单 · <span class="en">DECLARED</span>` +
    `<span class="sec-right">${
      multi ? `按公告时序 · ${anns.length} 篇 · 并集 ${r.entries.length} 匹` : `原样抓取 · ${r.entries.length} 匹`
    }</span></div>` +
    // mbcards：≤780px 整表转卡片（styles/mobile.css），一匹马一张
    entriesBlock +
    `<div class="sec">来源与存档 · <span class="en">ARCHIVE</span></div>` +
    renderInfo(sourceRows)
  );
}

async function mount(uid: string): Promise<void> {
  if (!root) return;
  let r: RaceView | null;
  try {
    r = await loadEntity<RaceView>('race', uid);
  } catch {
    root.innerHTML = renderLoadError();
    revealApp();
    return;
  }
  if (!r) {
    root.innerHTML = renderPlaceholder({ kindCn: '赛事', listHref, uid });
    revealApp();
    return;
  }
  root.innerHTML = renderRace(r);
  revealApp();
  setDocTitle(r.names);
}

const uid = queryUid();
if (!uid) {
  if (root) {
    root.innerHTML = renderPlaceholder({ kindCn: '赛事', listHref, uid });
    revealApp();
  }
} else {
  void mount(uid);
}
