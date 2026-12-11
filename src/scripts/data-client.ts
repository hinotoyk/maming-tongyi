/**
 * 运行期数据层：浏览器端**只** fetch 产物，不 import 任何构建期数据。
 *
 * v4 契约（SCHEMA.md §4.2）：列表页读 `data/index/…`，详情页读 `data/{kind}/{p}/{uid}.json`，
 * 检索读 `data/search/all.json`。分片时代已经过去，这里没有任何 shard 路径。
 *
 * 三层缓存，各管一件事：
 *   1. 内存（module 级 Map）：列表翻页、来回点详情时零成本；同一 URL 的并发请求
 *      共用一个 Promise（首屏与「下一页」同时触发也不会打两遍）。
 *   2. Cache API（桶 `mm-data-v4`）：跨页面跳转、跨会话复用，键里带数据版本，
 *      换日重导后旧键自然失配，桶还顺手清掉。
 *   3. manifest **不进缓存**：3.7 KB、要的就是「这次到底导的是哪一版」，宁可走网络。
 */
import type {
  EntityFile,
  EntityKind,
  Horse,
  IndexCell,
  IndexFile,
  ManifestV4,
  Person,
  Race,
} from '../lib/types';
import { normKey } from '../lib/format';

export type SearchHit = { kind: EntityKind; uid: string; m: number };

const CACHE_NAME = 'mm-data-v4';
/** 检索默认条数：一次拉太多在列表页上反而找不到东西，够用户再补两个字符 */
const SEARCH_LIMIT = 50;

const DIRS: Record<EntityKind, string> = { horse: 'horses', race: 'races', person: 'persons' };

/** 站点基路径：子路径部署时 `/` 开头会 404，所以路径一律从这里拼 */
export function baseUrl(): string {
  const base = import.meta.env?.BASE_URL || '/';
  return base.endsWith('/') ? base : `${base}/`;
}

/**
 * uid → 桶名：`p = uid[:2].toLowerCase()`，非 `[a-z0-9]` 换成 `_`。
 * 人物 uid 是 `j-`/`t-`，所以桶是 `j_`/`t_`（SCHEMA §4.2）。
 * 不足两位取实际长度，空 uid 归到 `_`——桶名只是分片键，不补位。
 */
export function uidPrefix(uid: string): string {
  return uid.slice(0, 2).toLowerCase().replace(/[^a-z0-9]/g, '_') || '_';
}

export function kindDir(kind: EntityKind): string {
  return DIRS[kind];
}

/** 带 HTTP 状态码的取数错误：只有 404 是可预期分支（详情页渲染占位档案） */
class HttpError extends Error {
  constructor(readonly status: number, readonly url: string) {
    super(`${status} ${url}`);
    this.name = 'HttpError';
  }
}

// ── 缓存基建 ─────────────────────────────────────────────────────────

/** module 级状态：一个页面生命周期内数据版本不变，所以这些都不需要加锁 */
let version: string | null = null;
let cacheP: Promise<Cache | null> | null = null;
let manifestP: Promise<ManifestV4> | null = null;
let searchP: Promise<SearchFile> | null = null;
const mem = new Map<string, unknown>();
const inflight = new Map<string, Promise<unknown>>();

/** `caches` 在隐私模式 / 非安全上下文可能不存在，缺失时整条缓存链静默降级 */
function cacheStorage(): CacheStorage | undefined {
  return (globalThis as { caches?: CacheStorage }).caches;
}

/**
 * Cache API 只接受 Request/URL，没有「自定义字符串键」。
 * 把 `版本|地址` 整个编码进一个同源合成路径，等价于字符串键，且永远不会命中真实网络。
 */
function syntheticKey(key: string): Request {
  return new Request(new URL(`${CACHE_NAME}/${encodeURIComponent(key)}`, `${location.origin}/`).href);
}

const VERSION_KEY = 'version';

async function openCache(): Promise<Cache | null> {
  if (cacheP) return cacheP;
  const cs = cacheStorage();
  cacheP = (async () => {
    if (!cs) return null;
    try {
      return await cs.open(CACHE_NAME);
    } catch {
      return null;
    }
  })();
  return cacheP;
}

/**
 * 拿到 manifest 后立刻对齐缓存版本。
 *
 * 换日重导时 `updated` 会变，旧桶里的键是 `旧版本|url`，本来就不会被再命中；
 * 但不清空就会一直占着几 MB 配额，所以发现版本不一致时整桶删掉重建。
 * 跨会话靠桶里的一条 `version` 哨兵判断（module 变量活不过刷新）。
 */
async function prepareCache(updated: string): Promise<void> {
  version = updated;
  const cs = cacheStorage();
  if (!cs) return;
  try {
    let cache = await cs.open(CACHE_NAME);
    const marker = await cache.match(syntheticKey(VERSION_KEY));
    const stored = marker ? (await marker.text()).trim() : '';
    if (stored !== updated) {
      await cs.delete(CACHE_NAME);
      cache = await cs.open(CACHE_NAME);
      await cache.put(syntheticKey(VERSION_KEY), new Response(updated));
    }
    cacheP = Promise.resolve(cache);
  } catch {
    cacheP = Promise.resolve(null);
  }
}

// ── manifest ─────────────────────────────────────────────────────────

/**
 * 清单：每次会话只打一次网络（`no-cache` = 允许 304，但必须问过服务器）。
 * 数据加载器要靠它拿 `updated` 组缓存键，所以它是所有取数的前置。
 */
export function getManifest(): Promise<ManifestV4> {
  if (!manifestP) {
    const url = `${baseUrl()}data/manifest.json`;
    manifestP = fetch(url, { cache: 'no-cache' })
      .then((res) => {
        if (!res.ok) throw new HttpError(res.status, url);
        return res.json() as Promise<ManifestV4>;
      })
      .then(async (m) => {
        await prepareCache(m.updated);
        return m;
      })
      .catch((e: unknown) => {
        manifestP = null;
        throw e;
      });
  }
  return manifestP;
}

// ── 取数 ─────────────────────────────────────────────────────────────

async function fetchJson<T>(url: string): Promise<T> {
  // 缓存键要用 manifest.updated，所以任何取数都先确保 manifest（会话内只一次）
  await getManifest();
  const cache = await openCache();
  // 键只在真有缓存时才有意义：`location` 这类浏览器全局在无缓存环境下不该被摸到
  const key = cache ? syntheticKey(`${version}|${url}`) : null;

  if (cache && key) {
    try {
      const hit = await cache.match(key);
      if (hit) return (await hit.json()) as T;
    } catch {
      // 缓存读坏了就当没有，下一行照常走网络
    }
  }

  const res = await fetch(url, { cache: 'default' });
  if (!res.ok) throw new HttpError(res.status, url);

  if (cache && key) {
    // 先克隆再读：缓存写失败不该影响本次渲染
    try {
      await cache.put(key, res.clone());
    } catch {
      // 配额满 / 合成键被拒都无所谓，下次照样打网络
    }
  }
  return (await res.json()) as T;
}

/** 内存 + 并发去重 + Cache API 三层入口；路径一律相对 `data/` */
function loadJson<T>(path: string): Promise<T> {
  const url = `${baseUrl()}data/${path.replace(/^\/+/, '')}`;

  const hot = mem.get(url);
  if (hot !== undefined) return Promise.resolve(hot as T);

  const pending = inflight.get(url);
  if (pending) return pending as Promise<T>;

  const p = fetchJson<T>(url)
    .then((v) => {
      mem.set(url, v);
      return v;
    })
    .finally(() => {
      inflight.delete(url);
    });
  inflight.set(url, p);
  return p;
}

// ── 列表索引 ─────────────────────────────────────────────────────────

export function loadHorseIndex(prefix: string): Promise<IndexFile> {
  return loadJson<IndexFile>(`index/horses/${prefix}.json`);
}

export function loadRaceIndex(): Promise<IndexFile> {
  return loadJson<IndexFile>('index/races.json');
}

export function loadPersonIndex(): Promise<IndexFile> {
  return loadJson<IndexFile>('index/persons.json');
}

/** 首页用的 20 条近期赛事：与 races.json 同列同序，只是行少 */
export function loadRecent(): Promise<IndexFile> {
  return loadJson<IndexFile>('index/recent.json');
}

/** 列式索引 → 行对象。页面按列名取值，不必记住列序；加了列也不会错位。 */
export function rowsAsObjects(file: IndexFile): Record<string, IndexCell>[] {
  const { cols } = file._meta;
  return file.rows.map((row) => {
    const o: Record<string, IndexCell> = {};
    for (let i = 0; i < cols.length; i += 1) o[cols[i]] = row[i] ?? null;
    return o;
  });
}

// ── 详情 ─────────────────────────────────────────────────────────────

/**
 * 单实体详情。404 返回 `null`（详情页要渲染占位档案），其他错误继续向上抛——
 * 断网被吞成「这匹马不存在」是最难查的一类 bug。
 */
export async function loadEntity<T = Horse | Race | Person>(
  kind: EntityKind,
  uid: string,
): Promise<T | null> {
  if (!uid) return null;
  const path = `${kindDir(kind)}/${uidPrefix(uid)}/${uid}.json`;
  try {
    const file = await loadJson<EntityFile<T>>(path);
    return file?.entity ?? null;
  } catch (e) {
    if (e instanceof HttpError && e.status === 404) return null;
    throw e;
  }
}

// ── 检索 ─────────────────────────────────────────────────────────────

type SearchFile = { items: Record<string, SearchHit[]>; ped?: Record<string, unknown> };

/**
 * 撇号不敏感的子串投影键：`o'brien` 与 `obrien` 在人工输入里是同一个东西，
 * 但 normKey（= pipeline norm_key）**保留**撇号，两者并不相等。
 * 精确匹配严格按 normKey 走，只有兜底的子串扫描用这层投影，两种输入因此得到同一批结果。
 */
function fuzzyKey(s: string): string {
  return s.replace(/'/g, '');
}

/** 子串扫描用的扁平表：74,856 个键，第一次搜索落空时才建（懒） */
let fuzzyPairs: [string, SearchHit[]][] | null = null;

function searchFile(): Promise<SearchFile> {
  if (!searchP) {
    searchP = loadJson<SearchFile>('search/all.json').catch((e: unknown) => {
      searchP = null;
      throw e;
    });
  }
  return searchP;
}

function byMaskDesc(a: SearchHit, b: SearchHit): number {
  return b.m - a.m;
}

/**
 * 名称检索：先 normKey 精确命中，未中再做全键子串扫描（约 6 MB 索引常驻内存）。
 * 结果按 `m`（位掩码）降序——港译/简体命中排在拉丁拼写命中之前。
 */
export async function searchNames(q: string, limit = SEARCH_LIMIT): Promise<SearchHit[]> {
  const key = normKey(q);
  if (!key) return [];

  const { items } = await searchFile();

  const exact = items[key];
  if (exact && exact.length) return [...exact].sort(byMaskDesc).slice(0, limit);

  const needle = fuzzyKey(key);
  if (!needle) return [];

  if (!fuzzyPairs) {
    fuzzyPairs = Object.keys(items).map((k) => [fuzzyKey(k), items[k]]);
  }

  // 一个实体可能被多个键命中（繁简各一套、简称一套），按 m 取最大值去重
  const out = new Map<string, SearchHit>();
  for (const [k, hits] of fuzzyPairs) {
    if (!k.includes(needle)) continue;
    for (const h of hits) {
      const id = `${h.kind}:${h.uid}`;
      const prev = out.get(id);
      if (!prev || h.m > prev.m) out.set(id, h);
    }
  }
  return [...out.values()].sort(byMaskDesc).slice(0, limit);
}

// ── 缓存控制 ─────────────────────────────────────────────────────────

/** 清空内存层与整个 Cache 桶（编辑页「重新拉取」用） */
export async function clearDataCache(): Promise<void> {
  mem.clear();
  inflight.clear();
  manifestP = null;
  searchP = null;
  fuzzyPairs = null;
  version = null;
  cacheP = null;

  const cs = cacheStorage();
  if (!cs) return;
  try {
    await cs.delete(CACHE_NAME);
  } catch {
    // 删不掉就留着，反正是下一次写入时才复用
  }
}
