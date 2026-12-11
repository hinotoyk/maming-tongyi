/**
 * 骑手列表入口 —— 从 src/pages/jockeys/index.astro 的 <script> 原样迁出，只改了模块前缀：
 *   ../../scripts/* → ../shared/*
 */
import { mountPersonList } from '../shared/person-list';

const root = document.getElementById('jockeys-list');
if (root) mountPersonList(root, 'jockey');
