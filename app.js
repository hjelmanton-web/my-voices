// My Voices — record a voice, clone it with ElevenLabs, make it say anything.
// The API key is kept in this browser's localStorage and sent only to api.elevenlabs.io.
{
const API = 'https://api.elevenlabs.io/v1';
const $ = id => document.getElementById(id);
const store = {
  get: k => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
  del: k => { try { localStorage.removeItem(k); } catch {} },
};
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const say = (el, text, kind = '') => { el.textContent = text; el.className = 'msg ' + kind; };

// Languages supported by ElevenLabs' Turbo v2.5 model (ISO 639-1 codes).
const LANGS = [
  ['', 'Auto-detect from text'], ['en','English'], ['es','Spanish'], ['fr','French'], ['de','German'],
  ['it','Italian'], ['pt','Portuguese'], ['sv','Swedish'], ['no','Norwegian'], ['da','Danish'],
  ['fi','Finnish'], ['nl','Dutch'], ['pl','Polish'], ['cs','Czech'], ['sk','Slovak'], ['hu','Hungarian'],
  ['ro','Romanian'], ['bg','Bulgarian'], ['hr','Croatian'], ['el','Greek'], ['tr','Turkish'],
  ['ru','Russian'], ['uk','Ukrainian'], ['ar','Arabic'], ['hi','Hindi'], ['ta','Tamil'],
  ['id','Indonesian'], ['ms','Malay'], ['fil','Filipino'], ['vi','Vietnamese'], ['zh','Chinese'],
  ['ja','Japanese'], ['ko','Korean'],
];
$('langSel').innerHTML = LANGS.map(([c, n]) => `<option value="${c}">${n}</option>`).join('');
$('langSel').value = store.get('lang') ?? '';
$('showPremade').checked = store.get('premade') === '1';

let key = store.get('xiKey');
let voices = [];

// ---------- API ----------
async function api(path, opts = {}) {
  const res = await fetch(API + path, { ...opts, headers: { 'xi-api-key': key, ...(opts.headers || {}) } });
  if (!res.ok) {
    let detail = '';
    try { const j = await res.json(); detail = j.detail?.message || j.detail?.status || (typeof j.detail === 'string' ? j.detail : ''); } catch {}
    if (res.status === 401) detail ||= 'The API key was not accepted.';
    if (/instant_voice_cloning|subscription|plan/i.test(detail)) detail += ' (Voice cloning needs a paid ElevenLabs plan.)';
    throw new Error(detail || `ElevenLabs error ${res.status}`);
  }
  return res;
}

// ---------- Views ----------
function show() {
  $('setup').hidden = !!key;
  $('app').hidden = !key;
  if (key) loadVoices();
}

$('keyForm').addEventListener('submit', async e => {
  e.preventDefault();
  const k = $('apiKey').value.trim();
  if (!k) return;
  say($('keyMsg'), 'Checking…');
  key = k;
  try {
    await api('/voices');
    store.set('xiKey', k);
    $('apiKey').value = '';
    say($('keyMsg'), '');
    show();
  } catch (err) {
    key = null;
    say($('keyMsg'), err.message, 'err');
  }
});

$('openSettings').addEventListener('click', () => $('settings').showModal());
$('changeKey').addEventListener('click', () => { $('settings').close(); key = null; show(); });
$('forget').addEventListener('click', () => { store.del('xiKey'); key = null; $('settings').close(); show(); });
$('showPremade').addEventListener('change', e => { store.set('premade', e.target.checked ? '1' : '0'); renderVoices(); });

// ---------- Voices ----------
async function loadVoices() {
  try {
    const j = await (await api('/voices')).json();
    voices = j.voices || [];
    renderVoices();
  } catch (err) {
    $('voiceList').innerHTML = `<li class="empty">${esc(err.message)}</li>`;
  }
}

function renderVoices() {
  const mine = voices.filter(v => v.category === 'cloned' || v.category === 'generated' || v.category === 'professional');
  const list = $('showPremade').checked ? voices : mine;
  const last = store.get('voice');
  $('voiceSel').innerHTML = list.length
    ? list.map(v => `<option value="${esc(v.voice_id)}">${esc(v.name)}${mine.includes(v) ? '' : ' (ready-made)'}</option>`).join('')
    : '<option value="">No voices yet — add one below</option>';
  if (list.some(v => v.voice_id === last)) $('voiceSel').value = last;
  $('voiceList').innerHTML = mine.length
    ? mine.map(v => `<li><div class="grow"><div class="t">${esc(v.name)}</div></div>
        <button data-use="${esc(v.voice_id)}">Use</button>
        <button data-del="${esc(v.voice_id)}" aria-label="Delete ${esc(v.name)}">Delete</button></li>`).join('')
    : '<li class="empty">No saved voices yet.</li>';
}

$('voiceList').addEventListener('click', async e => {
  const use = e.target.dataset.use, del = e.target.dataset.del;
  if (use) { $('voiceSel').value = use; store.set('voice', use); $('text').focus(); scrollTo({ top: 0, behavior: 'smooth' }); }
  if (del) {
    const b = e.target;
    if (b.dataset.sure !== '1') { b.dataset.sure = '1'; b.textContent = 'Sure?'; setTimeout(() => { b.dataset.sure = ''; b.textContent = 'Delete'; }, 3000); return; }
    b.disabled = true;
    try { await api('/voices/' + encodeURIComponent(del), { method: 'DELETE' }); await loadVoices(); }
    catch (err) { b.disabled = false; alertMsg(err.message); }
  }
});
const alertMsg = m => say($('cloneMsg'), m, 'err');

$('voiceSel').addEventListener('change', e => store.set('voice', e.target.value));
$('langSel').addEventListener('change', e => store.set('lang', e.target.value));

// ---------- Speak ----------
$('text').value = store.get('draft') || '';
const updCount = () => { $('count').textContent = `${$('text').value.length} / 2500`; store.set('draft', $('text').value); };
$('text').addEventListener('input', updCount); updCount();

$('speakBtn').addEventListener('click', async () => {
  const voiceId = $('voiceSel').value, text = $('text').value.trim(), lang = $('langSel').value;
  if (!voiceId) return say($('speakMsg'), 'Add a voice first.', 'err');
  if (!text) return say($('speakMsg'), 'Type something to say.', 'err');
  $('speakBtn').disabled = true;
  say($('speakMsg'), 'Making audio…');
  try {
    const body = lang
      ? { text, model_id: 'eleven_turbo_v2_5', language_code: lang }
      : { text, model_id: 'eleven_multilingual_v2' };
    const res = await api(`/text-to-speech/${encodeURIComponent(voiceId)}?output_format=mp3_44100_128`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'audio/mpeg' }, body: JSON.stringify(body),
    });
    const blob = await res.blob();
    play(blob);
    say($('speakMsg'), '');
    const vName = $('voiceSel').selectedOptions[0]?.textContent || '';
    await addHistory({ text, voice: vName, lang: LANGS.find(l => l[0] === lang)?.[1] || 'Auto', blob, time: Date.now() });
  } catch (err) {
    say($('speakMsg'), err.message, 'err');
  } finally { $('speakBtn').disabled = false; }
});

let playUrl;
function play(blob) {
  if (playUrl) URL.revokeObjectURL(playUrl);
  playUrl = URL.createObjectURL(blob);
  const p = $('player'); p.src = playUrl; p.hidden = false; p.play().catch(() => {});
}

// ---------- Recording ----------
let rec, chunks = [], stream, sampleBlob = null, timer, t0, ac, raf;
$('recBtn').addEventListener('click', () => rec?.state === 'recording' ? stopRec() : startRec());

async function startRec() {
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch {
    return say($('cloneMsg'), 'Microphone blocked. Allow microphone access for this site in your browser settings.', 'err');
  }
  chunks = [];
  rec = new MediaRecorder(stream);
  rec.ondataavailable = e => e.data.size && chunks.push(e.data);
  rec.onstop = () => setSample(new Blob(chunks, { type: rec.mimeType || 'audio/webm' }));
  rec.start();
  $('recBtn').classList.add('on'); $('recBtn').setAttribute('aria-label', 'Stop recording');
  $('recHint').textContent = 'Recording… tap to stop';
  t0 = Date.now();
  timer = setInterval(() => {
    const s = Math.floor((Date.now() - t0) / 1000);
    $('recTime').textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
    if (s >= 180) stopRec();
  }, 250);
  // level meter
  ac = new (window.AudioContext || window.webkitAudioContext)();
  const an = ac.createAnalyser(); an.fftSize = 512;
  ac.createMediaStreamSource(stream).connect(an);
  const buf = new Uint8Array(an.fftSize);
  const tick = () => {
    an.getByteTimeDomainData(buf);
    let m = 0; for (const v of buf) m = Math.max(m, Math.abs(v - 128));
    $('level').style.width = Math.min(100, m / 1.28 * 1.6) + '%';
    raf = requestAnimationFrame(tick);
  };
  tick();
}

function stopRec() {
  rec.stop();
  stream.getTracks().forEach(t => t.stop());
  clearInterval(timer); cancelAnimationFrame(raf); ac?.close();
  $('level').style.width = '0';
  $('recBtn').classList.remove('on'); $('recBtn').setAttribute('aria-label', 'Start recording');
  $('recHint').textContent = 'Tap to record again';
}

$('fileIn').addEventListener('change', e => { const f = e.target.files[0]; if (f) setSample(f); });

function setSample(blob) {
  sampleBlob = blob;
  const a = $('sample'); a.src = URL.createObjectURL(blob); a.hidden = false;
  updCloneBtn();
}
const updCloneBtn = () => { $('cloneBtn').disabled = !(sampleBlob && $('consent').checked && $('voiceName').value.trim()); };
$('consent').addEventListener('change', updCloneBtn);
$('voiceName').addEventListener('input', updCloneBtn);

// Convert any recording to a mono 22 kHz WAV so ElevenLabs accepts it from every phone.
async function toWav(blob) {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const decoded = await ctx.decodeAudioData(await blob.arrayBuffer());
  ctx.close();
  const rate = 22050, len = Math.ceil(decoded.duration * rate);
  const off = new OfflineAudioContext(1, len, rate);
  const src = off.createBufferSource(); src.buffer = decoded; src.connect(off.destination); src.start();
  const data = (await off.startRendering()).getChannelData(0);
  const out = new DataView(new ArrayBuffer(44 + data.length * 2));
  const w = (o, s) => [...s].forEach((c, i) => out.setUint8(o + i, c.charCodeAt(0)));
  w(0, 'RIFF'); out.setUint32(4, 36 + data.length * 2, true); w(8, 'WAVE'); w(12, 'fmt ');
  out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, 1, true);
  out.setUint32(24, rate, true); out.setUint32(28, rate * 2, true); out.setUint16(32, 2, true); out.setUint16(34, 16, true);
  w(36, 'data'); out.setUint32(40, data.length * 2, true);
  for (let i = 0; i < data.length; i++) out.setInt16(44 + i * 2, Math.max(-1, Math.min(1, data[i])) * 0x7fff, true);
  return { wav: new Blob([out], { type: 'audio/wav' }), seconds: decoded.duration };
}

$('cloneBtn').addEventListener('click', async () => {
  const name = $('voiceName').value.trim();
  $('cloneBtn').disabled = true;
  say($('cloneMsg'), 'Preparing audio…');
  try {
    let file = sampleBlob, fname = sampleBlob.name || 'sample.wav';
    try {
      const { wav, seconds } = await toWav(sampleBlob);
      if (seconds < 10) throw new Error('short');
      file = wav; fname = 'sample.wav';
    } catch (e) {
      if (e.message === 'short') throw new Error('The recording is too short. Record at least 30 seconds for a good result.');
    }
    say($('cloneMsg'), 'Creating voice… this can take a moment.');
    const fd = new FormData();
    fd.append('name', name);
    fd.append('description', 'Created with My Voices');
    fd.append('files', file, fname);
    const j = await (await api('/voices/add', { method: 'POST', body: fd })).json();
    store.set('voice', j.voice_id);
    say($('cloneMsg'), `“${name}” is ready. Pick it above and type something!`, 'ok');
    $('voiceName').value = ''; $('consent').checked = false; sampleBlob = null; $('sample').hidden = true;
    $('recTime').textContent = '0:00'; $('recHint').textContent = 'Tap to record'; $('fileIn').value = '';
    await loadVoices();
  } catch (err) {
    say($('cloneMsg'), err.message, 'err');
  } finally { updCloneBtn(); }
});

// ---------- History (IndexedDB, last 30 clips) ----------
const dbP = new Promise(res => {
  try {
    const r = indexedDB.open('myvoices', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('clips', { keyPath: 'time' });
    r.onsuccess = () => res(r.result);
    r.onerror = () => res(null);
  } catch { res(null); }
});
const tx = async (mode, fn) => {
  const db = await dbP; if (!db) return null;
  return new Promise(res => {
    const t = db.transaction('clips', mode), s = t.objectStore('clips');
    const r = fn(s); t.oncomplete = () => res(r?.result); t.onerror = () => res(null);
  });
};
let clips = [];
async function loadHistory() {
  clips = ((await tx('readonly', s => s.getAll())) || []).sort((a, b) => b.time - a.time);
  $('history').innerHTML = clips.length
    ? clips.map((c, i) => `<li><div class="grow"><div class="t">${esc(c.text.length > 80 ? c.text.slice(0, 80) + '…' : c.text)}</div>
        <div class="small">${esc(c.voice)} · ${esc(c.lang)} · ${new Date(c.time).toLocaleString()}</div></div>
        <button data-play="${i}" aria-label="Play">Play</button>
        <button data-save="${i}" aria-label="Save file">Save</button>
        <button data-rm="${i}" aria-label="Remove">✕</button></li>`).join('')
    : '<li class="empty">Clips you make show up here.</li>';
}
async function addHistory(c) {
  await tx('readwrite', s => s.put(c));
  const all = ((await tx('readonly', s => s.getAllKeys())) || []).sort((a, b) => b - a);
  for (const k of all.slice(30)) await tx('readwrite', s => s.delete(k));
  loadHistory();
}
$('history').addEventListener('click', async e => {
  const d = e.target.dataset;
  if (d.play) play(clips[d.play].blob);
  if (d.save) {
    const c = clips[d.save], file = new File([c.blob], `voice-${c.time}.mp3`, { type: 'audio/mpeg' });
    if (navigator.canShare?.({ files: [file] })) { try { await navigator.share({ files: [file] }); return; } catch (err) { if (err.name === 'AbortError') return; } }
    const a = document.createElement('a'); a.href = URL.createObjectURL(file); a.download = file.name; a.click();
  }
  if (d.rm) { await tx('readwrite', s => s.delete(clips[d.rm].time)); loadHistory(); }
});

// ---------- Start ----------
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
loadHistory();
show();
}
