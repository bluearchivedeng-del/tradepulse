'use strict';
/* 轻量 SVG 图表库（原生 JS，无外部依赖）：折线/柱、横向排名、分组柱、热力图、占比堆叠面积 */
const NS = 'http://www.w3.org/2000/svg';
const PALETTE = ['#2563eb', '#dc2626', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#be185d', '#65a30d', '#ea580c', '#4b5563', '#0d9488', '#9333ea'];

// 提示框经 innerHTML 渲染：来自数据库的标签(月份/系列名/行名)一律先转义，只有代码自建的片段(cfg.extra 等)保持 HTML
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
function svgEl(tag, attrs, parent) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
  if (parent) parent.appendChild(n);
  return n;
}
function h(tag, attrs, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'class') n.className = v;
    else if (k === 'html') n.innerHTML = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const c of children) if (c != null) n.append(c.nodeType ? c : document.createTextNode(c));
  return n;
}
function niceTicks(lo, hi, n = 5) {
  if (!(hi > lo)) hi = lo + 1;
  const span = hi - lo, step0 = Math.pow(10, Math.floor(Math.log10(span / n)));
  const err = span / n / step0;
  const step = step0 * (err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1);
  const start = Math.ceil(lo / step) * step, ticks = [];
  for (let v = start; v <= hi + step * 1e-9; v += step) ticks.push(+v.toFixed(10));
  return ticks;
}
function lerpColor(stops, t) {   // stops: [[t, [r,g,b]], ...]
  t = Math.max(0, Math.min(1, t));
  for (let i = 1; i < stops.length; i++) {
    if (t <= stops[i][0]) {
      const [t0, c0] = stops[i - 1], [t1, c1] = stops[i], u = (t - t0) / (t1 - t0 || 1);
      return `rgb(${c0.map((v, k) => Math.round(v + (c1[k] - v) * u)).join(',')})`;
    }
  }
  return `rgb(${stops[stops.length - 1][1].join(',')})`;
}
const SEQ = [[0, [239, 246, 255]], [0.5, [96, 165, 250]], [1, [29, 78, 216]]];
const DIV = [[0, [29, 78, 216]], [0.5, [255, 255, 255]], [1, [220, 38, 38]]];

class Tip {
  constructor(host) { this.el = h('div', {class: 'tip'}); host.appendChild(this.el); }
  show(html, x, y) {
    this.el.innerHTML = html; this.el.style.display = 'block';
    const r = this.el.getBoundingClientRect();
    this.el.style.left = Math.max(4, x + 14 + r.width > window.innerWidth ? x - r.width - 14 : x + 14) + 'px';
    this.el.style.top = (y + 14) + 'px';
  }
  hide() { this.el.style.display = 'none'; }
}
function panel(title, subtitle) {
  const box = h('section', {class: 'panel'});
  if (title) box.appendChild(h('h3', {}, title, subtitle ? h('span', {class: 'sub'}, ' ' + subtitle) : null));
  const body = h('div', {class: 'panel-body'}); box.appendChild(body);
  return {box, body};
}
function legend(container, items, onToggle) {
  const lg = h('div', {class: 'legend'});
  items.forEach((it, i) => {
    const b = h('button', {class: 'lg' + (it.hidden ? ' off' : ''), type: 'button'},
      h('i', {style: `background:${it.color}`}), it.name);
    b.addEventListener('click', () => { it.hidden = !it.hidden; b.classList.toggle('off'); onToggle && onToggle(it, i); });
    lg.appendChild(b);
  });
  container.appendChild(lg);
}

/* 折线/柱：months 为等距 X 轴；series[].values 为与 months 对齐的数组（null 断开） */
function lineChart(container, cfg) {
  const months = cfg.months, n = months.length;
  const W = Math.max(container.clientWidth || 800, 520), H = cfg.height || 340;
  const ml = 80, mr = cfg.series.some(s => s.axis === 'right') ? 80 : 24, mt = 16, mb = 42;
  const iw = W - ml - mr, ih = H - mt - mb;
  const x = i => ml + (i + 0.5) * iw / n;
  const svg = svgEl('svg', {viewBox: `0 0 ${W} ${H}`, width: '100%', height: H, class: 'chart'}, container);
  const tip = new Tip(container);
  const redraw = () => {
    svg.innerHTML = '';
    const left = cfg.series.filter(s => s.axis !== 'right' && !s.hidden);
    const right = cfg.series.filter(s => s.axis === 'right' && !s.hidden);
    const extent = (arr, pick) => {
      let lo = Infinity, hi = -Infinity;
      arr.forEach(s => s.values.forEach(v => { if (v != null && isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }));
      if (lo === Infinity) return [0, 1];
      if (cfg.zero || hi < 0) lo = Math.min(lo, 0);
      if (cfg.zero && hi < 0) hi = 0;
      if (lo === hi) { lo -= 1; hi += 1; }
      const pad = (hi - lo) * 0.06; return [lo - pad, hi + pad];
    };
    const [l0, l1] = extent(left), [r0, r1] = extent(right);
    const yl = v => mt + ih - (v - l0) / (l1 - l0) * ih, yr = v => mt + ih - (v - r0) / (r1 - r0) * ih;
    const y = s => s.axis === 'right' ? yr : yl;
    const lt = niceTicks(l0, l1), rt = niceTicks(r0, r1);
    lt.forEach(t => {
      svgEl('line', {x1: ml, x2: ml + iw, y1: yl(t), y2: yl(t), class: 'grid'}, svg);
      svgEl('text', {x: ml - 8, y: yl(t) + 4, class: 'tick', 'text-anchor': 'end'}, svg).textContent = cfg.yFmt(t);
    });
    if (right.length) rt.forEach(t => {
      svgEl('text', {x: ml + iw + 8, y: yr(t) + 4, class: 'tick'}, svg).textContent = (cfg.y2Fmt || cfg.yFmt)(t);
    });
    const every = Math.max(1, Math.ceil(n / Math.floor(iw / 64)));
    months.forEach((m, i) => {
      if (i % every === 0 && ((n - 1 - i) * (iw / n) >= 64 || i === 0)) svgEl('text', {x: x(i), y: H - 14, class: 'tick', 'text-anchor': 'middle'}, svg).textContent = m;
      if (cfg.marks && cfg.marks[m]) svgEl('path', {d: `M${x(i) - 5},${H - mb + 2} l10,0 l-5,7 z`, class: 'mark'}, svg).appendChild(svgEl('title')).textContent = m + '：' + cfg.marks[m];
    });
    const bw = Math.max(1, iw / n * 0.7), nb = cfg.series.filter(s => s.type === 'bar').length;
    cfg.series.filter(s => !s.hidden).forEach(s => {
      const yy = y(s);
      if (s.type === 'bar') {
        const bi = cfg.series.filter(q => q.type === 'bar').indexOf(s), w = bw / Math.max(1, nb);
        s.values.forEach((v, i) => { if (v != null && isFinite(v)) svgEl('rect', {x: x(i) - bw / 2 + bi * w, y: Math.min(yy(Math.max(v, 0)), yy(0)), width: w, height: Math.abs(yy(0) - yy(v)), fill: s.color, opacity: 0.85}, svg); });
      } else {
        let d = '', pen = false;
        s.values.forEach((v, i) => { if (v != null && isFinite(v)) { d += (pen ? 'L' : 'M') + x(i).toFixed(1) + ',' + yy(v).toFixed(1); pen = true; } else pen = false; });
        if (d) svgEl('path', {d, fill: 'none', stroke: s.color, 'stroke-width': s.width || 1.8, 'stroke-dasharray': s.dash || null}, svg);
      }
    });
    const guide = svgEl('line', {x1: 0, x2: 0, y1: mt, y2: mt + ih, class: 'guide', visibility: 'hidden'}, svg);
    const dots = svgEl('g', {visibility: 'hidden'}, svg);
    const ov = svgEl('rect', {x: ml, y: mt, width: iw, height: ih, fill: 'transparent'}, svg);
    ov.addEventListener('mousemove', ev => {
      const r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) * W / r.width;
      const i = Math.max(0, Math.min(n - 1, Math.floor((px - ml) / (iw / n))));
      guide.setAttribute('x1', x(i)); guide.setAttribute('x2', x(i)); guide.setAttribute('visibility', 'visible');
      dots.innerHTML = ''; let html = `<b>${esc(months[i])}</b>`;
      cfg.series.filter(s => !s.hidden).forEach(s => {
        const v = s.values[i];
        if (v != null && isFinite(v)) svgEl('circle', {cx: x(i), cy: y(s)(v), r: 3.5, fill: s.color, stroke: '#fff'}, dots);
        html += `<div><i style="background:${s.color}"></i>${esc(s.name)} <b>${(s.fmt || cfg.tipFmt || cfg.yFmt)(v)}</b></div>`;
      });
      dots.setAttribute('visibility', 'visible');
      tip.show(html, ev.clientX, ev.clientY);
    });
    ov.addEventListener('mouseleave', () => { guide.setAttribute('visibility', 'hidden'); dots.setAttribute('visibility', 'hidden'); tip.hide(); });
  };
  if (cfg.title) container.appendChild(h('div', {class: 'ctitle'}, cfg.title, cfg.subtitle ? h('span', {class: 'sub'}, ' ' + cfg.subtitle) : null));
  if (!cfg.hideLegend) legend(container, cfg.series, redraw);
  redraw();
  return redraw;
}

/* 横向排名条 */
function barChart(container, cfg) {
  if (cfg.title) container.appendChild(h('div', {class: 'ctitle'}, cfg.title, cfg.subtitle ? h('span', {class: 'sub'}, ' ' + cfg.subtitle) : null));
  const items = cfg.items, W = Math.max(container.clientWidth || 800, 520), lh = 26, lw = cfg.labelWidth || 210;
  const H = items.length * lh + 10, bw = W - lw - 110;
  const svg = svgEl('svg', {viewBox: `0 0 ${W} ${H}`, width: '100%', height: H, class: 'chart'}, container);
  const tip = new Tip(container);
  const mx = Math.max(1e-9, ...items.map(it => Math.max(it.value, it.value2 || 0)));
  items.forEach((it, i) => {
    const yy = i * lh + 4;
    const row = svgEl('g', {class: 'brow'}, svg);
    const t = svgEl('text', {x: lw - 8, y: yy + 15, class: 'lbl', 'text-anchor': 'end'}, row); fitText(t, it.label, lw - 10);
    const w1 = Math.abs(it.value) / mx * bw, w2 = it.value2 != null ? Math.abs(it.value2) / mx * bw : 0;
    svgEl('rect', {x: lw, y: yy + 3, width: w1, height: it.value2 != null ? 8 : 15, fill: it.color || PALETTE[0]}, row);
    if (it.value2 != null) svgEl('rect', {x: lw, y: yy + 13, width: w2, height: 8, fill: it.color2 || PALETTE[1]}, row);
    svgEl('text', {x: lw + Math.max(w1, w2) + 6, y: yy + 17, class: 'val'}, row).textContent = cfg.fmt(it.value) + (it.value2 != null ? ' / ' + cfg.fmt(it.value2) : '');
    row.addEventListener('mousemove', ev => tip.show(`<b>${esc(it.label)}</b><div>${cfg.name || ''} ${cfg.fmt(it.value)}</div>` + (it.value2 != null ? `<div>${cfg.name2 || ''} ${cfg.fmt(it.value2)}</div>` : '') + (it.extra ? `<div>${it.extra}</div>` : ''), ev.clientX, ev.clientY));
    row.addEventListener('mouseleave', () => tip.hide());
  });
  return svg;
}

/* 占比堆叠面积（各 series 份额，自动归一） */
function stackedArea(container, cfg) {
  const months = cfg.months, n = months.length;
  const W = Math.max(container.clientWidth || 800, 520), H = cfg.height || 320, ml = 64, mr = 24, mt = 16, mb = 42;
  const iw = W - ml - mr, ih = H - mt - mb, x = i => ml + (i + 0.5) * iw / n;
  const svg = svgEl('svg', {viewBox: `0 0 ${W} ${H}`, width: '100%', height: H, class: 'chart'}, container);
  const tip = new Tip(container);
  const redraw = () => {
    svg.innerHTML = '';
    const series = cfg.series.filter(s => !s.hidden);
    const tot = months.map((_, i) => series.reduce((a, s) => a + (s.values[i] || 0), 0));
    const share = series.map(s => s.values.map((v, i) => tot[i] ? (v || 0) / tot[i] : null));
    const y = v => mt + ih - v * ih;
    [0, 0.25, 0.5, 0.75, 1].forEach(t => { svgEl('line', {x1: ml, x2: ml + iw, y1: y(t), y2: y(t), class: 'grid'}, svg); svgEl('text', {x: ml - 8, y: y(t) + 4, class: 'tick', 'text-anchor': 'end'}, svg).textContent = Math.round(t * 100) + '%'; });
    const every = Math.max(1, Math.ceil(n / Math.floor(iw / 72)));
    months.forEach((m, i) => { if (i % every === 0 && ((n - 1 - i) * (iw / n) >= 64 || i === 0)) svgEl('text', {x: x(i), y: H - 14, class: 'tick', 'text-anchor': 'middle'}, svg).textContent = m; });
    const base = months.map(() => 0);
    series.forEach((s, k) => {
      const top = share[k].map((v, i) => v == null ? base[i] : base[i] + v);
      let d = '';
      months.forEach((_, i) => { d += (i ? 'L' : 'M') + x(i).toFixed(1) + ',' + y(top[i]).toFixed(1); });
      for (let i = n - 1; i >= 0; i--) d += 'L' + x(i).toFixed(1) + ',' + y(base[i]).toFixed(1);
      svgEl('path', {d: d + 'Z', fill: s.color, opacity: 0.85}, svg);
      share[k].forEach((v, i) => { if (v != null) base[i] = top[i]; });
    });
    const guide = svgEl('line', {x1: 0, x2: 0, y1: mt, y2: mt + ih, class: 'guide', visibility: 'hidden'}, svg);
    const ov = svgEl('rect', {x: ml, y: mt, width: iw, height: ih, fill: 'transparent'}, svg);
    ov.addEventListener('mousemove', ev => {
      const r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) * W / r.width, i = Math.max(0, Math.min(n - 1, Math.floor((px - ml) / (iw / n))));
      guide.setAttribute('x1', x(i)); guide.setAttribute('x2', x(i)); guide.setAttribute('visibility', 'visible');
      let html = `<b>${esc(months[i])}</b>`; series.forEach((s, k) => { html += `<div><i style="background:${s.color}"></i>${esc(s.name)} ${(share[k][i] * 100).toFixed(1)}% <b>${cfg.fmt(s.values[i])}</b></div>`; });
      if (tot[i]) html += `<div>合计 ${cfg.fmt(tot[i])}</div>`;
      tip.show(html, ev.clientX, ev.clientY);
    });
    ov.addEventListener('mouseleave', () => { guide.setAttribute('visibility', 'hidden'); tip.hide(); });
  };
  if (cfg.title) container.appendChild(h('div', {class: 'ctitle'}, cfg.title, cfg.subtitle ? h('span', {class: 'sub'}, ' ' + cfg.subtitle) : null));
  legend(container, cfg.series, redraw);
  redraw();
  return redraw;
}

/* 热力图：rows × cols，values[r][c] */
/* 按实际字形宽度把文本截断到 maxW 像素（中文/数字/字母宽度各异，不能按字数估算）；截断时加省略号，全名放进 <title> 悬停可见 */
function fitText(t, s, maxW) {
  t.textContent = s;
  if (t.getBBox().width <= maxW) return s;
  const u = [...s]; let lo = 0, hi = u.length;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; t.textContent = u.slice(0, mid).join('') + '…'; if (t.getBBox().width <= maxW) lo = mid; else hi = mid - 1; }
  t.textContent = u.slice(0, lo).join('') + '…';
  svgEl('title', {}, t).textContent = s;
  return t.textContent;
}
function heatmap(container, cfg) {
  const rows = cfg.rows, cols = cfg.cols, cellW = cfg.cellW || 15, cellH = cfg.cellH || 20, lw = cfg.labelWidth || 230;
  const W = lw + cols.length * cellW + 10, H = 26 + rows.length * cellH;
  const svg = svgEl('svg', {viewBox: `0 0 ${W} ${H}`, width: '100%', height: H, class: 'chart hm', preserveAspectRatio: 'xMinYMin meet'}, container);
  const tip = new Tip(container);
  let lo = Infinity, hi = -Infinity;
  cfg.values.forEach(r => r.forEach(v => { if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }));
  if (cfg.symmetric) { const a = Math.max(Math.abs(lo), Math.abs(hi)); lo = -a; hi = a; }
  if (cfg.domain) [lo, hi] = cfg.domain;
  if (cfg.log) { lo = Math.log10(Math.max(lo, cfg.logFloor || 1e6)); hi = Math.log10(Math.max(hi, lo + 1)); }
  const col = v => { if (v == null) return '#f3f4f6'; let t = (cfg.log ? Math.log10(Math.max(v, cfg.logFloor || 1e6)) : v); t = (t - lo) / (hi - lo || 1); return lerpColor(cfg.scale === 'div' ? DIV : SEQ, t); };
  const every = Math.max(1, Math.ceil(cols.length / Math.floor(cols.length * cellW / 56)));
  cols.forEach((c, j) => { if (j % every === 0) svgEl('text', {x: lw + j * cellW + cellW / 2, y: 12, class: 'tick', 'text-anchor': 'middle'}, svg).textContent = c; });
  rows.forEach((rl, i) => {
    const y = 18 + i * cellH;
    const t = svgEl('text', {x: lw - 6, y: y + cellH * 0.72, class: 'lbl', 'text-anchor': 'end'}, svg); fitText(t, rl, lw - 8);
    if (cfg.onRowClick) { t.classList.add('clickable'); t.addEventListener('click', () => cfg.onRowClick(rl, i)); }
    cfg.values[i].forEach((v, j) => {
      const r = svgEl('rect', {x: lw + j * cellW, y, width: cellW - 1, height: cellH - 1, fill: col(v)}, svg);
      if (v != null) {
        r.addEventListener('mousemove', ev => tip.show(`<b>${esc(rl)}</b><div>${esc(cols[j])}：${cfg.fmt(v)}${cfg.extra ? '<div>' + cfg.extra(rl, j, v) + '</div>' : ''}</div>`, ev.clientX, ev.clientY));
        r.addEventListener('mouseleave', () => tip.hide());
      }
    });
  });
  if (cfg.title) container.appendChild(h('div', {class: 'ctitle'}, cfg.title, cfg.subtitle ? h('span', {class: 'sub'}, ' ' + cfg.subtitle) : null));
  if (cfg.legendLabels) container.appendChild(h('div', {class: 'hmlegend'}, cfg.legendLabels[0], h('i', {style: 'background:' + lerpColor(cfg.scale === 'div' ? DIV : SEQ, 0)}), h('i', {style: 'background:' + lerpColor(cfg.scale === 'div' ? DIV : SEQ, 0.5)}), h('i', {style: 'background:' + lerpColor(cfg.scale === 'div' ? DIV : SEQ, 1)}), cfg.legendLabels[1]));
  return svg;
}
