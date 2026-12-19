// Dice reader: finds pips (dots) in a photo with plain image processing, then groups nearby pips into dice.
// Works best with light dice and dark pips (or the reverse) on a plain surface, photographed from above.
const DiceReader = (() => {

function gray(img) {
  const { data, width: w, height: h } = img, g = new Float32Array(w * h);
  for (let i = 0; i < w * h; i++) g[i] = data[i * 4] * 0.299 + data[i * 4 + 1] * 0.587 + data[i * 4 + 2] * 0.114;
  return g;
}

function localMean(g, w, h, rad) {
  const I = new Float64Array((w + 1) * (h + 1));
  for (let y = 0; y < h; y++) { let row = 0; for (let x = 0; x < w; x++) { row += g[y * w + x]; I[(y + 1) * (w + 1) + x + 1] = I[y * (w + 1) + x + 1] + row; } }
  const m = new Float32Array(w * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const x0 = Math.max(0, x - rad), x1 = Math.min(w, x + rad + 1), y0 = Math.max(0, y - rad), y1 = Math.min(h, y + rad + 1);
    m[y * w + x] = (I[y1 * (w + 1) + x1] - I[y0 * (w + 1) + x1] - I[y1 * (w + 1) + x0] + I[y0 * (w + 1) + x0]) / ((x1 - x0) * (y1 - y0));
  }
  return m;
}

function blobs(mask, w, h) {
  const lab = new Int32Array(w * h), out = [], stack = [];
  let id = 0;
  for (let i = 0; i < w * h; i++) {
    if (!mask[i] || lab[i]) continue;
    id++; let area = 0, sx = 0, sy = 0, x0 = 1e9, x1 = -1, y0 = 1e9, y1 = -1;
    stack.push(i); lab[i] = id;
    while (stack.length) {
      const p = stack.pop(), x = p % w, y = (p - x) / w;
      area++; sx += x; sy += y; if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
      for (const q of [p - 1, p + 1, p - w, p + w]) {
        if (q < 0 || q >= w * h || lab[q] || !mask[q]) continue;
        if ((q === p - 1 && x === 0) || (q === p + 1 && x === w - 1)) continue;
        lab[q] = id; stack.push(q);
      }
    }
    out.push({ area, cx: sx / area, cy: sy / area, bw: x1 - x0 + 1, bh: y1 - y0 + 1, edge: x0 === 0 || y0 === 0 || x1 === w - 1 || y1 === h - 1 });
  }
  return out;
}

function pipsFor(g, mean, w, h, dark) {
  const C = 22, mask = new Uint8Array(w * h);
  for (let i = 0; i < w * h; i++) mask[i] = dark ? g[i] < mean[i] - C : g[i] > mean[i] + C;
  const total = w * h;
  let cand = blobs(mask, w, h).filter(b => {
    const asp = b.bw / b.bh, fill = b.area / (b.bw * b.bh);
    return !b.edge && asp > 0.6 && asp < 1.65 && fill > 0.5 && fill < 0.95 && b.area > total * 0.00004 && b.area < total * 0.006;
  });
  if (!cand.length) return [];
  const med = cand.map(b => b.area).sort((a, b) => a - b)[cand.length >> 1];
  return cand.filter(b => b.area > med * 0.4 && b.area < med * 2.5);
}

function group(pips, g, w, h, dark) {
  if (!pips.length) return [];
  const diam = Math.sqrt(pips.map(p => p.area).sort((a, b) => a - b)[pips.length >> 1] * 4 / Math.PI);
  const at = (x, y) => g[Math.min(h - 1, Math.max(0, Math.round(y))) * w + Math.min(w - 1, Math.max(0, Math.round(x)))];
  // brightness of the die face around each pip
  for (const p of pips) {
    let s = 0; for (let k = 0; k < 8; k++) s += at(p.cx + Math.cos(k * Math.PI / 4) * diam * 1.05, p.cy + Math.sin(k * Math.PI / 4) * diam * 1.05);
    p.face = s / 8;
  }
  const inPip = (x, y) => pips.some(q => Math.hypot(q.cx - x, q.cy - y) < diam * 0.7);
  // two pips are on the same die if they are close and the surface between them looks like die face
  const sameDie = (a, b) => {
    const d = Math.hypot(a.cx - b.cx, a.cy - b.cy);
    if (d > diam * 4.6) return false;
    const face = (a.face + b.face) / 2;
    for (let t = 0.15; t <= 0.851; t += 0.05) {
      const x = a.cx + (b.cx - a.cx) * t, y = a.cy + (b.cy - a.cy) * t;
      if (inPip(x, y)) continue;
      const v = at(x, y);
      if (dark ? v < face - 45 : v > face + 45) return false;
    }
    return true;
  };
  const par = pips.map((_, i) => i);
  const find = i => par[i] === i ? i : (par[i] = find(par[i]));
  for (let i = 0; i < pips.length; i++) for (let j = i + 1; j < pips.length; j++)
    if (find(i) !== find(j) && sameDie(pips[i], pips[j])) par[find(i)] = find(j);
  const groups = new Map();
  pips.forEach((p, i) => { const r = find(i); if (!groups.has(r)) groups.set(r, []); groups.get(r).push(p); });
  // a group with more than 6 pips is several touching dice: split it with k-means
  const parts = [];
  for (const ps of groups.values()) {
    if (ps.length <= 6) { parts.push(ps); continue; }
    const k = Math.ceil(ps.length / 6);
    let cs = [ps[0]];
    while (cs.length < k) cs.push(ps.reduce((far, p) => Math.min(...cs.map(c => Math.hypot(c.cx - p.cx, c.cy - p.cy))) > Math.min(...cs.map(c => Math.hypot(c.cx - far.cx, c.cy - far.cy))) ? p : far));
    cs = cs.map(c => ({ cx: c.cx, cy: c.cy }));
    let asg = [];
    for (let it = 0; it < 10; it++) {
      asg = ps.map(p => cs.reduce((bi, c, i) => Math.hypot(c.cx - p.cx, c.cy - p.cy) < Math.hypot(cs[bi].cx - p.cx, cs[bi].cy - p.cy) ? i : bi, 0));
      cs = cs.map((c, i) => { const m = ps.filter((_, j) => asg[j] === i); return m.length ? { cx: m.reduce((s, p) => s + p.cx, 0) / m.length, cy: m.reduce((s, p) => s + p.cy, 0) / m.length } : c; });
    }
    cs.forEach((_, i) => { const m = ps.filter((_, j) => asg[j] === i); if (m.length) parts.push(m); });
  }
  return parts.map(ps => ({
    value: ps.length, pips: ps, diam,
    cx: ps.reduce((s, p) => s + p.cx, 0) / ps.length, cy: ps.reduce((s, p) => s + p.cy, 0) / ps.length,
  }));
}

// Returns { dice: [{value, cx, cy, pips}], scale } in the coordinates of the analysed (downscaled) image.
function read(canvas) {
  const w = canvas.width, h = canvas.height;
  const img = canvas.getContext('2d').getImageData(0, 0, w, h);
  const g = gray(img), mean = localMean(g, w, h, Math.round(Math.max(w, h) / 40));
  let best = null;
  for (const dark of [true, false]) {
    const dice = group(pipsFor(g, mean, w, h, dark), g, w, h, dark);
    const good = dice.filter(d => d.value <= 6), bad = dice.length - good.length;
    const sc = good.length * 10 + good.reduce((n, d) => n + d.value, 0) - bad * 20;
    if (!best || sc > best.sc) best = { sc, dice: dice.filter(d => d.value <= 6) };
  }
  best.dice.sort((a, b) => a.cx - b.cx);
  return best.dice;
}

return { read };
})();
