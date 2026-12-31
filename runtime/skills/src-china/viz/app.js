'use strict';
/* 中国海关总署英文网统计月报 · 全量数据浏览器（2019-01 起）
   数据来自本地 SQLite（只读），全部金额为公报美元值（不做汇率换算）。 */
const API = { meta: null, cache: new Map() };
const $ = (s, r = document) => r.querySelector(s);
const main = $('#main'), nav = $('#nav');

async function q(table, where = '', cols = '', order = 'month') {
  const key = `${table}|${where}|${cols}|${order}`;
  if (!API.cache.has(key)) {
    API.cache.set(key, fetch(`/api/query?table=${table}&where=${encodeURIComponent(where)}&cols=${encodeURIComponent(cols)}&order=${encodeURIComponent(order)}`)
      .then(r => r.json()).then(d => {
        if (d.error) throw new Error(d.error);
        return d.rows.map(r => Object.fromEntries(d.cols.map((c, i) => [c, r[i]])));
      }));
  }
  return API.cache.get(key);
}

/* ------------------------------------------------------------------ 月份轴 */
let ALL_MONTHS = [];
const COMBINED = new Map(), COMBINED_START = new Map(), GAPS = new Map();
const RANGE = { from: '2019-01', to: '2099-12' };
function monthAdd(m, k) {
  let y = +m.slice(0, 4), mo = +m.slice(5) - 1 + k;
  y += Math.floor(mo / 12); mo = ((mo % 12) + 12) % 12;
  return `${y}-${String(mo + 1).padStart(2, '0')}`;
}
function monthsInRange() { return ALL_MONTHS.filter(m => m >= RANGE.from && m <= RANGE.to); }
function flagged(m) { return COMBINED.has(m) || GAPS.has(m); }
const MARKS = () => Object.fromEntries([...COMBINED, ...GAPS]);
/* 由当月值序列计算同比：基期或本期为合并期/缺期时置空 */
function yoyOf(values, months) {
  const idx = new Map(months.map((m, i) => [m, i]));
  return months.map((m, i) => {
    const b = idx.get(monthAdd(m, -12));
    if (b == null || flagged(m) || flagged(monthAdd(m, -12))) return null;
    const v = values[i], w = values[b];
    return v != null && w ? (v / w - 1) * 100 : null;
  });
}
/* 年初累计 → 当月值（差分）：1 月与合并期取累计本身；上月缺失则置空 */
function diffYtd(getYtd, months) {
  return months.map(m => {
    const v = getYtd(m);
    if (v == null) return null;
    if (m.endsWith('-01') || COMBINED.has(m)) return v;
    const p = getYtd(monthAdd(m, -1));
    return p == null ? null : v - p;
  });
}

/* ------------------------------------------------------------------ 格式化 */
function fmtUSD(v) {
  if (v == null || !isFinite(v)) return '—';
  const s = v < 0 ? '-' : '', a = Math.abs(v);
  if (a >= 1e12) return s + (a / 1e12).toFixed(2) + ' 万亿美元';
  if (a >= 1e8) return s + (a / 1e8).toFixed(a >= 1e10 ? 0 : 1) + ' 亿美元';
  if (a >= 1e4) return s + (a / 1e4).toFixed(0) + ' 万美元';
  return s + a.toFixed(0) + ' 美元';
}
function axisUSD(v) {
  const s = v < 0 ? '-' : '', a = Math.abs(v);
  if (a >= 1e12) return s + +(a / 1e12).toFixed(1) + '万亿';
  if (a >= 1e8) return s + +(a / 1e8).toFixed(0) + '亿';
  if (a >= 1e4) return s + +(a / 1e4).toFixed(0) + '万';
  return s + a;
}
const fmtPct = v => v == null ? '—' : (v > 0 ? '+' : '') + (+v).toFixed(1) + '%';
const axisPct = v => +v.toFixed(0) + '%';
const fmtInt = v => v == null ? '—' : Math.round(v).toLocaleString('en-US');
const fmtM = v => v == null ? '—' : fmtUSD(v * 1e6);   // 百万美元原值 → 美元

/* 数量单位：源表代码 → [换算到自然单位的倍数, 自然单位, 中文名] */
const UNITS = {
  '10000T': [1e4, '吨', '万吨'], 'T': [1, '吨', '吨'], 'KG': [1e-3, '吨', '公斤'],
  '10000N': [1e4, '个', '万个'], '100MN': [1e8, '个', '亿个'], 'MN': [1e6, '个', '百万个'], 'N': [1, '个', '个'],
  '100MP': [1e8, '双', '亿双'], '10000PR': [1e4, '双', '万双'], 'MPR': [1e6, '双', '百万双'],
  '10000CUM': [1e4, '立方米', '万立方米'], '10000L': [1e4, '升', '万升'], '1000L': [1e3, '升', '千升'],
  '10000M': [1e4, '米', '万米'], '10000SM': [1e4, '平方米', '万平方米'], '10000CR': [1e4, '支', '万支'],
  '10000KWH': [1e4, '千瓦时', '万千瓦时'], 'MKWH': [1e6, '千瓦时', '百万千瓦时'],
};
function fmtQty(v, unit) {
  if (v == null || !isFinite(v)) return '—';
  const a = Math.abs(v), s = v < 0 ? '-' : '';
  if (a >= 1e8) return s + (a / 1e8).toFixed(2) + ' 亿' + unit;
  if (a >= 1e4) return s + (a / 1e4).toFixed(a >= 1e6 ? 0 : 1) + ' 万' + unit;
  return s + a.toFixed(a >= 100 ? 0 : 1) + ' ' + unit;
}
const axisQty = unit => v => fmtQty(v, unit).replace(/ /g, '');
const priceNum = v => v >= 100 ? Math.round(v).toLocaleString('en-US') : v >= 10 ? v.toFixed(1) : v.toFixed(2);
const fmtPrice = unit => v => v == null ? '—' : priceNum(v) + ' 美元/' + unit;
const axisPrice = unit => v => v >= 100 ? Math.round(v).toLocaleString('en-US') : +v.toFixed(2);

/* ------------------------------------------------------------------ 通用 UI */
function note(html) { return h('div', {class: 'note', html}); }
function kpi(label, value, desc) { return h('div', {class: 'kpi'}, h('div', {class: 'l'}, label), h('div', {class: 'v'}, value), desc ? h('div', {class: 'd', html: desc}) : null); }
function yoyHtml(v) {
  if (v == null) return '<span class="muted">同比 —</span>';
  return `<span class="${v >= 0 ? 'up' : 'down'}">同比 ${fmtPct(v)}</span>`;
}
function select(opts, value, onchange) {
  const s = h('select');
  opts.forEach(opt => { const [v, l] = Array.isArray(opt) ? opt : [opt, opt]; const o = h('option', {value: String(v)}, l); if (String(v) === String(value)) o.selected = true; s.appendChild(o); });
  s.addEventListener('change', () => onchange(s.value));
  return s;
}
function table(headers, body) {
  const tb = h('table', {class: 'data'});
  tb.appendChild(h('tr', {}, ...headers.map(t => h('th', {}, t))));
  body.forEach(r => tb.appendChild(h('tr', {}, ...r.map(c => h('td', {}, c)))));
  const sc = h('div', {class: 'scroll'}); sc.appendChild(tb);
  return sc;
}
const FLOW_EI = [['exp', '出口'], ['imp', '进口'], ['total', '进出口']];
const FLOW_3 = [['total', '进出口'], ['exp', '出口'], ['imp', '进口']];
const flowName = (opts, v) => opts.find(f => f[0] === v)[1];

/* ------------------------------------------------------------------ 板块框架 */
const SECTIONS = [];
function section(id, title, render) { SECTIONS.push({id, title, render}); }
async function show(id) {
  const s = SECTIONS.find(x => x.id === id) || SECTIONS[0];
  [...nav.children].forEach(b => b.classList.toggle('active', b.dataset.id === s.id));
  main.replaceChildren(h('h2', {}, s.title), h('div', {class: 'muted'}, '加载中…'));
  history.replaceState(null, '', '#' + s.id);
  window.scrollTo(0, 0);
  try { await s.render(main); } catch (e) { main.appendChild(note('加载失败：' + (e.message || e))); console.error(e); }
}
function rerender() { show(location.hash.slice(1) || SECTIONS[0].id); }

/* ------------------------------------------------------------------ 1. 总览与覆盖 */
section('overview', '总览与数据覆盖', async root => {
  const issues = API.meta.issues, latest = issues[issues.length - 1];
  const tot = await q('partner_monthly', 'country=CN', '', 'date');
  const last = tot[tot.length - 1], x = JSON.parse(last.extra);
  const c = API.meta.counts;
  root.replaceChildren(h('h2', {}, '总览与数据覆盖'));
  const cards = h('div', {class: 'kpis'});
  cards.appendChild(kpi(`${latest.month} 进出口（发布 ${latest.published}）`, fmtUSD((last.exp_total + last.imp_total) * 1e6), `出口 ${fmtUSD(last.exp_total * 1e6)} · 进口 ${fmtUSD(last.imp_total * 1e6)}`));
  cards.appendChild(kpi('当月同比（官方）', fmtPct(x.yoy_total), `出口 ${fmtPct(x.yoy_exp)} · 进口 ${fmtPct(x.yoy_imp)} · 年初至今 ${fmtPct(x.yoy_cum_total)}`));
  cards.appendChild(kpi('当月差额', fmtUSD(x.bal * 1e6), `环比 ${fmtPct(x.mom_total)} · 年初至今差额 ${fmtUSD(x.cum_bal * 1e6)}`));
  cards.appendChild(kpi('覆盖期数', `${issues.length} 期`, `${issues[0].month} → ${latest.month}，每月 19 张公报表`));
  cards.appendChild(kpi('入库记录', Object.values(c).reduce((a, b) => a + b, 0).toLocaleString() + ' 行', `国别 ${c.cn_partner_monthly.toLocaleString()} · 伙伴×HS ${c.cn_partner_hs_monthly.toLocaleString()} · 所在地 ${c.cn_location_monthly.toLocaleString()}`));
  root.appendChild(cards);
  const p1 = panel('19 张公报表 × 月份 覆盖矩阵', '蓝 = 有数据 · 灰 = 无数据（官网缺页/空页/未发布）· 悬停看行数');
  root.appendChild(p1.box);
  const months = API.meta.months, tip = new Tip(p1.body);
  const wrap = h('div', {class: 'cov'});
  const axis = h('div', {class: 'axis'}, h('span'));
  const ax = h('div', {class: 'cells'});
  months.forEach(m => ax.appendChild(h('span', {}, m.endsWith('-01') || m === months[0] ? m.slice(0, 4) : '')));
  axis.appendChild(ax); wrap.appendChild(axis);
  API.meta.coverage.forEach(cv => {
    wrap.appendChild(h('div', {}, cv.label));
    const cells = h('div', {class: 'cells'});
    months.forEach(m => {
      const n = cv.counts[m] || 0;
      const i = h('i', {class: n ? 'ok' : ''});
      i.addEventListener('mousemove', ev => tip.show(`<b>${esc(cv.label)}</b><div>${esc(m)}：${n ? n.toLocaleString() + ' 行' : '无数据'}</div>`, ev.clientX, ev.clientY));
      i.addEventListener('mouseleave', () => tip.hide());
      cells.appendChild(i);
    });
    wrap.appendChild(cells);
  });
  p1.body.appendChild(wrap);
  p1.body.appendChild(note(`<b>官网缺口</b>：2020-01 未单独发布（当年 1–2 月合并为 2020-02 期，月度总值表其后给出两月拆分值）；2024-09、2024-10 英文归档缺页（分项表留空，月度总值由后续期总值表补齐）；2020-02 期表 (7) 为官方空页；2020-12 期表 (15) 表头残缺且数值错位，整表不采；2022-06、2022-10 期表 (1)A 目录误链。页面列宽不足导出的「#############」格落为空值。`));
  const p2 = panel('各期档案', '期次月 / 当月列起始月 / 发布日 / 实采页数 / 页面标注单位');
  root.appendChild(p2.box);
  p2.body.appendChild(table(['期次', '起始月', '发布日', '实采页', '单位标注'], [...issues].reverse().map(i => [
    i.month + (i.p_start !== i.month ? '（合并期）' : ''), i.p_start, i.published, i.tables + (i.tables < 19 ? `（缺 ${19 - i.tables}）` : ''), [...new Set(Object.values(i.units || {}).map(u => zh.unit(u)))].join(' | ')])));
});

/* ------------------------------------------------------------------ 2. 数据字典 */
section('dict', '数据字典：能获取到什么', async root => {
  const c = API.meta.counts, d = API.meta.distinct;
  const rows = [
    ['(1)B 月度总值', 'partner_monthly（country=CN）', (c.partner_monthly_cn || 0).toLocaleString(), '月度出口/进口/进出口/差额（百万美元）、年初至今累计、官方同比与环比。每期页面给出近 23 个月序列，因此含历史月<b>修订值</b>。', '2019-01 起每月（含 2020-01/02 官方拆分、2024-09/10）'],
    ['(1)A 年度总值', 'cn_annual', c.cn_annual, '1981 年起年度出口/进口/总额/差额（百万美元）与同比；只保留最新发布期一版。', '1981–2025'],
    ['(2) 国别/地区', 'cn_partner_monthly', c.cn_partner_monthly.toLocaleString(), '258 个国家/地区 + 六大洲小计 + ASEAN/EU/APEC/RCEP/BRI 集团小计；当月与年初累计的出口/进口额、同比。', '2019-01 起每月'],
    ['(3) SITC 构成', 'cn_sitc_monthly', c.cn_sitc_monthly.toLocaleString(), 'SITC Rev.3：初级产品/工业制成品两大类、10 章、两位分章；当月/累计/同比。', '同上'],
    ['(4) HS 构成', 'cn_hs2_monthly', c.cn_hs2_monthly.toLocaleString(), 'HS 22 大类（I–XXII）与 97 个两位章；当月/累计/同比。HS6 位明细不在公开月报内。', '同上'],
    ['(5) 海关监管方式', 'cn_regime_monthly', c.cn_regime_monthly.toLocaleString(), '一般贸易、进料加工、来料加工装配、保税物流、边境小额贸易、租赁、捐赠等 17 种监管方式；当月/累计/同比（含累计同比）。', '同上'],
    ['(6)/(7) 企业类型 × 监管方式', 'cn_enttype_monthly', c.cn_enttype_monthly.toLocaleString(), '国有/外资/私营/其他四类企业 × 监管方式，出口与进口分表；<b>仅年初累计</b>（当月值需差分）；2019–2020 另有外资细分（中外合资/中外合作/外商独资）。', '2019-01 起（2020-02 期表 7 官方空页）'],
    ['(8)/(9) 所在地', 'cn_location_monthly', c.cn_location_monthly.toLocaleString(), '经营单位所在地与消费地两种口径：31 个省级行 + 省内城市/园区子行（如深圳、苏州工业园区、各综合保税区）；当月/累计/同比。', '同上'],
    ['(10) 关区', 'cn_district_monthly', c.cn_district_monthly.toLocaleString(), '42 个直属海关关区的总额/出口/进口 × 当月/累计 + 同比。', '同上'],
    ['(11) 特殊监管区域', 'cn_area_monthly', c.cn_area_monthly.toLocaleString(), '经开区、高新区、经济特区、保税区、出口加工区、综合保税区、保税港区、保税物流园区/中心、边境合作中心等 11 类及其成员区域（约 250 个）；总额/出口/进口。', '同上'],
    ['(12) 外资企业', 'cn_fie_monthly', c.cn_fie_monthly.toLocaleString(), '外资企业进出口按省份（31 个省级行 + 4 个经济特区行 + 全国合计）；2019–2020 另有中外合资/合作/独资细分。', '同上'],
    ['(13)/(14) 重点商品量值', 'cn_commodity_monthly', c.cn_commodity_monthly.toLocaleString(), `${d.cn_commodity_monthly.distinct} 个商品名称（出口约 470 / 进口约 400）：当月数量、金额、年初累计量值、同比；数量单位原样保留（万吨、吨、万个、亿个、万立方米…），可推导单价。2019–2026 年均为层级列表（商品组 › 类别 › 子类，记录所属上级；2019 年另有「其中」行）。`, '同上；2020-02 期为 1–2 月合计'],
    ['(15)/(16) 主要伙伴 × HS 章', 'cn_partner_hs_monthly', c.cn_partner_hs_monthly.toLocaleString(), `${d.cn_partner_hs_monthly.distinct} 个主要伙伴 × 97 个 HS 两位章的当月与累计进出口额。`, '2019-01 起（2020-12 期表 15 官方表头残缺，整表不采）'],
    ['(17)/(18) 重点商品 × 监管方式', 'cn_commodity_regime_monthly', c.cn_commodity_regime_monthly.toLocaleString(), `${d.cn_commodity_regime_monthly.distinct} 个重点商品 × 一般贸易/加工贸易/保税/其他 的年初累计量值与同比（当月值需差分）。`, '同上'],
    ['期次档案', 'cn_bulletin_issue', c.cn_bulletin_issue, '每期的起始月、发布日、页面标注单位、实采页数。', '2019-01 → 最新'],
  ];
  const tb = h('table', {class: 'data dict'});
  tb.appendChild(h('tr', {}, ...['公报表', '本地表', '行数', '内容（可获取的字段）', '覆盖'].map(t => h('th', {}, t))));
  rows.forEach(r => tb.appendChild(h('tr', {}, ...r.map((x, i) => h('td', {html: x})))));
  const p = panel('19 页公报 ↔ 本地表', '金额一律为公报美元值；分项表为各月首发布值，总量修订只体现在 (1)B 序列');
  p.body.appendChild(tb);
  root.replaceChildren(h('h2', {}, '数据字典：能获取到什么'), p.box,
    note(`<b>不能获取的</b>：HS6 位明细、企业类型与商品×监管方式的单月值（源表只给累计）、2024-09/10 的分项、人民币口径（中文站在线查询平台处于反爬挑战后，不采集）。` +
      `<b>口径提示</b>：2020-02 期分项表为 1–2 月合计；1 月页无累计列时累计=当月；官方偶发「###」溢出格落为空值；美元为公报本身的统计口径，不做汇率换算。`));
});

/* ------------------------------------------------------------------ 3. 进出口总值 */
section('totals', '进出口总值（表 1B）', async root => {
  const tot = (await q('partner_monthly', 'country=CN', '', 'date')).filter(r => r.date >= RANGE.from && r.date <= RANGE.to);
  const months = monthsInRange(), byM = new Map(tot.map(r => [r.date, r]));
  const X = k => months.map(m => byM.has(m) ? JSON.parse(byM.get(m).extra)[k] : null);
  const exp = months.map(m => byM.has(m) ? byM.get(m).exp_total * 1e6 : null), imp = months.map(m => byM.has(m) ? byM.get(m).imp_total * 1e6 : null), bal = X('bal').map(v => v == null ? null : v * 1e6);
  const marks = MARKS();
  marks['2020-01'] = '当年 1–2 月合并发布；此为后续总值表给出的 1 月拆分值'; marks['2020-02'] = '当年 1–2 月合并发布；此为后续总值表给出的 2 月拆分值（分项表无此拆分）';
  const last = tot[tot.length - 1], x = JSON.parse(last.extra);
  const cards = h('div', {class: 'kpis'});
  cards.appendChild(kpi(`${last.date} 出口`, fmtUSD(last.exp_total * 1e6), yoyHtml(x.yoy_exp)));
  cards.appendChild(kpi(`${last.date} 进口`, fmtUSD(last.imp_total * 1e6), yoyHtml(x.yoy_imp)));
  cards.appendChild(kpi(`${last.date} 差额`, fmtUSD(x.bal * 1e6), `环比 ${fmtPct(x.mom_total)}`));
  cards.appendChild(kpi(`${last.date} 年初至今进出口`, fmtUSD(x.cum_total * 1e6), yoyHtml(x.yoy_cum_total)));
  const g = h('div', {class: 'grid g2'});
  root.replaceChildren(h('h2', {}, '进出口总值（表 1B）'), cards, g);
  const a = panel('当月出口 / 进口 / 差额', '美元；悬停看数值，点图例可隐藏');
  g.appendChild(a.box);
  lineChart(a.body, {months, marks, zero: true, yFmt: axisUSD, y2Fmt: axisUSD, series: [
    {name: '出口', values: exp, color: PALETTE[0]}, {name: '进口', values: imp, color: PALETTE[1]},
    {name: '差额（右轴）', values: bal, color: PALETTE[2], type: 'bar', axis: 'right', fmt: fmtUSD},
  ]});
  const b = panel('同比（按当月值计算）', '%；合并期与基期异常的月份不计算');
  g.appendChild(b.box);
  lineChart(b.body, {months, marks, zero: true, yFmt: axisPct, series: [
    {name: '出口同比', values: yoyOf(exp, months), color: PALETTE[0], fmt: fmtPct},
    {name: '进口同比', values: yoyOf(imp, months), color: PALETTE[1], fmt: fmtPct},
    {name: '进出口同比', values: yoyOf(exp.map((v, i) => v == null || imp[i] == null ? null : v + imp[i]), months), color: PALETTE[3], fmt: fmtPct},
  ]});
  const c = panel('年初至今累计：各年对比', '按月份序号对齐；虚线为往年，实线为当年');
  g.appendChild(c.box);
  const years = [...new Set(months.map(m => m.slice(0, 4)))], mlabels = Array.from({length: 12}, (_, i) => `${i + 1}月`);
  let flow = 'exp';
  const drawCum = () => {
    c.body.querySelectorAll('.chart,.legend').forEach(n => n.remove());
    lineChart(c.body, {months: mlabels, yFmt: axisUSD, series: years.map((y, i) => ({name: y, color: PALETTE[i % PALETTE.length], dash: y === years[years.length - 1] ? null : '4,3',
      values: mlabels.map((_, k) => { const r = byM.get(`${y}-${String(k + 1).padStart(2, '0')}`); if (!r) return null; const v = JSON.parse(r.extra)[flow === 'exp' ? 'cum_exp' : 'cum_imp']; return v == null ? null : v * 1e6; })}))});
  };
  c.body.appendChild(h('div', {class: 'controls'}, h('label', {}, '口径'), select([['exp', '出口累计'], ['imp', '进口累计']], 'exp', v => { flow = v; drawCum(); })));
  drawCum();
  const d = panel('近期月度明细（最近 36 期）', '◆ = 官网缺口 / 合并期；同比与环比为页面官方值（仅当年各月提供）');
  root.appendChild(d.box);
  d.body.appendChild(table(['月份', '出口', '进口', '进出口', '差额', '累计出口', '累计进口', '同比(出口)', '同比(进口)', '环比', '来源期'], [...tot].reverse().slice(0, 36).map(r => {
    const e = JSON.parse(r.extra);
    return [r.date + (flagged(r.date) ? ' ◆' : ''), fmtUSD(r.exp_total * 1e6), fmtUSD(r.imp_total * 1e6), fmtUSD((r.exp_total + r.imp_total) * 1e6), fmtUSD(e.bal * 1e6),
      fmtUSD(e.cum_exp * 1e6), fmtUSD(e.cum_imp * 1e6), fmtPct(e.yoy_exp), fmtPct(e.yoy_imp), fmtPct(e.mom_total), e.release];
  })));
  d.body.appendChild(note(`<b>说明</b>：2020-01 与 2020-02 的单月值来自后续期总值表（当年官方仅合并发布 1–2 月）；2024-09/10 的总值同样由后续期补齐，分项表则缺。每期总值表覆盖近 23 个月，历史月以最新期为准（含修订）。`));
});

/* ------------------------------------------------------------------ 4. 年度总值 */
section('annual', '年度总值（表 1A，1981 年起）', async root => {
  const rows = await q('cn_annual', '', '', 'year');
  const cats = rows.map(r => String(r.year));
  const p = panel('年度进出口总额 / 出口 / 进口 与总额同比', '亿美元；右轴为同比 %');
  const g = h('div', {class: 'grid'});
  g.appendChild(p.box);
  lineChart(p.body, {months: cats, zero: true, yFmt: axisUSD, y2Fmt: axisPct, series: [
    {name: '进出口', values: rows.map(r => r.total_m * 1e6), color: PALETTE[7], type: 'bar', fmt: fmtUSD},
    {name: '出口', values: rows.map(r => r.exp_m * 1e6), color: PALETTE[0], fmt: fmtUSD},
    {name: '进口', values: rows.map(r => r.imp_m * 1e6), color: PALETTE[1], fmt: fmtUSD},
    {name: '总额同比（右轴）', values: rows.map(r => r.yoy_total), color: PALETTE[2], axis: 'right', dash: '3,3', fmt: fmtPct},
  ], height: 360});
  const d = panel('明细');
  g.appendChild(d.box);
  d.body.appendChild(table(['年份', '进出口', '出口', '进口', '差额', '总额同比', '出口同比', '进口同比', '来源期'], [...rows].reverse().map(r => [r.year, fmtM(r.total_m), fmtM(r.exp_m), fmtM(r.imp_m), fmtM(r.bal_m), fmtPct(r.yoy_total), fmtPct(r.yoy_exp), fmtPct(r.yoy_imp), r.release])));
  d.body.appendChild(note('年度表只保留最新发布期一版（含修订）。2022-06、2022-10 期目录把年度表误链到人民币口径的另一张表，这两期年度表按目录误链跳过，不影响其他期。'));
  root.replaceChildren(h('h2', {}, '年度总值（表 1A，1981 年起）'), g);
});

/* ------------------------------------------------------------------ 维度浏览器（国别/HS/SITC/监管方式/所在地/关区/特殊区域/外资） */
async function dimExplorer(root, cfg) {
  let rows = await q(cfg.table, cfg.loadWhere || '', '', 'month');
  if (cfg.keyFn) rows = rows.map(r => ({...r, [cfg.key]: cfg.keyFn(r[cfg.key])}));   // 拼写变体并入同一键（见 zh.js）
  if (cfg.derive) rows = rows.map(r => cfg.derive(r));
  const months = monthsInRange(), marks = MARKS();
  const FLOWS = cfg.kind === 'three' ? FLOW_3 : FLOW_EI;
  const filters = (cfg.filters || []).map(f => ({...f, value: f.value != null ? f.value : (typeof f.options === 'function' ? f.options(rows) : f.options)[0][0]}));
  const allFilters = () => filters.map(f => ({...f, options: typeof f.options === 'function' ? f.options(rows) : f.options}));
  const filtered = () => rows.filter(r => filters.every(f => f.test ? f.test(r, f.value) : String(r[f.col]) === String(f.value)));
  let flow = cfg.kind === 'three' ? 'total' : 'exp', metric = 'm', tab = 'series', sel = [], search = '', rankMonth = months[months.length - 1] || '', rankN = 20, heatMode = 'share', heatN = 30, drillKey = null;
  const val = (r, f, m) => {
    if (!r) return null;
    const cum = m === 'cum';
    const col = f === 'exp' ? (cum ? 'exp_cum' : 'exp') : f === 'imp' ? (cum ? 'imp_cum' : 'imp') : cfg.kind === 'three' ? (cum ? 'total_cum' : 'total') : 'both';
    if (col === 'both') { const a = r.exp_usd, b = r.imp_usd; return a == null && b == null ? null : (a || 0) + (b || 0); }
    return r[col + '_usd'] != null ? r[col + '_usd'] : null;
  };
  const yoy = (r, f) => f === 'exp' ? r.yoy_exp : f === 'imp' ? r.yoy_imp : cfg.kind === 'three' ? r.yoy_total : null;
  let data, byKey, byMonth;
  const build = () => {
    data = filtered();
    byKey = new Map(); byMonth = new Map();
    data.forEach(r => {
      if (!byKey.has(r[cfg.key])) byKey.set(r[cfg.key], new Map());
      byKey.get(r[cfg.key]).set(r.month, r);
      if (r.month >= RANGE.from && r.month <= RANGE.to) byMonth.set(r.month, (byMonth.get(r.month) || 0) + (val(r, flow, 'm') || 0));
    });
  };
  const measure = (r, m) => {
    if (!r) return null;
    if (m === 'yoy') return yoy(r, flow);
    const v = val(r, flow, m === 'cum' ? 'cum' : 'm');
    if (v == null) return null;
    if (m === 'share') { const t = byMonth.get(r.month); return t ? v / t * 100 : null; }
    return v;
  };
  build();
  const label = k => (cfg.labelFn ? cfg.labelFn(k) : k);
  const latestSorted = () => [...byKey.keys()].map(k => [k, measure(byKey.get(k).get(rankMonth), 'm')]).filter(([, v]) => v != null).sort((a, b) => b[1] - a[1]);
  const ensureSel = () => { if (!sel.length) sel = latestSorted().slice(0, cfg.defaultN || 6).map(([k]) => k); sel = sel.filter(k => byKey.has(k)); };
  const metricName = {m: '当月值', cum: '年初累计', yoy: '官方同比', share: '份额'}[metric];
  const controls = h('div', {class: 'controls'});
  controls.appendChild(h('label', {}, '口径'));
  controls.appendChild(select(FLOWS, flow, v => { flow = v; sel = []; renderAll(); }));
  controls.appendChild(h('label', {}, '指标'));
  controls.appendChild(select([['m', '当月值'], ['cum', '年初累计'], ['yoy', '官方同比 %'], ['share', '份额 %']], metric, v => { metric = v; sel = []; renderAll(); }));
  const filterBox = h('span');
  controls.appendChild(filterBox);
  const TABS = [['series', '时间序列'], ['rank', '排名'], ['heat', '热力图'], ['table', '明细表']].concat(cfg.drill ? [['drill', cfg.drill.tab]] : []);
  const tabs = h('div', {class: 'tabs'});
  TABS.forEach(([id, l]) => { const b = h('button', {type: 'button'}, l); b.addEventListener('click', () => { tab = id; renderAll(); }); tabs.appendChild(b); });
  const body = h('div');
  root.replaceChildren(h('h2', {}, cfg.title), note(cfg.note || ''), controls, tabs, body);
  const fmtAxis = () => metric === 'yoy' || metric === 'share' ? axisPct : axisUSD;
  const fmtTip = () => metric === 'yoy' || metric === 'share' ? fmtPct : fmtUSD;
  const renderAll = () => {
    build();
    filterBox.replaceChildren(...allFilters().flatMap(f => [h('label', {}, f.label), select(f.options, f.value, v => { f.value = v; sel = []; drillKey = null; renderAll(); })]));
    [...tabs.children].forEach((b, i) => b.classList.toggle('active', TABS[i][0] === tab));
    body.replaceChildren();
    const monthSel = (get, set) => select(months.filter(m => byMonth.has(m)).reverse(), get(), x => { set(x); renderAll(); });
    if (tab === 'series') {
      ensureSel();
      const side = h('div', {class: 'side'}); body.appendChild(side);
      const left = h('div'); side.appendChild(left);
      const inp = h('input', {type: 'text', placeholder: `搜索${cfg.name}…`, value: search, style: 'width:100%'});
      inp.addEventListener('input', () => { search = inp.value.trim().toLowerCase(); drawList(); });
      left.appendChild(inp);
      const list = h('div', {class: 'list'}); left.appendChild(list);
      const chips = h('div', {class: 'chips'}); left.appendChild(chips);
      const right = h('div'); side.appendChild(right);
      const drawList = () => {
        list.replaceChildren();
        latestSorted().filter(([k]) => { const t = (label(k) + ' ' + k + ' ' + (cfg.aliases ? cfg.aliases.get(k) || '' : '')).toLowerCase(); return !search || t.includes(search); }).slice(0, search ? 60 : 150).forEach(([k, v]) => {
          const b = h('button', {type: 'button', class: sel.includes(k) ? 'sel' : ''}, h('span', {}, label(k)), h('b', {}, metric === 'share' ? fmtPct(measure(byKey.get(k).get(rankMonth), 'share')) : fmtUSD(v)));
          b.addEventListener('click', () => { if (!sel.includes(k)) sel = [...sel.slice(-7), k]; else sel = sel.filter(x => x !== k); drawList(); drawChips(); drawChart(); });
          list.appendChild(b);
        });
      };
      const drawChips = () => {
        chips.replaceChildren(h('span', {class: 'muted'}, '对比中（最多 8，点 × 移除）：'));
        sel.forEach(k => { const c = h('span', {class: 'chip'}, label(k) + ' ×'); c.addEventListener('click', () => { sel = sel.filter(x => x !== k); drawList(); drawChips(); drawChart(); }); chips.appendChild(c); });
      };
      const drawChart = () => {
        right.replaceChildren();
        const p = panel(`${cfg.name} × ${flowName(FLOWS, flow)} · ${metricName}`, metric === 'share' ? '占当月同表（当前筛选）合计的百分比' : '美元');
        right.appendChild(p.box);
        lineChart(p.body, {months, marks, zero: true, yFmt: fmtAxis(), series: sel.map((k, i) => ({name: label(k), color: PALETTE[i % PALETTE.length], fmt: fmtTip(), values: months.map(m => measure(byKey.get(k).get(m), metric))}))});
        const p2 = panel('计算同比（按当月值）', '%；合并期/缺期及其次年同月不计算');
        right.appendChild(p2.box);
        lineChart(p2.body, {months, marks, zero: true, yFmt: axisPct, series: sel.map((k, i) => ({name: label(k), color: PALETTE[i % PALETTE.length], fmt: fmtPct, values: yoyOf(months.map(m => val(byKey.get(k).get(m), flow, 'm')), months)}))});
      };
      drawList(); drawChips(); drawChart();
    } else if (tab === 'rank') {
      const c = h('div', {class: 'controls'});
      c.append(h('label', {}, '月份'), monthSel(() => rankMonth, v => { rankMonth = v; }));
      c.append(h('label', {}, '前 N'), select([[10, '10'], [20, '20'], [30, '30'], [50, '50']], rankN, v => { rankN = +v; renderAll(); }));
      body.appendChild(c);
      const items = latestSorted().slice(0, rankN);
      const sum = items.reduce((a, [, v]) => a + v, 0), totM = byMonth.get(rankMonth) || 1;
      const p = panel(`${rankMonth} ${flowName(FLOWS, flow)}：${cfg.name}排名（前 ${items.length}，合计占同表 ${(sum / totM * 100).toFixed(0)}%）`, '悬停看份额、同比与累计');
      body.appendChild(p.box);
      barChart(p.body, {items: items.map(([k, v]) => ({label: label(k), value: v, extra: `份额 ${(v / totM * 100).toFixed(1)}% · 累计 ${fmtUSD(val(byKey.get(k).get(rankMonth), flow, 'cum'))} · 同比 ${fmtPct(yoy(byKey.get(k).get(rankMonth), flow))}`})), fmt: fmtUSD});
      const g = h('div', {class: 'grid g2'}); body.appendChild(g);
      const p2 = panel('前 10 名份额随时间变化', '%（占当月同表合计）'); g.appendChild(p2.box);
      lineChart(p2.body, {months, marks, yFmt: axisPct, series: items.slice(0, 10).map(([k], i) => ({name: label(k), color: PALETTE[i % PALETTE.length], fmt: fmtPct, values: months.map(m => measure(byKey.get(k).get(m), 'share'))}))});
      const p3 = panel('同表合计随时间变化', '当月值；悬停看数值'); g.appendChild(p3.box);
      lineChart(p3.body, {months, marks, zero: true, yFmt: axisUSD, series: [{name: cfg.name + '合计', values: months.map(m => byMonth.get(m) ?? null), color: PALETTE[7]}]});
    } else if (tab === 'heat') {
      const c = h('div', {class: 'controls'});
      c.append(h('label', {}, '前 N'), select([[20, '20'], [30, '30'], [50, '50']], heatN, v => { heatN = +v; renderAll(); }));
      c.append(h('label', {}, '着色'), select([['share', '份额 %'], ['value', '金额（对数）'], ['yoy', '计算同比 %']], heatMode, v => { heatMode = v; renderAll(); }));
      body.appendChild(c);
      const items = latestSorted().slice(0, heatN);
      const yseries = new Map(items.map(([k]) => [k, yoyOf(months.map(m => val(byKey.get(k).get(m), flow, 'm')), months)]));
      const values = items.map(([k]) => months.map((m, i) => heatMode === 'share' ? measure(byKey.get(k).get(m), 'share') : heatMode === 'yoy' ? yseries.get(k)[i] : val(byKey.get(k).get(m), flow, 'm')));
      const p = panel(`热力图：前 ${items.length} ${cfg.name} × 月份（${heatMode === 'share' ? '份额' : heatMode === 'yoy' ? '计算同比' : '金额，对数着色'}）`, heatMode === 'yoy' ? '红 = 增长，蓝 = 下降' : '');
      body.appendChild(p.box);
      heatmap(p.body, {rows: items.map(([k]) => label(k)), cols: months.map(m => m.slice(2)), values, cellW: 15, cellH: 20,
        fmt: heatMode === 'share' ? v => v.toFixed(1) + '%' : heatMode === 'yoy' ? fmtPct : fmtUSD, scale: heatMode === 'yoy' ? 'div' : 'seq', log: heatMode === 'value', symmetric: heatMode === 'yoy'});
    } else if (tab === 'table') {
      const c = h('div', {class: 'controls'});
      c.append(h('label', {}, '月份'), monthSel(() => rankMonth, v => { rankMonth = v; }));
      body.appendChild(c);
      const items = [...byKey.keys()].map(k => byKey.get(k).get(rankMonth)).filter(Boolean).sort((a, b) => (val(b, 'total', 'm') || 0) - (val(a, 'total', 'm') || 0)).slice(0, 300);
      const totM = byMonth.get(rankMonth) || 1;
      body.appendChild(table([cfg.name, '出口', '进口', '进出口', `份额(${flowName(FLOWS, flow)})`, '累计出口', '累计进口', '同比(出口)', '同比(进口)'],
        items.map(r => [label(r[cfg.key]), fmtUSD(r.exp_usd), fmtUSD(r.imp_usd), fmtUSD(val(r, 'total', 'm')), ((val(r, flow, 'm') || 0) / totM * 100).toFixed(1) + '%', fmtUSD(r.exp_cum_usd), fmtUSD(r.imp_cum_usd), fmtPct(r.yoy_exp), fmtPct(r.yoy_imp)])));
    } else if (tab === 'drill' && cfg.drill) {
      cfg.drill.render(body, {months, marks, rows, byKey, val, yoy, flow, FLOWS, label, rankMonth, get drillKey() { return drillKey; }, set drillKey(v) { drillKey = v; }, refresh: renderAll});
    }
  };
  renderAll();
}

/* 各维度配置 */
section('partners', '国别/地区（表 2）', root => dimExplorer(root, {table: 'cn_partner_monthly', key: 'partner', kind: 'ei', name: '国家/地区', title: '国别/地区（表 2）', defaultN: 6,
  note: '国家/地区 258 个，另含六大洲小计与 ASEAN/EU/APEC/RCEP/BRI 集团小计（RCEP、BRI 自 2025 年起）。2020-02 期为 1–2 月合计；国别为各月首发布值。历年拼写变体（如 North Macedonia / Macedonia, FYR）按同一国别合并为连续序列。',
  keyFn: zh.partnerKey, labelFn: k => k, aliases: zh.partnerAlias,
  filters: [{label: '类型', col: 'kind', options: [['country', '国家/地区'], ['group', '大洲小计'], ['aggregate', '集团小计']]}]}));
section('hs', 'HS 构成（表 4）', async root => {
  const names = new Map((await q('cn_hs2_monthly', '', 'hs,name', 'month')).map(r => [r.hs, r.name]));
  await dimExplorer(root, {table: 'cn_hs2_monthly', key: 'hs', kind: 'ei', name: 'HS', title: 'HS 构成（表 4）', defaultN: 8,
    note: 'HS 22 大类（罗马数字 I–XXII）与 97 个两位章；当月/年初累计出口进口额与同比。HS6 位明细不在公开月报内。',
    filters: [{label: '层级', col: 'lvl', options: [['2', '两位章'], ['1', '大类 I–XXII']]}],
    labelFn: k => ZH_HS[k] || `${k} ${names.get(k) || ''}`});
});
section('sitc', 'SITC 构成（表 3）', async root => {
  const names = new Map((await q('cn_sitc_monthly', 'lvl<=2', 'code,name', 'month')).map(r => [r.code, r.name]));
  await dimExplorer(root, {table: 'cn_sitc_monthly', key: 'code', kind: 'ei', name: 'SITC', title: 'SITC 构成（表 3，SITC Rev.3）', defaultN: 8,
    note: '初级产品(G1)/工业制成品(G2)、10 个 SITC 章、两位分章；当月/累计/同比。',
    filters: [{label: '层级', col: 'lvl', options: [['2', '章 0–9'], ['1', '初级 / 工业制成品'], ['3', '两位分章']]}],
    labelFn: k => ZH_SITC[k] || `${k} ${names.get(k) || ''}`});
});
section('regime', '海关监管方式（表 5）', root => dimExplorer(root, {table: 'cn_regime_monthly', key: 'regime', kind: 'ei', name: '监管方式', title: '海关监管方式（表 5）', defaultN: 5,
  note: '17 种监管方式：一般贸易、进料加工贸易、来料加工装配贸易、保税物流、边境小额贸易、租赁贸易、捐赠、对外承包工程出口货物等；当月/累计/同比（含累计同比）。',
  labelFn: k => zh.regime(k),
  filters: [{label: '范围', col: 'regime', options: [['all', '全部'], ['big', '主要方式']], test: (r, v) => v === 'all' || ['Ordinary Trade', 'Processing with Imported Materials', 'Processing and Assembling', 'Logistics Goods by Customs Special Control Area', 'Customs Warehousing Trade'].includes(r.regime)}]}));
section('location', '所在地（表 8 经营单位 / 表 9 消费地）', root => dimExplorer(root, {table: 'cn_location_monthly', key: 'region', kind: 'ei', name: '地区', title: '所在地（表 8 经营单位所在地 / 表 9 消费地）', defaultN: 8,
  note: '省级 31 行与省内城市/园区子行（每行标注所属省，如深圳、苏州工业园区、各综合保税区）。「下钻」页看某省的子行构成。',
  labelFn: k => zh.place(k),
  filters: [{label: '口径', col: 'basis', options: [['importer', '经营单位所在地（表 8）'], ['consumer', '消费地（表 9）']]},
            {label: '层级', col: 'parent', options: [['top', '省级'], ['sub', '省内城市/园区子行']], test: (r, v) => v === 'top' ? r.parent == null : r.parent != null}],
  drill: {tab: '省内下钻', render: (body, ctx) => {
    const basis = ctx.rows.find(r => r.parent != null).basis;
    const provs = [...new Set(ctx.rows.filter(r => r.parent == null && r.basis === basis).map(r => r.region))].sort();
    if (!ctx.drillKey || !provs.includes(ctx.drillKey)) ctx.drillKey = provs[0];
    const c = h('div', {class: 'controls'}, h('label', {}, '省份'), select(provs.map(p => [p, zh.province(p)]), ctx.drillKey, v => { ctx.drillKey = v; ctx.refresh(); }));
    body.appendChild(c);
    const subs = ctx.rows.filter(r => r.parent === ctx.drillKey && r.basis === basis);
    const bySub = new Map(); subs.forEach(r => { if (!bySub.has(r.region)) bySub.set(r.region, new Map()); bySub.get(r.region).set(r.month, r); });
    const m = ctx.rankMonth, f = ctx.flow;
    const items = [...bySub.keys()].map(k => [k, ctx.val(bySub.get(k).get(m), f, 'm')]).filter(([, v]) => v != null).sort((a, b) => b[1] - a[1]);
    const provRow = (ctx.byKey.get(ctx.drillKey) || new Map()).get(m);
    const p = panel(`${zh.province(ctx.drillKey)} · ${m} · ${flowName(ctx.FLOWS, f)}：省内子行排名`, `全省 ${fmtUSD(ctx.val(provRow, f, 'm'))}；子行合计 ${fmtUSD(items.reduce((a, [, v]) => a + v, 0))}`);
    body.appendChild(p.box);
    barChart(p.body, {items: items.map(([k, v]) => ({label: zh.place(k), value: v, extra: `累计 ${fmtUSD(ctx.val(bySub.get(k).get(m), f, 'cum'))}`})), fmt: fmtUSD});
    const p2 = panel('前 8 子行随时间变化', '当月值');
    body.appendChild(p2.box);
    lineChart(p2.body, {months: ctx.months, marks: ctx.marks, zero: true, yFmt: axisUSD, series: items.slice(0, 8).map(([k], i) => ({name: zh.place(k), color: PALETTE[i % PALETTE.length], values: ctx.months.map(mm => ctx.val(bySub.get(k).get(mm), f, 'm'))}))});
  }}}));
section('district', '关区（表 10）', root => dimExplorer(root, {table: 'cn_district_monthly', key: 'district', kind: 'three', name: '关区', title: '海关关区（表 10）', defaultN: 8,
  labelFn: k => zh.district(k),
  note: '42 个直属海关关区的进出口总额/出口/进口 × 当月/累计 + 同比。'}));
section('areas', '特殊监管区域（表 11）', root => dimExplorer(root, {table: 'cn_area_monthly', key: 'area', kind: 'three', name: '区域', title: '特殊监管区域 / 海关监管场所（表 11）', defaultN: 8,
  note: '类型小计行（区域名与类型同名，如「综合保税区」）与约 700 个成员区域（如上海浦东机场综合保税区）；总额/出口/进口。可先按类型筛选。',
  labelFn: k => (zh.category(k) !== k ? zh.category(k) : zh.place(k)),
  filters: [{label: '行类型', col: '_cat', options: [['0', '成员区域'], ['1', '类型小计']]},
            {label: '类型', col: 'category', options: rows => [['all', '全部类型'], ...[...new Set(rows.map(r => r.category))].sort().map(c => [c, zh.category(c)])], test: (r, v) => v === 'all' || r.category === v}],
  derive: r => (r._cat = r.area === r.category ? '1' : '0', r)}));
section('fie', '外资企业（表 12）', async root => {
  const rows = await q('cn_fie_monthly', 'ent=all', '', 'month');
  const tot = new Map((await q('partner_monthly', 'country=CN', 'date,exp_total,imp_total', 'date')).map(r => [r.date, r]));
  const months = monthsInRange(), marks = MARKS(), share = new Map(rows.filter(r => r.region === 'TOTAL').map(r => [r.month, r]));
  const g = h('div', {class: 'grid g2'});
  const p = panel('外资企业进出口占全国比重', '%（外资企业额 ÷ 总值表当月全国值）');
  g.appendChild(p.box);
  /* 合并期（2020-02 = 1–2 月）的分母取各月总值之和 */
  const pct = (m, side) => {
    const r = share.get(m); if (!r || r[side + '_usd'] == null) return null;
    let den = 0, k = m;
    for (let x = COMBINED_START.get(m) || m; x <= m; x = monthAdd(x, 1)) { const t = tot.get(x); if (!t) return null; den += t[side + '_total'] * 1e6; }
    return den ? r[side + '_usd'] / den * 100 : null;
  };
  lineChart(p.body, {months, marks, zero: true, yFmt: axisPct, series: [{name: '出口占比', values: months.map(m => pct(m, 'exp')), color: PALETTE[0], fmt: fmtPct}, {name: '进口占比', values: months.map(m => pct(m, 'imp')), color: PALETTE[1], fmt: fmtPct}]});
  const p2 = panel('外资企业进出口额（全国合计行）', '美元；右轴为官方同比 %');
  g.appendChild(p2.box);
  lineChart(p2.body, {months, marks, zero: true, yFmt: axisUSD, y2Fmt: axisPct, series: [
    {name: '出口', values: months.map(m => share.get(m)?.exp_usd ?? null), color: PALETTE[0]},
    {name: '进口', values: months.map(m => share.get(m)?.imp_usd ?? null), color: PALETTE[1]},
    {name: '出口同比（右轴）', values: months.map(m => share.get(m)?.yoy_exp ?? null), color: PALETTE[2], axis: 'right', dash: '3,3', fmt: fmtPct}]});
  root.replaceChildren(h('h2', {}, '外资企业（表 12）'), note('外资企业进出口按省份：31 个省级行 + 深圳/珠海/汕头/厦门 4 个经济特区行 + 全国合计；2019–2020 年另有中外合资/中外合作/外商独资细分。'), g);
  const sub = h('div'); root.appendChild(sub);
  await dimExplorer(sub, {table: 'cn_fie_monthly', key: 'region', kind: 'ei', name: '省份', title: '', defaultN: 8, labelFn: k => zh.place(k), filters: [{label: '细分', col: 'ent', options: [['all', '全部外资'], ['cjv', '中外合资'], ['ejv', '中外合作'], ['foe', '外商独资']]}]});
});
section('phs', '主要伙伴 × HS 章（表 15/16）', async root => {
  const months = monthsInRange(), latest = months[months.length - 1], marks = MARKS();
  let flow = 'exp', partner = 'United States', chapter = null;
  const names = new Map((await q('cn_hs2_monthly', 'lvl=2', 'hs,name', 'month')).map(r => [r.hs, r.name]));
  const chLabel = ch => ZH_HS[ch] || `${ch} ${names.get(ch) || ''}`;
  const c = h('div', {class: 'controls'}, h('label', {}, '口径'));
  const grid = h('div', {class: 'grid'}), lower = h('div', {class: 'grid g2'}), pa = h('div'), pb = h('div');
  lower.append(pa, pb);
  root.replaceChildren(h('h2', {}, '主要伙伴 × HS 章（表 15/16）'), note('44 个主要伙伴（2019 年为 45 个）× 97 个 HS 两位章的当月与累计额；2020-12 期表 (15) 官方表头残缺，整表不采。点击上方热力图的行名切换下方伙伴。'), c, grid, lower);
  const draw = async () => {
    const partners = [...new Set((await q('cn_partner_hs_monthly', `flow=${flow};month=${latest}`, 'partner', 'partner')).map(r => r.partner))];
    if (!partners.includes(partner)) partner = partners[0];
    c.replaceChildren(h('label', {}, '口径'), select([['exp', '出口'], ['imp', '进口']], flow, v => { flow = v; draw(); }));
    grid.replaceChildren();
    const p = panel(`${latest}：伙伴 × HS 章（当月${flow === 'exp' ? '出口' : '进口'}额，对数着色）`, '行按伙伴名排序；点击行名切换下方伙伴');
    grid.appendChild(p.box);
    const mx = await q('cn_partner_hs_monthly', `flow=${flow};month=${latest}`, 'partner,hs,value_usd', 'partner');
    const chapters = [...new Set(mx.map(r => r.hs))].sort(), pv = new Map(mx.map(r => [r.partner + '|' + r.hs, r.value_usd]));
    heatmap(p.body, {rows: partners.map(pn => zh.partner(pn)), cols: chapters, values: partners.map(pn => chapters.map(ch => pv.get(pn + '|' + ch) ?? null)), cellW: 12, cellH: 20, labelWidth: 190, fmt: fmtUSD, log: true,
      onRowClick: (pn, i) => { partner = partners[i]; draw(); }, extra: (pn, j) => names.get(chapters[j]) || ''});
    pa.replaceChildren(); pb.replaceChildren();
    const rows = await q('cn_partner_hs_monthly', `flow=${flow};partner=${partner}`, 'month,hs,value_usd,value_cum_usd', 'month');
    const byCh = new Map(); rows.forEach(r => { if (!byCh.has(r.hs)) byCh.set(r.hs, new Map()); byCh.get(r.hs).set(r.month, r); });
    const top = [...byCh.keys()].map(ch => [ch, byCh.get(ch).get(latest)?.value_usd || 0]).sort((a, b) => b[1] - a[1]);
    const p1 = panel(`${zh.partner(partner)}：HS 章 × 月份（当月额，对数着色）`, '行按最新月排序');
    pa.appendChild(p1.box);
    heatmap(p1.body, {rows: top.map(([ch]) => chLabel(ch)), cols: months.map(m => m.slice(2)), values: top.map(([ch]) => months.map(m => byCh.get(ch).get(m)?.value_usd ?? null)), cellW: 15, cellH: 20, labelWidth: 270, fmt: fmtUSD, log: true});
    const p2 = panel(`${zh.partner(partner)}：前 8 章（当月额）`); pb.appendChild(p2.box);
    lineChart(p2.body, {months, marks, zero: true, yFmt: axisUSD, series: top.slice(0, 8).map(([ch], i) => ({name: chLabel(ch), color: PALETTE[i % PALETTE.length], values: months.map(m => byCh.get(ch).get(m)?.value_usd ?? null)}))});
    chapter = chapter && byCh.has(chapter) ? chapter : (top[0] || [null])[0];
    const p3 = panel(`HS 章按伙伴分解（${latest}）`); pb.appendChild(p3.box);
    const ctrl = h('div', {class: 'controls'}, h('label', {}, 'HS 章'));
    p3.body.appendChild(ctrl);
    const drawCh = async () => {
      ctrl.replaceChildren(h('label', {}, 'HS 章'), select(top.map(([ch]) => [ch, chLabel(ch)]), chapter, v => { chapter = v; drawCh(); }));
      p3.body.querySelectorAll('.chart,.ctitle').forEach(n => n.remove());
      const items = mx.filter(r => r.hs === chapter).sort((a, b) => b.value_usd - a.value_usd).slice(0, 20);
      barChart(p3.body, {title: `${chLabel(chapter)} · ${items.length} 个伙伴`, items: items.map(r => ({label: zh.partner(r.partner), value: r.value_usd})), fmt: fmtUSD, labelWidth: 190});
    };
    await drawCh();
  };
  c.appendChild(select([['exp', '出口'], ['imp', '进口']], 'exp', v => { flow = v; draw(); }));
  await draw();
});

/* ------------------------------------------------------------------ 企业类型（表 6/7，仅累计 → 差分） */
section('enttype', '企业类型 × 监管方式（表 6/7）', async root => {
  const months = monthsInRange(), marks = MARKS();
  let flow = 'exp', regime = '__all';
  const COMP = [['soe', '国有企业', PALETTE[0]], ['fie', '外资企业', PALETTE[1]], ['poe', '私营企业', PALETTE[2]], ['other', '其他', PALETTE[7]]];
  const FIE = [['cjv', '中外合资', PALETTE[4]], ['ejv', '中外合作', PALETTE[5]], ['foe', '外商独资', PALETTE[6]]];
  const draw = async () => {
    const rows = await q('cn_enttype_monthly', `flow=${flow}`, '', 'month');
    const regimes = [...new Set(rows.map(r => r.regime))].sort();
    const byReg = new Map();
    rows.forEach(r => { if (!byReg.has(r.regime)) byReg.set(r.regime, new Map()); byReg.get(r.regime).set(r.month, r); });
    const est = new Set();                                   // 含估算值的月份
    /* 每个监管方式×月的四类企业累计。官方溢出格（NULL）按「合计 = 四类之和」恒等式补齐；
       合计本身缺失时按官方同比与上年同期累计估算（记入 est） */
    const comps = (reg, m) => {
      const byM = byReg.get(reg), r = byM && byM.get(m);
      if (!r) return null;
      const o = {}; COMP.forEach(([k]) => { o[k] = r[k + '_ytd_usd']; });
      let total = r.total_ytd_usd;
      if (total == null) {
        const prev = byM.get(monthAdd(m, -12));
        if (!prev || prev.total_ytd_usd == null || r.yoy_total == null) return null;
        total = prev.total_ytd_usd * (1 + r.yoy_total / 100); est.add(m);
      }
      const miss = COMP.filter(([k]) => o[k] == null);
      if (miss.length > 1) return null;
      if (miss.length === 1) { o[miss[0][0]] = total - COMP.reduce((a, [k]) => a + (o[k] || 0), 0); if (o[miss[0][0]] < 0) return null; }
      return o;
    };
    const regs = regime === '__all' ? regimes : [regime];
    months.forEach(m => regs.forEach(reg => comps(reg, m)));     // 先遍历一遍，收集含估算的月份
    /* 当月值：逐监管方式差分后求和（某方式当月或上月不可用则跳过该方式；累计倒退视为官方修订，丢弃） */
    const monthly = k => months.map(m => {
      let sum = 0, any = false;
      regs.forEach(reg => {
        const c = comps(reg, m); if (!c || c[k] == null) return;
        let v = c[k];
        if (!(m.endsWith('-01') || COMBINED.has(m))) {
          const p = comps(reg, monthAdd(m, -1)); if (!p || p[k] == null) return;
          v -= p[k];
        }
        if (v < -1e6) return;
        sum += v; any = true;
      });
      return any ? sum : null;
    });
    const ytd = k => months.map(m => {
      let sum = 0, any = false;
      regs.forEach(reg => { const c = comps(reg, m); if (c && c[k] != null) { sum += c[k]; any = true; } });
      return any ? sum : null;
    });
    const g = h('div', {class: 'grid g2'});
    const c = h('div', {class: 'controls'}, h('label', {}, '口径'), select([['exp', '出口'], ['imp', '进口']], flow, v => { flow = v; draw(); }),
      h('label', {}, '监管方式'), select([['__all', '全部（各方式合计）'], ...regimes.map(r => [r, zh.regime(r)])], regime, v => { regime = v; draw(); }));
    const estNote = est.size ? ` 估算月份：${[...est].sort().join(', ')}` : '';
    root.replaceChildren(h('h2', {}, '企业类型 × 监管方式（表 6/7）'), note('源表只给年初至今累计；当月值由相邻月累计差分得到（1 月与合并期取累计本身）。' +
      (est.size ? `<b>含估算</b>：官方页面列宽不足导致「一般贸易」等大额累计格溢出为空（${[...est].sort().join(', ')}），这些月份按官方同比与上年同期累计估算，仅用于绘图。` : '')), c, g);
    const ms = COMP.map(([k, name, color]) => ({name, color, values: monthly(k)}));
    const p1 = panel('四类企业占比（当月，差分）' + (est.size ? ' · 含估算' : '')); g.appendChild(p1.box);
    stackedArea(p1.body, {months, series: ms, fmt: fmtUSD});
    const p2 = panel('当月额（差分）' + (est.size ? ' · 含估算' : '')); g.appendChild(p2.box);
    lineChart(p2.body, {months, marks, zero: true, yFmt: axisUSD, series: ms});
    const p3 = panel('年初至今累计（官方值' + (est.size ? '，估算月份见说明' : '') + '）'); g.appendChild(p3.box);
    lineChart(p3.body, {months, marks, zero: true, yFmt: axisUSD, series: COMP.map(([k, name, color]) => ({name, color, values: ytd(k)}))});
    const fieMonths = months.filter(m => regs.some(reg => { const r = byReg.get(reg).get(m); return r && FIE.some(([k]) => r['fie_' + k + '_ytd_usd'] != null); }));
    const p4 = panel('外资企业内部：合资 / 合作 / 独资 占比（当月，差分）', fieMonths.length ? `${fieMonths[0]} → ${fieMonths[fieMonths.length - 1]}` : '无数据'); g.appendChild(p4.box);
    if (fieMonths.length) {
      const fieMonthly = k => fieMonths.map(m => {
        let sum = 0, any = false;
        regs.forEach(reg => { const byM = byReg.get(reg), r = byM.get(m), col = 'fie_' + k + '_ytd_usd'; if (!r || r[col] == null) return; let v = r[col];
          if (!(m.endsWith('-01') || COMBINED.has(m))) { const p = byM.get(monthAdd(m, -1)); if (!p || p[col] == null) return; v -= p[col]; }
          if (v < -1e6) return; sum += v; any = true; });
        return any ? sum : null;
      });
      stackedArea(p4.body, {months: fieMonths, series: FIE.map(([k, name, color]) => ({name, color, values: fieMonthly(k)})), fmt: fmtUSD});
    }
    const lm = months[months.length - 1];
    const p5 = panel(`${lm} 年初至今累计与官方同比（${flow === 'exp' ? '出口' : '进口'}，按监管方式）` + estNote); root.appendChild(p5.box);
    const cell = (v, m) => v == null ? '—' : (est.has(m) ? '≈ ' : '') + fmtUSD(v);
    p5.body.appendChild(table(['监管方式', '合计 YTD', '国有', '外资', '私营', '其他', '同比：合计', '国有', '外资', '私营', '其他'],
      rows.filter(r => r.month === lm).sort((a, b) => (b.total_ytd_usd || 0) - (a.total_ytd_usd || 0)).map(r => {
        const o = comps(r.regime, lm) || {};
        const tot = r.total_ytd_usd != null ? fmtUSD(r.total_ytd_usd) : o.soe != null ? '≈ ' + fmtUSD(COMP.reduce((a, [k]) => a + o[k], 0)) : '—';
        return [zh.regime(r.regime), tot, cell(o.soe, lm), cell(o.fie, lm), cell(o.poe, lm), cell(o.other, lm), fmtPct(r.yoy_total), fmtPct(r.yoy_soe), fmtPct(r.yoy_fie), fmtPct(r.yoy_poe), fmtPct(r.yoy_other)];
      })));
  };
  await draw();
});

/* ------------------------------------------------------------------ 重点商品（表 13/14） */
section('commodities', '重点商品量值（表 13/14）', async root => {
  const months = monthsInRange(), marks = MARKS(), latest = months[months.length - 1];
  let flow = 'exp', sel = null, search = '', view = 'm', rankMonth = latest, rankN = 25, group = '';
  const draw = async () => {
    const all = await q('cn_commodity_monthly', `flow=${flow}`, '', 'month');
    /* 历年拼写/单复数变体（Ship/Ships…）按同一中文名合并，得到 2019 年起的连续序列 */
    const key = zh.commodityKey, alias = zh.commodityAlias;
    /* 官方列表按首格缩进分层：商品组 › 类别 › 子类（parent 为直接上级），据此做分组筛选 */
    const parentOf = new Map(); all.forEach(r => parentOf.set(key(r.commodity), r.parent ? key(r.parent) : null));   // 行按月升序，最新一期的层级生效
    const pathOf = k => { const p = [k]; while (p.length < 6 && parentOf.get(p[0]) && !p.includes(parentOf.get(p[0]))) p.unshift(parentOf.get(p[0])); return p; };
    const rootOf = k => pathOf(k)[0];
    const latestAll = new Map(all.filter(r => r.month === latest).map(r => [key(r.commodity), r.value_usd || 0]));
    const parentVals = new Set([...parentOf.values()].filter(Boolean));
    const groups = [...new Set(all.map(r => rootOf(key(r.commodity))))].filter(g => parentVals.has(g))
      .sort((x, y) => (latestAll.get(y) || 0) - (latestAll.get(x) || 0));
    const rows = group ? all.filter(r => rootOf(key(r.commodity)) === group) : all;
    const byC = new Map(); rows.forEach(r => { const k = key(r.commodity); if (!byC.has(k)) byC.set(k, []); byC.get(k).push(r); });
    byC.forEach(a => a.sort((x, y) => x.month.localeCompare(y.month)));
    const latestVal = k => { const a = byC.get(k), r = a && a.find(r => r.month === latest); return r && r.value_usd != null ? r.value_usd : null; };   // 官方 '-'/溢出格为 NULL
    const sorted = [...byC.keys()].sort((a, b) => (latestVal(b) || 0) - (latestVal(a) || 0));
    if (!sel || !byC.has(sel)) sel = sorted[0] || null;
    const c = h('div', {class: 'controls'}, h('label', {}, '方向'), select([['exp', '出口商品（表 13）'], ['imp', '进口商品（表 14）']], flow, v => { flow = v; sel = null; group = ''; draw(); }),
      h('label', {}, '分组'), select([['', `全部分组（${groups.length} 组）`], ...groups.map(g => [g, g])], group, v => { group = v; sel = null; draw(); }));
    const g = h('div', {class: 'grid g2'});
    root.replaceChildren(h('h2', {}, '重点商品量值（表 13/14）'), note('当月数量、金额、年初累计量值与官方同比。数量单位按源表代码换算到自然单位（万吨→吨、亿个→个…）后再计算单价 = 当月金额 ÷ 当月数量；单位历年有变的商品按自然单位分段显示。官方列表按缩进分层（商品组 › 类别 › 子类），2019 年另以「其中」标出子项。历年拼写/单复数变体按同一商品合并为连续序列；搜索框可按中文或英文原名检索。'), c, g);
    /* 左：搜索 + 列表 */
    const left = h('div'); g.appendChild(left);
    if (!sel) { left.appendChild(note('该范围内没有商品')); return; }
    const inp = h('input', {type: 'text', placeholder: '搜索商品…', value: search, style: 'width:100%'});
    inp.addEventListener('input', () => { search = inp.value.trim().toLowerCase(); fillList(); });
    left.appendChild(inp);
    const list = h('div', {class: 'list'}); left.appendChild(list);
    const unitText = a => { const u = [...new Set(a.map(r => r.unit).filter(Boolean))]; return u.length ? u.map(x => UNITS[x] ? UNITS[x][2] : x).join('/') : '仅金额'; };
    const fillList = () => {
      list.replaceChildren();
      sorted.filter(k => { const t = (k + ' ' + zh.commodity(k) + ' ' + (alias.get(k) || '')).toLowerCase(); return !search || t.includes(search); }).slice(0, 200).forEach(k => {
        const a = byC.get(k);
        const path = pathOf(k), parent = path.length >= 3 ? path[path.length - 2] : null;
        const b = h('button', {type: 'button', class: k === sel ? 'sel' : '', title: '层级：' + path.map(zh.commodity).join(' › ')},
          h('span', {}, ...(parent ? [h('i', {class: 'par'}, zh.commodity(parent) + ' › '), zh.commodity(k)] : [zh.commodity(k)])), h('b', {}, `${unitText(a)} · ${latestVal(k) == null ? '—' : fmtUSD(latestVal(k))}`));
        b.addEventListener('click', () => { sel = k; draw(); });
        list.appendChild(b);
      });
    };
    fillList();
    const right = h('div'); g.appendChild(right);
    const a = byC.get(sel), byM = new Map(a.map(r => [r.month, r])), cname = zh.commodity(sel);
    const cum = view === 'cum';
    const natural = r => r.unit && UNITS[r.unit] ? [r[cum ? 'qty_cum' : 'qty_m'] * UNITS[r.unit][0], UNITS[r.unit][1]] : [null, null];
    const units = [...new Set(months.map(m => byM.has(m) ? natural(byM.get(m))[1] : null).filter(Boolean))];
    const valueS = months.map(m => byM.has(m) ? byM.get(m)[cum ? 'value_cum_usd' : 'value_usd'] : null);
    const info = h('div');
    right.appendChild(info);
    const pA = panel(`${cname}：金额（柱，左轴）与数量（线，右轴）`, cum ? '年初累计' : '当月值');
    right.appendChild(pA.box);
    lineChart(pA.body, {months, marks, zero: true, yFmt: axisUSD, series: [
      {name: '金额', values: valueS, color: PALETTE[7], type: 'bar', fmt: fmtUSD},
      ...units.map((u, i) => ({name: `数量（${u}）`, values: months.map(m => byM.has(m) ? (natural(byM.get(m))[1] === u ? natural(byM.get(m))[0] : null) : null), color: PALETTE[i], axis: 'right', fmt: v => fmtQty(v, u), width: 2})),
    ], y2Fmt: units.length === 1 ? axisQty(units[0]) : v => fmtInt(v)});
    const pB = panel('单价 = 金额 ÷ 数量', '美元 / 自然单位；单位切换处分段'); right.appendChild(pB.box);
    const price = r => { const [q] = natural(r); const v = r[cum ? 'value_cum_usd' : 'value_usd']; return q && v != null ? v / q : null; };
    if (units.length) lineChart(pB.body, {months, marks, zero: true, yFmt: units.length === 1 ? axisPrice(units[0]) : axisUSD, series: units.map((u, i) => ({name: `单价（美元/${u}）`, values: months.map(m => byM.has(m) && natural(byM.get(m))[1] === u ? price(byM.get(m)) : null), color: PALETTE[i], fmt: fmtPrice(u)}))});
    else pB.body.appendChild(note('该商品源表仅给金额，无数量。'));
    const pC = panel('同比（按当月值计算）', '%；合并期/缺期及其次年同月不计算'); right.appendChild(pC.box);
    const qtySeries = u => months.map(m => byM.has(m) && natural(byM.get(m))[1] === u ? natural(byM.get(m))[0] : null);
    lineChart(pC.body, {months, marks, zero: true, yFmt: axisPct, series: [{name: '金额同比', values: yoyOf(months.map(m => byM.has(m) ? byM.get(m).value_usd : null), months), color: PALETTE[7], fmt: fmtPct},
      ...units.map((u, i) => ({name: `数量同比（${u}）`, values: yoyOf(qtySeries(u), months), color: PALETTE[i], fmt: fmtPct}))]});
    info.replaceChildren(kpi(`${latest} 当月金额`, fmtUSD(byM.has(latest) ? byM.get(latest).value_usd : null), yoyHtml(byM.has(latest) ? byM.get(latest).yoy_value : null)),
      kpi(`${latest} 当月数量`, byM.has(latest) ? fmtQty(...natural(byM.get(latest))) : '—', byM.has(latest) ? `源表单位 ${byM.get(latest).unit || '—'}` : ''),
      kpi(`${latest} 单价`, byM.has(latest) && natural(byM.get(latest))[1] ? fmtPrice(natural(byM.get(latest))[1])(price(byM.get(latest))) : '—', natural(byM.get(latest))[1] ? `美元/${natural(byM.get(latest))[1]}` : ''),
      kpi('覆盖', `${a.length} 个月`, `${a[0].month} → ${a[a.length - 1].month}；单位：${unitText(a)}` + (pathOf(sel).length > 1 ? `<br>层级：${pathOf(sel).map(zh.commodity).join(' › ')}` : '')));
    /* 下方：排名 + 热力图 + 明细 */
    const c2 = h('div', {class: 'controls'}, h('label', {}, '月份'), select(months.filter(m => rows.some(r => r.month === m)).reverse(), rankMonth, v => { rankMonth = v; draw(); }),
      h('label', {}, '口径'), select([['m', '当月'], ['cum', '年初累计']], view, v => { view = v; draw(); }), h('label', {}, '前 N'), select([[15, '15'], [25, '25'], [40, '40']], rankN, v => { rankN = +v; draw(); }));
    root.appendChild(c2);
    const g2 = h('div', {class: 'grid g2'}); root.appendChild(g2);
    const rank = [...byC.keys()].map(k => { const r = byC.get(k).find(r => r.month === rankMonth); return [k, r]; }).filter(([, r]) => r && r[cum ? 'value_cum_usd' : 'value_usd'] != null)
      .sort((x, y) => y[1][cum ? 'value_cum_usd' : 'value_usd'] - x[1][cum ? 'value_cum_usd' : 'value_usd']).slice(0, rankN);
    const zhc = new Map(rank.map(([k]) => [k, zh.commodity(k)]));
    const pR = panel(`${rankMonth} ${flow === 'exp' ? '出口' : '进口'}商品金额排名（前 ${rank.length}，${cum ? '年初累计' : '当月'}）`, '悬停看数量、单价与同比'); g2.appendChild(pR.box);
    barChart(pR.body, {items: rank.map(([k, r]) => { const [qq, u] = natural(r); return {label: zhc.get(k), value: r[cum ? 'value_cum_usd' : 'value_usd'], color: k === sel ? PALETTE[2] : PALETTE[0],
      extra: `数量 ${qq != null ? fmtQty(qq, u) + '（' + r.unit + '）' : '—'} · 单价 ${qq != null ? fmtPrice(u)(price(r)) : '—'} · 同比 ${fmtPct(r.yoy_value)}`}; }), fmt: fmtUSD});
    const pT = panel(`${cname}：月度明细`, '源表单位代码原样；换算数量 = 源数量 × 换算系数'); g2.appendChild(pT.box);
    pT.body.appendChild(table(['月份', '单位', '源数量', '换算数量', '金额', '单价', '累计数量', '累计金额', '同比(量)', '同比(值)'],
      [...a].reverse().map(r => { const [qq, u] = natural(r); const [qc, uc] = r.unit && UNITS[r.unit] ? [r.qty_cum * UNITS[r.unit][0], UNITS[r.unit][1]] : [null, null]; return [
        r.month + (flagged(r.month) ? ' ◆' : ''), r.unit || '—', fmtInt(r.qty_m), qq != null ? fmtQty(qq, u) : '—', fmtUSD(r.value_usd), qq != null ? fmtPrice(u)(price(r)) : '—', qc != null ? fmtQty(qc, uc) : '—', fmtUSD(r.value_cum_usd), fmtPct(r.yoy_qty), fmtPct(r.yoy_value)]; })));
  };
  await draw();
});

/* ------------------------------------------------------------------ 重点商品 × 监管方式（表 17/18） */
section('creg', '重点商品 × 监管方式（表 17/18）', async root => {
  const months = monthsInRange(), marks = MARKS();
  let flow = 'exp', sel = null;
  const REG = [['ordinary', '一般贸易', PALETTE[0]], ['processing', '加工贸易', PALETTE[1]], ['bonded', '保税', PALETTE[2]], ['other', '其他', PALETTE[7]]];
  const draw = async () => {
    const rows = await q('cn_commodity_regime_monthly', `flow=${flow}`, '', 'month');
    const key = zh.commodityKey;                                     // 拼写变体按同一中文名合并
    const names = [...new Set(rows.map(r => key(r.commodity)))].sort();
    const latest = months[months.length - 1];
    const latestVal = k => { const r = rows.find(r => key(r.commodity) === k && r.month === latest && r.regime === 'ordinary'); return r ? (r.value_ytd_usd || 0) : 0; };
    names.sort((a, b) => latestVal(b) - latestVal(a));
    if (!sel || !names.includes(sel)) sel = names[0];
    const c = h('div', {class: 'controls'}, h('label', {}, '方向'), select([['exp', '出口（表 17）'], ['imp', '进口（表 18）']], flow, v => { flow = v; sel = null; draw(); }),
      h('label', {}, '商品'), select(names.map(n => [n, n]), sel, v => { sel = v; draw(); }));
    const pick = rows.filter(r => key(r.commodity) === sel), byM = new Map(pick.map(r => [r.month + '|' + r.regime, r]));
    const getYtd = (reg, col) => m => { const r = byM.get(m + '|' + reg); return r && r[col] != null ? r[col] : null; };
    const unit = pick.find(r => r.unit)?.unit, nat = unit && UNITS[unit] ? UNITS[unit] : null;
    const g = h('div', {class: 'grid g2'});
    root.replaceChildren(h('h2', {}, '重点商品 × 监管方式（表 17/18）'), note('源表只给年初至今累计（量与值）；当月值由相邻月差分得到。'), c, g);
    const p1 = panel(`${zh.commodity(sel)}：四种监管方式的金额占比（当月，差分）`); g.appendChild(p1.box);
    stackedArea(p1.body, {months, series: REG.map(([reg, name, color]) => ({name, color, values: diffYtd(getYtd(reg, 'value_ytd_usd'), months)})), fmt: fmtUSD});
    const p2 = panel('当月金额（差分）'); g.appendChild(p2.box);
    lineChart(p2.body, {months, marks, zero: true, yFmt: axisUSD, series: REG.map(([reg, name, color]) => ({name, color, values: diffYtd(getYtd(reg, 'value_ytd_usd'), months)}))});
    const p3 = panel(`年初至今累计金额（官方值）`); g.appendChild(p3.box);
    lineChart(p3.body, {months, marks, zero: true, yFmt: axisUSD, series: REG.map(([reg, name, color]) => ({name, color, values: months.map(getYtd(reg, 'value_ytd_usd'))}))});
    const p4 = panel(nat ? `年初至今累计数量（官方值，${nat[1]}）` : '数量（源表无单位）'); g.appendChild(p4.box);
    lineChart(p4.body, {months, marks, zero: true, yFmt: nat ? axisQty(nat[1]) : axisUSD, series: REG.map(([reg, name, color]) => ({name, color, values: months.map(m => { const v = getYtd(reg, 'qty_ytd')(m); return v == null || !nat ? null : v * nat[0]; })}))});
    const p5 = panel(`${latest} 年初至今累计：按监管方式`, `源表单位 ${unit || '—'}`); root.appendChild(p5.box);
    p5.body.appendChild(table(['监管方式', '累计金额', '累计数量', '占比', '同比(值)', '同比(量)'], REG.map(([reg, name]) => { const r = byM.get(latest + '|' + reg); const tot = REG.reduce((s, [g2]) => s + (byM.get(latest + '|' + g2)?.value_ytd_usd || 0), 0);
      return [name, fmtUSD(r?.value_ytd_usd), r && r.qty_ytd != null ? fmtInt(r.qty_ytd) : '—', r && tot ? (r.value_ytd_usd / tot * 100).toFixed(1) + '%' : '—', fmtPct(r?.yoy_value), fmtPct(r?.yoy_qty)]; })));
  };
  await draw();
});

/* ------------------------------------------------------------------ 启动 */
(async function boot() {
  API.meta = await (await fetch('/api/meta')).json();
  const last = API.meta.months[API.meta.months.length - 1];
  for (let m = '2019-01'; m <= last; m = monthAdd(m, 1)) ALL_MONTHS.push(m);
  API.meta.issues.forEach(i => { if (i.p_start !== i.month) { COMBINED.set(i.month, `${+i.p_start.slice(5)}–${+i.month.slice(5)} 月合计（当年合并发布）`); COMBINED_START.set(i.month, i.p_start); } });
  ALL_MONTHS.forEach(m => { if (!API.meta.issues.some(i => i.month === m)) GAPS.set(m, '官网缺期（英文归档无此期）'); });
  RANGE.to = last;
  $('#dbinfo').textContent = `${API.meta.months.length} 期 · ${API.meta.months[0]} → ${last} · 发布 ${API.meta.issues[API.meta.issues.length - 1].published}`;
  const from = $('#from'), to = $('#to');
  ALL_MONTHS.forEach(m => { from.appendChild(new Option(m, m)); to.appendChild(new Option(m, m)); });
  from.value = RANGE.from; to.value = RANGE.to;
  const apply = () => { if (from.value > to.value) [from.value, to.value] = [to.value, from.value]; RANGE.from = from.value; RANGE.to = to.value; rerender(); };
  from.addEventListener('change', apply); to.addEventListener('change', apply);
  SECTIONS.forEach(s => { const b = h('button', {type: 'button', 'data-id': s.id}, s.title.replace(/（.*$/, '')); b.addEventListener('click', () => show(s.id)); nav.appendChild(b); });
  await show(location.hash.slice(1) || 'overview');
})();
