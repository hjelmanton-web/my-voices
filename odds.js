// Odds engine: poker (Texas Hold'em, Monte Carlo), blackjack (exact, infinite deck), Yatzy (exact, optimal keeps).
// Cards are ints 0..51: rank = c >> 2 (0 = two … 12 = ace), suit = c & 3 (0 ♠, 1 ♥, 2 ♦, 3 ♣).
const Odds = (() => {

// ---------------- Poker ----------------
const HAND_NAMES = ['Högt kort', 'Par', 'Två par', 'Triss', 'Stege', 'Färg', 'Kåk', 'Fyrtal', 'Färgstege'];

function straightTop(mask) {           // highest rank of a straight in a 13-bit rank mask, or -1
  for (let top = 12; top >= 4; top--) {
    const m = 0x1f << (top - 4);
    if ((mask & m) === m) return top;
  }
  return (mask & 0x100f) === 0x100f ? 3 : -1;   // wheel A-2-3-4-5
}
const score = (cat, ks) => { let s = cat; for (let i = 0; i < 5; i++) s = s * 13 + (ks[i] ?? 0); return s; };

function eval7(cards) {
  const cnt = new Array(13).fill(0), suitMask = [0, 0, 0, 0], suitCnt = [0, 0, 0, 0];
  let mask = 0;
  for (const c of cards) { const r = c >> 2, s = c & 3; cnt[r]++; suitMask[s] |= 1 << r; suitCnt[s]++; mask |= 1 << r; }
  for (let s = 0; s < 4; s++) if (suitCnt[s] >= 5) {
    const sf = straightTop(suitMask[s]);
    if (sf >= 0) return score(8, [sf]);
    const ks = []; for (let r = 12; r >= 0 && ks.length < 5; r--) if (suitMask[s] >> r & 1) ks.push(r);
    var flush = score(5, ks);
  }
  const quads = [], trips = [], pairs = [], singles = [];
  for (let r = 12; r >= 0; r--) { const n = cnt[r]; if (n === 4) quads.push(r); else if (n === 3) trips.push(r); else if (n === 2) pairs.push(r); else if (n === 1) singles.push(r); }
  const kick = (excl, n) => { const k = []; for (let r = 12; r >= 0 && k.length < n; r--) if (cnt[r] && !excl.includes(r)) k.push(r); return k; };
  if (quads.length) return score(7, [quads[0], ...kick([quads[0]], 1)]);
  if (trips.length && (trips.length > 1 || pairs.length)) return score(6, [trips[0], trips.length > 1 ? Math.max(trips[1], pairs[0] ?? -1) : pairs[0]]);
  if (flush) return flush;
  const st = straightTop(mask);
  if (st >= 0) return score(4, [st]);
  if (trips.length) return score(3, [trips[0], ...kick([trips[0]], 2)]);
  if (pairs.length >= 2) return score(2, [pairs[0], pairs[1], ...kick([pairs[0], pairs[1]], 1)]);
  if (pairs.length) return score(1, [pairs[0], ...kick([pairs[0]], 3)]);
  return score(0, kick([], 5));
}
const category = s => Math.floor(s / 13 ** 5);

// Monte Carlo: chance that hero wins / ties against `opp` random hands, given known board.
function poker(hand, board, opp, iters = 20000) {
  const used = new Set([...hand, ...board]);
  const deck = []; for (let c = 0; c < 52; c++) if (!used.has(c)) deck.push(c);
  const need = 5 - board.length, cats = new Array(9).fill(0);
  let win = 0, tie = 0;
  const d = deck.slice(), all = new Array(7), o = new Array(7);
  for (let it = 0; it < iters; it++) {
    const draw = need + opp * 2;
    for (let i = 0; i < draw; i++) { const j = i + Math.floor(Math.random() * (d.length - i)); const t = d[i]; d[i] = d[j]; d[j] = t; }
    const full = board.concat(d.slice(0, need));
    all[0] = hand[0]; all[1] = hand[1]; for (let i = 0; i < 5; i++) all[i + 2] = full[i];
    const me = eval7(all); cats[category(me)]++;
    let best = 0, ties = 0;
    for (let p = 0; p < opp; p++) {
      o[0] = d[need + p * 2]; o[1] = d[need + p * 2 + 1]; for (let i = 0; i < 5; i++) o[i + 2] = full[i];
      const v = eval7(o);
      if (v > best) { best = v; ties = 0; } if (v === best) ties++;
    }
    if (me > best) win++; else if (me === best) tie += 1 / (ties + 1);
  }
  return { win: win / iters, tie: tie / iters, cats: cats.map(n => n / iters) };
}

// ---------------- Blackjack ----------------
// Card values: 1 (ace) … 10. Infinite deck: tens are 4/13.
const P = v => v === 10 ? 4 / 13 : 1 / 13;
const VALS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
const add = (t, soft, v) => { // returns [total, soft]
  if (v === 1) { if (t + 11 <= 21) return [t + 11, true]; return [t + 1, soft]; }
  t += v; if (t > 21 && soft) return [t - 10, false]; return [t, soft];
};
const handTotal = vals => vals.reduce(([t, s], v) => add(t, s, v), [0, false]);

// Dealer final distribution (S17) from dealer up card, conditioned on no dealer blackjack.
function dealerDist(up) {
  const memo = new Map();
  const rec = (t, soft) => {
    const k = t * 2 + soft; if (memo.has(k)) return memo.get(k);
    let res;
    if (t > 21) res = { bust: 1 };
    else if (t >= 17) res = { [t]: 1 };
    else { res = {}; for (const v of VALS) { const [nt, ns] = add(t, soft, v); for (const [o, p] of Object.entries(rec(nt, ns))) res[o] = (res[o] || 0) + p * P(v); } }
    memo.set(k, res); return res;
  };
  const [t0, s0] = add(0, false, up);
  const out = {}; let norm = 0;
  for (const v of VALS) {
    if ((up === 1 && v === 10) || (up === 10 && v === 1)) continue;   // dealer checked: no blackjack
    norm += P(v);
    const [t, s] = add(t0, s0, v);
    for (const [o, p] of Object.entries(rec(t, s))) out[o] = (out[o] || 0) + p * P(v);
  }
  for (const k in out) out[k] /= norm;
  return out;
}

function blackjack(player, up) {
  const dd = dealerDist(up);
  const standRes = t => {
    if (t > 21) return { w: 0, p: 0, l: 1 };
    let w = 0, p = 0, l = 0;
    for (const [o, pr] of Object.entries(dd)) {
      if (o === 'bust' || t > +o) w += pr; else if (t === +o) p += pr; else l += pr;
    }
    return { w, p, l };
  };
  const ev = r => r.w - r.l;
  const memo = new Map();
  const best = (t, soft) => {           // optimal play (hit/stand) from here
    if (t > 21) return { w: 0, p: 0, l: 1, act: 'bust' };
    const k = t * 2 + soft; if (memo.has(k)) return memo.get(k);
    const s = standRes(t);
    let res = { ...s, act: 'stand' };
    if (t < 21) {
      const h = { w: 0, p: 0, l: 0 };
      for (const v of VALS) { const [nt, ns] = add(t, soft, v); const r = best(nt, ns); h.w += r.w * P(v); h.p += r.p * P(v); h.l += r.l * P(v); }
      if (ev(h) > ev(s)) res = { ...h, act: 'hit' };
    }
    memo.set(k, res); return res;
  };
  const [t, soft] = handTotal(player);
  const stand = standRes(t);
  let hit = null, dbl = null, bustNext = 0;
  if (t < 21) {
    hit = { w: 0, p: 0, l: 0 }; dbl = { w: 0, p: 0, l: 0 };
    for (const v of VALS) {
      const [nt, ns] = add(t, soft, v);
      const r = best(nt, ns), d = standRes(nt);
      for (const k of ['w', 'p', 'l']) { hit[k] += r[k] * P(v); dbl[k] += d[k] * P(v); }
      if (nt > 21) bustNext += P(v);
    }
  }
  const options = [{ id: 'stand', label: 'Stanna', r: stand, ev: ev(stand) }];
  if (hit) options.push({ id: 'hit', label: 'Ta kort', r: hit, ev: ev(hit) });
  if (dbl && player.length === 2) options.push({ id: 'double', label: 'Dubbla', r: dbl, ev: 2 * ev(dbl) });
  const top = options.reduce((a, b) => b.ev > a.ev ? b : a);
  return { total: t, soft, blackjack: player.length === 2 && t === 21, bustNext, options, best: top.id, dealer: dd };
}

// ---------------- Yatzy ----------------
// Dice states are sorted arrays of 1..6, keyed by string.
const key = a => a.slice().sort().join('');
const rollDist = [];                    // rollDist[n] = [[dice[], prob], ...] for rolling n dice
(function build() {
  const fact = n => n < 2 ? 1 : n * fact(n - 1);
  for (let n = 0; n <= 5; n++) {
    const out = [];
    const rec = (start, cur) => {
      if (cur.length === n) {
        const cnt = {}; cur.forEach(v => cnt[v] = (cnt[v] || 0) + 1);
        let ways = fact(n); for (const c of Object.values(cnt)) ways /= fact(c);
        out.push([cur.slice(), ways / 6 ** n]); return;
      }
      for (let v = start; v <= 6; v++) { cur.push(v); rec(v, cur); cur.pop(); }
    };
    rec(1, []); rollDist.push(out);
  }
})();
const counts = d => { const c = [0, 0, 0, 0, 0, 0, 0]; d.forEach(v => c[v]++); return c; };
const TARGETS = [
  { id: 'yatzy', name: 'Yatzy', ok: d => Math.max(...counts(d)) >= 5 },
  { id: 'four', name: 'Fyrtal', ok: d => Math.max(...counts(d)) >= 4 },
  { id: 'house', name: 'Kåk', ok: d => { const c = counts(d).filter(Boolean).sort(); return c.length === 2 && c[0] === 2 && c[1] === 3; } },
  { id: 'three', name: 'Triss', ok: d => Math.max(...counts(d)) >= 3 },
  { id: 'small', name: 'Liten stege (1–5)', ok: d => key(d) === '12345' },
  { id: 'large', name: 'Stor stege (2–6)', ok: d => key(d) === '23456' },
  { id: 'twopair', name: 'Två par', ok: d => counts(d).filter(c => c >= 2).length >= 2 || Math.max(...counts(d)) >= 4 },
];
function keepsOf(d) {                   // unique sub-multisets of d
  const seen = new Map();
  for (let m = 0; m < 1 << d.length; m++) { const k = d.filter((_, i) => m >> i & 1); seen.set(key(k), k.sort()); }
  return [...seen.values()];
}
const yMemo = new Map();
function yProb(t, d, r) {               // best probability to reach target t from dice d with r rolls left
  if (t.ok(d)) return { p: 1, keep: d.slice() };
  if (r === 0) return { p: 0, keep: d.slice() };
  const k = t.id + key(d) + r; if (yMemo.has(k)) return yMemo.get(k);
  let best = { p: -1, keep: [] };
  for (const keep of keepsOf(d)) {
    let p = 0;
    for (const [roll, pr] of rollDist[d.length - keep.length]) p += pr * yProb(t, keep.concat(roll), r - 1).p;
    const sum = a => a.reduce((n, v) => n + v, 0);
    if (p > best.p + 1e-12 || (Math.abs(p - best.p) < 1e-12 && (keep.length > best.keep.length || (keep.length === best.keep.length && sum(keep) > sum(best.keep))))) best = { p, keep };
  }
  yMemo.set(k, best); return best;
}
function yatzy(dice, rolls) {
  return TARGETS.map(t => {
    if (dice.length !== 5) {             // fewer dice shown: treat missing dice as still to be rolled
      let p = 0; const n = 5 - dice.length;
      if (rolls === 0) return { name: t.name, p: 0, keep: dice };
      for (const [roll, pr] of rollDist[n]) p += pr * yProb(t, dice.concat(roll), rolls - 1).p;
      return { name: t.name, p, keep: dice };
    }
    const r = yProb(t, dice, rolls);
    return { name: t.name, p: r.p, keep: r.keep };
  });
}

return { poker, eval7, HAND_NAMES, blackjack, handTotal, yatzy };
})();
