'use strict';
/* 统一的标签翻译入口：zh.partner / zh.hs / zh.sitc / zh.regime / zh.district / zh.category / zh.province / zh.place / zh.commodity / zh.unit。
   历年拼写变体（Ship/Ships、Macedonia, FYR/North Macedonia…）译名相同；按名称聚合的板块（国别、重点商品）用 zh.partnerKey / zh.commodityKey
   在加载时把变体并入同一中文键，同一名下即 2019 年起的连续序列（已核：变体从不在同一月、同一方向同时出现）。
   zh.partnerAlias / zh.commodityAlias：中文键 → 全部英文原名，供搜索框按英文检索。 */
function makeZh(dict) { return k => (dict[k] != null ? dict[k] : k); }
function mergeZh(dict) { return k => dict[k] || k; }
function aliasZh(dict) {
  const m = new Map();
  for (const [k, v] of Object.entries(dict)) m.set(v, (m.has(v) ? m.get(v) + ' ' : '') + k);
  return m;
}
const zh = {
  partner: makeZh(ZH_PARTNER), hs: makeZh(ZH_HS), sitc: makeZh(ZH_SITC), regime: makeZh(ZH_REGIME), district: makeZh(ZH_DISTRICT),
  category: makeZh(ZH_CATEGORY), province: makeZh(ZH_PROVINCE), commodity: makeZh(ZH_COMMODITY),
  partnerKey: mergeZh(ZH_PARTNER), commodityKey: mergeZh(ZH_COMMODITY),
  partnerAlias: aliasZh(ZH_PARTNER), commodityAlias: aliasZh(ZH_COMMODITY),
  place: s => ZH_PROVINCE[s] || zhPlace(s),
  unit: u => (ZH_UNIT[u] != null ? ZH_UNIT[u] : u),
};
