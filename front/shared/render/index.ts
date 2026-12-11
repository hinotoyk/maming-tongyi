/**
 * 四个渲染函数的统一出口。
 *
 * 为什么要有 barrel：详情页各自 import 自己那两个函数就够了，但自测脚本
 * （tmp/test-render.mjs）用 esbuild 打一个入口最省事；也避免以后加
 * render/xxx.ts 时忘了同步测试入口。
 */
export { renderNames } from './names';
export type { NameCol } from './names';
export { renderInfo } from './info';
export type { InfoRow } from './info';
export { renderAliases } from './aliases';
export { renderPedigree } from './pedigree';
export type { PedigreeSelf } from './pedigree';
export type {
  Entry,
  Horse,
  HorseEntry,
  HorseView,
  Names,
  Pedigree,
  Person,
  PersonView,
  Race,
  RaceEntry,
  RaceView,
} from './types';
