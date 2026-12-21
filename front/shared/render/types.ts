/**
 * 详情页运行期用到的「视图类型」。
 *
 * 为什么不直接改 `front/lib/types.ts`：那份是**产物契约**的唯一出处（SCHEMA §4.2），
 * 线上 JSON 里多出来的几个「公告侧字段」（马详情 entries 的 rn / ad、
 * 赛名单里的 hn / jn / tn、人物页的 horse_names）目前没写进契约类型，
 * 但页面确实拿得到、也确实要显示。契约文件留给产物层，这里只做**只读扩展**，
 * 两边字段同名同义——等契约补上这几个字段，这里删掉扩展即可，页面不用改。
 */
import type { Entry, Horse, Names, Pedigree, Person, Race, RaceAnnouncement } from '../../lib/types';

export type { Entry, Horse, Names, Pedigree, Person, Race };

/**
 * 马详情的出处条目：比通用 Entry 多三个**公告侧**字段。
 * `rn` = 赛事名（公告里的写法，不保证与赛事档案主名一致），
 * `ad` = 公告日，`au` = 该场公告的原站地址。三者都是抓取时内嵌的，
 * 页面不再回查赛事文件。
 */
export type HorseEntry = Entry & {
  rn?: string | null;
  ad?: string | null;
  /** 该场公告的**原站**地址（无存档时页面就指这个，见 SCHEMA §7.4） */
  au?: string | null;
};

/** 马详情：entries 换成内嵌了 rn / ad 的形状 */
export type HorseView = Omit<Horse, 'entries'> & { entries: HorseEntry[] };

/** 赛事名单条目：马名 / 骑师名 / 练马师名已内嵌，页面不再按 uid 回查 */
export type RaceEntry = Entry & { hn?: string | null; jn?: string | null; tn?: string | null };

/** 赛事详情里的一篇公告（entries 换成内嵌显示名的形状） */
export type RaceAnnouncementView = Omit<RaceAnnouncement, 'entries'> & { entries: RaceEntry[] };

/** 赛事详情 */
export type RaceView = Omit<Race, 'entries' | 'announcements'> & {
  entries: RaceEntry[];
  announcements?: RaceAnnouncementView[];
};

/** 人物详情：`horses` 与 `horse_names` 等长同序（名字为 null 时回落到 uid） */
export type PersonView = Person & { horse_names?: (string | null)[] };
