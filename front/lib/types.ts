/**
 * 实体 / 产物的**类型**唯一出处。
 *
 * 与 data.ts 分开的原因：data.ts 会在构建期 import 整份数据（import.meta.glob），
 * 浏览器端的 data-client.ts 只要类型，不能把数据一起打进客户端包。
 * 字段名与 data.ts 一字不差——v4 的详情文件与 v3 shard 里的对象逐字段同构（SCHEMA §4.2），
 * 改名就等于改契约。
 */

export type Alias = { text: string; note: string | null };

export type Names = {
  original: string | null;
  en: string | null;
  hk: string | null;
  /** 港译逐字转简体，派生列，不可编辑 */
  sc: string | null;
  own: string | null;
  /** 简称 / 缩写：多对一，人工维护，不属于「几栏名称」，也不参与分级 */
  alias: Alias[];
  /**
   * 同一栏的其他写法：归一并进来的旧写法（A P O'Brien ↔ Aidan O'Brien）。
   * 只用于展示「其他写法」与检索，不参与主名选择，也不算名称分级。
   */
  variants?: { field: string; value: string }[];
};

/** 血统格：深代只有名字与生年，1-3 代才带毛色与自身 JBIS id（见 s5_export 的取舍） */
export type PedigreeNode = {
  /** 名字，JBIS 原样 */
  n: string;
  /** 牡 / 牝 */
  s?: string;
  /** 生年 */
  y?: number;
  /** 毛色 */
  c?: string;
  /** 节点自身的 JBIS id，可跳转 */
  id?: string;
};

export type Pedigree = {
  source: string;
  jbis_id: string | null;
  birth_date: string | null;
  birth_year: number | null;
  color: string | null;
  /** ファミリーNo */
  fno: string | null;
  /** クロス */
  cross: string | null;
  sire: string | null;
  dam: string | null;
  /** 父父（祖父） */
  siresire: string | null;
  /** 母父（外祖父） */
  damsire: string | null;
  /** 父系 31 格 / 母系 31 格，行深 1/2/4/8/16，空位 null */
  tree: { 父: (PedigreeNode | null)[][]; 母: (PedigreeNode | null)[][] };
  fetched_at: string;
};

export type Entry = {
  race_uid: string;
  no: number | null;
  draw: number | null;
  gear: string | null;
  horse_uid?: string;
  jockey_uid: string | null;
  trainer_uid: string | null;
  lb: number | null;
  /** 骑师减磅标注：-3 = 减 3 磅，正数 = 超磅，null = 告示板未标 */
  claim?: number | null;
  rating: number | null;
  sex: string | null;
  age: number | null;
  /**
   * 该场赛事公告的存档地址（IA 快照）。v4 新增，只有 horse.entity 里有；
   * 无存档写 null 而不是空串——空串会被页面当成「有地址」。
   */
  a?: string | null;
};

export type Horse = {
  uid: string;
  names: Names;
  origin: string;
  country: string;
  sex: string | null;
  sex_cn: string;
  /** 出生日期 / 生年 / 毛色：只有 JBIS 给得到，取不到就是 null */
  birth_date: string | null;
  birth_year: number | null;
  color: string | null;
  age: number | null;
  rating: number | null;
  lb: number | null;
  no: number | null;
  draw: number | null;
  gear: string | null;
  pedigree: Pedigree | null;
  curation: 'curated' | 'pending';
  status: 'curated' | 'pending';
  jockey_uid: string | null;
  trainer_uid: string | null;
  race_uid: string | null;
  entries: Entry[];
};

export type RaceLink = { url: string; archive_url: string };

/**
 * 并入同一场赛事的一篇公告（报名表 / 正式出赛表 / 获选名单…），按公告日升序。
 * 同一匹马在多篇公告都出现时，各自的 entries 里都会有一行（原表逐篇保留）；
 * race.entries 仍是并集（按 horse_uid 去重）。
 */
export type RaceAnnouncement = {
  /** 原站公告地址（= source.article.url） */
  doc_url: string;
  announce_date: string;
  title: string;
  source: { article: RaceLink; attachment: RaceLink };
  entries: Entry[];
};

export type Race = {
  uid: string;
  names: Names;
  announce_date: string;
  race_date: string | null;
  race_time: string | null;
  session: string | null;
  grade: string | null;
  grade_cn: string | null;
  venue: string | null;
  venue_country: string | null;
  course: string | null;
  distance: string | null;
  surface: string | null;
  entries: Entry[];
  source: {
    article: RaceLink;
    attachment: RaceLink;
  };
  announcements?: RaceAnnouncement[];
};

export type Person = {
  uid: string;
  role: 'jockey' | 'trainer';
  role_cn: string;
  nationality: string;
  nationality_cn: string;
  names: Names;
  horses: string[];
  /** 同名的另一种角色（既是骑手又是练马师时互链），P0 不合并成一条 */
  counterpart?: string[];
};

// ── v4 产物（SCHEMA.md §4.2）──────────────────────────────────────────

export type EntityKind = 'horse' | 'race' | 'person';

export type Bucket = { p: string; n: number };

export type ManifestV4 = {
  /** 名称模型版本，如 names/v4 */
  v: string;
  /** 数据版本号 `YYYY-MM-DD`：**缓存键**，不是导出时间 */
  updated: string;
  generated_at?: string;
  counts: {
    horses: number;
    races: number;
    persons: number;
    names: number;
    aliases: number;
    pedigree: number;
  };
  curation: {
    curated: number;
    pending: number;
    policy: string;
    regions: { region: string; announcements: number; status: string }[];
  };
  /** 三类桶清单，前端唯一的分桶来源（静态站点不能列目录） */
  buckets: { horses: Bucket[]; races: Bucket[]; persons: Bucket[] };
  formats: { index: string; entity: string };
  /** 产物位置声明；索引/详情路径仍按约定拼，只有检索走声明 */
  search?: { all: string };
  /** 名称档案的总行数（三类索引行数之和） */
  index_total?: number;
  /**
   * 人物按角色的派生计数（骑手 / 练马师）。
   * **产物侧字段**：由 pipeline/s6c_split_public.py 数 persons 索引的 role 列写进产物 manifest，
   * 真源 data/manifest.json 里没有它。缺省 = 老产物，首页骑手 / 练马师两格停在「—」。
   */
  roles?: { jockey?: number; trainer?: number };
};

/** 与 ManifestV4 同义，保留常见叫法，免得调用方多写一个 V4 */
export type Manifest = ManifestV4;

/**
 * 索引单元格。契约写的是 `string | number | null`，但 persons 的 `horses` 列
 * 存的是关联 uid **列表**（SCHEMA §4.2 表格），所以这里必须带上数组。
 */
export type IndexCell = string | number | string[] | null;

/** 列表索引：列式存储，`cols` 是表头，`rows` 是等长数组（省掉几万个重复键名） */
export type IndexFile = {
  _meta: { schema: string; kind: EntityKind; prefix?: string; count: number; cols: string[] };
  rows: IndexCell[][];
};

/** 详情文件：一实体一文件，`_meta` 只有 schema / kind / uid，不带时间戳 */
export type EntityFile<T> = {
  _meta: { schema: string; kind: EntityKind; uid: string };
  entity: T;
};
