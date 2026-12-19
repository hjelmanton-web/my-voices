// Vinnarchans — UI. Odds come from odds.js, dice reading from dice.js.
{
const $ = id => document.getElementById(id);
const store = {
  get: (k, d) => { try { const v = localStorage.getItem('chans:' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set: (k, v) => { try { localStorage.setItem('chans:' + k, JSON.stringify(v)); } catch {} },
};
const pct = (p, dec = 0) => (p * 100).toFixed(p > 0 && p < 0.01 ? 1 : dec).replace('.', ',') + ' %';

// ---------- Tabs ----------
function showTab(t) {
  document.querySelectorAll('[role=tab]').forEach(b => b.setAttribute('aria-selected', b.dataset.tab === t));
  document.querySelectorAll('.panel').forEach(p => p.hidden = p.id !== t);
  store.set('tab', t);
}
document.querySelectorAll('[role=tab]').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));
showTab(store.get('tab', 'yatzy'));

// ---------- Cards ----------
const RANKS = ['2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K', 'A'];
const SUITS = ['♠', '♥', '♦', '♣'];
const isRed = c => (c & 3) === 1 || (c & 3) === 2;
const cardHtml = c => c == null
  ? '<button class="pc empty" aria-label="Välj kort">+</button>'
  : `<button class="pc ${isRed(c) ? 'red' : ''}" aria-label="${RANKS[c >> 2]} ${SUITS[c & 3]}">${RANKS[c >> 2]}<span class="s">${SUITS[c & 3]}</span></button>`;

const st = store.get('state', null) || { pHand: [null, null], pBoard: [null, null, null, null, null], opp: 2, bHand: [null, null], bDealer: [null], dice: [1, 2, 3, 4, 6], rolls: 2 };
const save = () => store.set('state', st);

// Picker
let pick = null, pickRank = null;
const usedCards = () => new Set([...st.pHand, ...st.pBoard].filter(c => c != null));
$('ranks').innerHTML = RANKS.map((r, i) => `<button data-r="${i}">${r}</button>`).join('');
$('suits').innerHTML = SUITS.map((s, i) => `<button data-s="${i}" class="${i === 1 || i === 2 ? 'red' : ''}" aria-label="${['Spader','Hjärter','Ruter','Klöver'][i]}">${s}</button>`).join('');
function openPicker(list, idx, title) {
  pick = { list, idx }; pickRank = null;
  $('pickTitle').textContent = title;
  updPicker(); $('picker').showModal();
}
function updPicker() {
  const used = pick && (pick.list === 'pHand' || pick.list === 'pBoard') ? usedCards() : new Set();
  document.querySelectorAll('#ranks button').forEach(b => b.setAttribute('aria-pressed', +b.dataset.r === pickRank));
  document.querySelectorAll('#suits button').forEach(b => {
    b.disabled = pickRank == null || used.has(pickRank * 4 + +b.dataset.s);
  });
}
$('ranks').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; pickRank = +b.dataset.r; updPicker(); });
$('suits').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  st[pick.list][pick.idx] = pickRank * 4 + +b.dataset.s;
  // jump to the next empty slot in the same row
  const next = st[pick.list].indexOf(null);
  $('picker').close();
  renderAll();
  if (next >= 0 && (pick.list !== 'bDealer')) openPicker(pick.list, next, $('pickTitle').textContent);
});
$('pickRemove').addEventListener('click', () => { st[pick.list][pick.idx] = null; if (pick.list === 'bHand') compactBj(); $('picker').close(); renderAll(); });
$('pickClose').addEventListener('click', () => $('picker').close());

function slots(id, list, title) {
  $(id).innerHTML = st[list].map(cardHtml).join('');
  [...$(id).children].forEach((b, i) => b.addEventListener('click', () => openPicker(list, i, title)));
}

// ---------- Poker ----------
let pokerTimer;
function renderPoker() {
  slots('pHand', 'pHand', 'Ditt kort');
  slots('pBoard', 'pBoard', 'Kort på bordet');
  $('opp').value = st.opp; $('oppN').textContent = st.opp;
  clearTimeout(pokerTimer);
  const hand = st.pHand.filter(c => c != null), board = st.pBoard.filter(c => c != null);
  if (hand.length < 2) { $('pWin').textContent = '–'; $('pSub').textContent = 'Välj dina två kort.'; $('pHands').innerHTML = ''; return; }
  if ([3, 4, 5, 0].indexOf(board.length) < 0) { $('pWin').textContent = '–'; $('pHands').innerHTML = ''; $('pSub').textContent = 'Bordet har 0, 3, 4 eller 5 kort. Lägg till fler.'; return; }
  $('pSub').textContent = 'Räknar…';
  pokerTimer = setTimeout(() => {
    const r = Odds.poker(hand, board, st.opp, 20000);
    $('pWin').textContent = pct(r.win + r.tie);
    $('pSub').textContent = `chans att vinna mot ${st.opp} ${st.opp === 1 ? 'motståndare' : 'motståndare'}` + (r.tie > 0.005 ? ` (varav delad pott ${pct(r.tie)})` : '');
    const rows = r.cats.map((p, i) => [Odds.HAND_NAMES[i], p]).filter(([, p]) => p > 0.0005).reverse();
    const top = Math.max(...rows.map(r => r[1]));
    $('pHands').innerHTML = '<li class="small" style="grid-template-columns:1fr">Din slutliga hand blir:</li>' +
      rows.map(([n, p]) => `<li><span>${n}</span><span>${pct(p)}</span><div class="bar"><div style="width:${p / top * 100}%"></div></div></li>`).join('');
  }, 30);
}
$('opp').addEventListener('input', e => { st.opp = +e.target.value; save(); renderPoker(); });
$('pClear').addEventListener('click', () => { st.pHand = [null, null]; st.pBoard = [null, null, null, null, null]; renderAll(); });

// ---------- Blackjack ----------
const bjVal = c => Math.min(10, (c >> 2) + 2 === 14 ? 1 : (c >> 2) + 2 > 10 ? 10 : (c >> 2) + 2);
function compactBj() { st.bHand = st.bHand.filter(c => c != null); while (st.bHand.length < 2) st.bHand.push(null); }
function renderBj() {
  if (st.bHand.every(c => c != null) && Odds.handTotal(st.bHand.map(bjVal))[0] < 21) st.bHand.push(null); // room for one more card
  slots('bHand', 'bHand', 'Ditt kort');
  slots('bDealer', 'bDealer', 'Dealerns kort');
  const hand = st.bHand.filter(c => c != null).map(bjVal), up = st.bDealer[0];
  if (hand.length < 2 || up == null) { $('bAdvice').textContent = '–'; $('bSub').textContent = 'Välj minst två egna kort och dealerns kort.'; $('bOut').innerHTML = ''; return; }
  const r = Odds.blackjack(hand, bjVal(up));
  const name = { stand: 'Stanna', hit: 'Ta kort', double: 'Dubbla' };
  if (r.total > 21) { $('bAdvice').textContent = 'Tjock'; $('bSub').textContent = `Du har ${r.total}. Handen är förlorad.`; $('bOut').innerHTML = ''; return; }
  $('bAdvice').textContent = r.blackjack ? 'Blackjack!' : name[r.best];
  const pair = hand.length === 2 && hand[0] === hand[1];
  $('bSub').textContent = `Du har ${r.soft ? 'mjuk ' : ''}${r.total}.` + (r.total < 21 ? ` Risk att bli tjock på nästa kort: ${pct(r.bustNext)}.` : '') + (pair ? ' (Delning räknas inte.)' : '');
  $('bOut').innerHTML = r.options.map(o => `<li class="${o.id === r.best ? 'best' : ''}"><span>${o.label}</span><span>vinst ${pct(o.r.w)} · lika ${pct(o.r.p)}</span><div class="bar"><div style="width:${o.r.w * 100}%"></div></div></li>`).join('');
}
$('bClear').addEventListener('click', () => { st.bHand = [null, null]; st.bDealer = [null]; renderAll(); });

// ---------- Dice ----------
const PIPS = { 1: [5], 2: [3, 7], 3: [3, 5, 7], 4: [1, 3, 7, 9], 5: [1, 3, 5, 7, 9], 6: [1, 3, 4, 6, 7, 9] };
const dieHtml = (v, keep) => `<button class="die${keep ? ' keep' : ''}" aria-label="Tärning ${v}, tryck för att ändra">${
  Array.from({ length: 9 }, (_, i) => PIPS[v].includes(i + 1) ? '<i></i>' : '<b></b>').join('')}</button>`;
function renderDice() {
  $('dice').innerHTML = st.dice.map(v => dieHtml(v)).join('');
  [...$('dice').children].forEach((b, i) => b.addEventListener('click', () => { st.dice[i] = st.dice[i] % 6 + 1; renderAll(); }));
  document.querySelectorAll('#rollsLeft button').forEach(b => b.setAttribute('aria-pressed', +b.dataset.v === st.rolls));
  $('addDie').disabled = st.dice.length >= 5; $('rmDie').disabled = st.dice.length === 0;
  const res = Odds.yatzy(st.dice.slice(), st.rolls);
  const full = st.dice.length === 5;
  $('yatzyOut').innerHTML = res.map(r => `<li><span>${r.name}</span><b>${pct(r.p)}</b>
    <div class="bar"><div style="width:${r.p * 100}%"></div></div>
    ${full && st.rolls > 0 && r.p < 1 && r.p > 0 ? `<div class="keepdice">Spara: ${r.keep.length ? r.keep.map(v => `<span class="mini">${v}</span>`).join('') : 'inga – slå om alla'}</div>` : ''}</li>`).join('');
}
document.querySelectorAll('#rollsLeft button').forEach(b => b.addEventListener('click', () => { st.rolls = +b.dataset.v; renderAll(); }));
$('addDie').addEventListener('click', () => { st.dice.push(1); renderAll(); });
$('rmDie').addEventListener('click', () => { st.dice.pop(); renderAll(); });
$('randDice').addEventListener('click', () => { st.dice = st.dice.map(() => 1 + Math.floor(Math.random() * 6)); renderAll(); });

$('diceCam').addEventListener('change', async e => {
  const f = e.target.files[0]; if (!f) return;
  const msg = $('diceMsg'); msg.className = 'msg'; msg.textContent = 'Läser bilden…';
  try {
    const bmp = await createImageBitmap(f, { imageOrientation: 'from-image' });
    const sc = Math.min(1, 900 / Math.max(bmp.width, bmp.height));
    const cv = $('diceCanvas'); cv.width = Math.round(bmp.width * sc); cv.height = Math.round(bmp.height * sc);
    const ctx = cv.getContext('2d'); ctx.drawImage(bmp, 0, 0, cv.width, cv.height);
    await new Promise(r => setTimeout(r, 20));
    const dice = DiceReader.read(cv);
    cv.hidden = false;
    ctx.lineWidth = Math.max(3, cv.width / 200); ctx.font = `800 ${Math.round(cv.width / 16)}px Rubik, sans-serif`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    for (const d of dice) {
      ctx.strokeStyle = '#f2c14e';
      for (const p of d.pips) { ctx.beginPath(); ctx.arc(p.cx, p.cy, Math.max(p.bw, p.bh) / 2 + 3, 0, 7); ctx.stroke(); }
      const r = d.diam * 2.4;
      ctx.fillStyle = 'rgba(15,61,46,.85)'; ctx.beginPath(); ctx.arc(d.cx, d.cy - r, cv.width / 22, 0, 7); ctx.fill();
      ctx.fillStyle = '#f2c14e'; ctx.fillText(d.value, d.cx, d.cy - r);
    }
    if (!dice.length) { msg.className = 'msg err'; msg.textContent = 'Hittade inga tärningar. Prova närmare, ovanifrån och med bra ljus.'; return; }
    st.dice = dice.slice(0, 5).map(d => d.value);
    msg.className = 'msg ok';
    msg.textContent = `Hittade ${dice.length} tärning${dice.length === 1 ? '' : 'ar'}: ${dice.map(d => d.value).join(', ')}.` + (dice.length > 5 ? ' Använder de 5 första.' : '') + ' Stämmer det inte? Tryck på en tärning för att ändra.';
    renderAll();
  } catch {
    msg.className = 'msg err'; msg.textContent = 'Kunde inte läsa bilden. Försök igen.';
  } finally { e.target.value = ''; }
});


// ---------- Card photos (beta) ----------
const LIMIT = { pHand: 2, pBoard: 5, bHand: 8, bDealer: 1 };
const cardName = c => RANKS[c >> 2] + SUITS[c & 3];
document.querySelectorAll('input[data-list]').forEach(inp => inp.addEventListener('change', async e => {
  const f = e.target.files[0], list = e.target.dataset.list; if (!f) return;
  const msg = e.target.closest('.card').querySelector('.camMsg');
  const say = (t, k = '') => { msg.textContent = t; msg.className = 'msg camMsg ' + k; };
  try {
    const bmp = await createImageBitmap(f, { imageOrientation: 'from-image' });
    const found = await CardReader.read(bmp, t => say(t));
    const taken = new Set(list.startsWith('p') ? [...st.pHand, ...st.pBoard].filter((c, i) => c != null) : []);
    // in poker the same card cannot be in two places: ignore cards already used in the other row
    const other = list === 'pHand' ? st.pBoard : list === 'pBoard' ? st.pHand : [];
    const cards = found.map(x => x.card).filter(c => !other.includes(c)).slice(0, LIMIT[list]);
    if (!cards.length) return say('Hittade inga kort. Fota närmare så att hörnen med siffra och symbol syns tydligt, eller tryck in korten.', 'err');
    if (list === 'bHand') { st.bHand = cards.slice(); if (cards.length < 2) st.bHand.push(null); }
    else { st[list] = st[list].map((_, i) => cards[i] ?? null); }
    renderAll();
    say(`Hittade: ${cards.map(cardName).join(', ')}. Kolla att det stämmer – tryck på ett kort för att rätta.`, 'ok');
  } catch {
    say('Kortigenkänningen kunde inte starta. Kolla internet och försök igen, eller tryck in korten.', 'err');
  } finally { e.target.value = ''; }
}));

function renderAll() { save(); renderDice(); renderPoker(); renderBj(); }
renderAll();
}
