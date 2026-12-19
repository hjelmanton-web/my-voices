// My Voices — spela in en röst och låt den säga vad du vill, på många språk.
// Två röstmotorer:
//   free   – Chatterbox Multilingual (öppen källkod) via Resemble AI:s gratis Hugging Face-sida.
//            Rösterna (inspelningarna) sparas i mobilens webbläsare (IndexedDB).
//   eleven – ElevenLabs API (kloning kräver betald plan). Rösterna sparas på ElevenLabs-kontot.
// Nycklar sparas bara i localStorage och skickas bara till respektive tjänst.

const $ = id => document.getElementById(id);
const store = {
  get: k => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
  del: k => { try { localStorage.removeItem(k); } catch {} },
};
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const say = (el, text, kind = '') => { el.textContent = text; el.className = 'msg ' + kind; };

const SPACE = 'ResembleAI/Chatterbox-Multilingual-TTS';
const XI = 'https://api.elevenlabs.io/v1';

const NAMES = {
  sv:'Svenska', en:'Engelska', no:'Norska', da:'Danska', fi:'Finska', de:'Tyska', fr:'Franska', es:'Spanska',
  it:'Italienska', pt:'Portugisiska', nl:'Nederländska', pl:'Polska', ru:'Ryska', tr:'Turkiska', el:'Grekiska',
  ar:'Arabiska', he:'Hebreiska', hi:'Hindi', ja:'Japanska', ko:'Koreanska', zh:'Kinesiska', ms:'Malajiska',
  sw:'Swahili', cs:'Tjeckiska', sk:'Slovakiska', hu:'Ungerska', ro:'Rumänska', bg:'Bulgariska', hr:'Kroatiska',
  uk:'Ukrainska', ta:'Tamil', id:'Indonesiska', fil:'Filippinska', vi:'Vietnamesiska',
};
const LANGS = {
  free: ['sv','en','no','da','fi','de','fr','es','it','pt','nl','pl','ru','tr','el','ar','he','hi','ja','ko','zh','ms','sw'],
  eleven: ['', 'sv','en','no','da','fi','de','fr','es','it','pt','nl','pl','ru','tr','el','ar','hi','ja','ko','zh','ms',
           'cs','sk','hu','ro','bg','hr','uk','ta','id','fil','vi'],
};
const langName = c => c ? NAMES[c] : 'Känn igen från texten';

let engine = store.get('engine') || 'free';
let voices = [];   // [{id, name, mine, blob?}]

// ---------- IndexedDB: clips + local voices ----------
const dbP = new Promise(res => {
  try {
    const r = indexedDB.open('myvoices', 2);
    r.onupgradeneeded = () => {
      const db = r.result;
      if (!db.objectStoreNames.contains('clips')) db.createObjectStore('clips', { keyPath: 'time' });
      if (!db.objectStoreNames.contains('voices')) db.createObjectStore('voices', { keyPath: 'id' });
    };
    r.onsuccess = () => res(r.result);
    r.onerror = () => res(null);
  } catch { res(null); }
});
async function tx(name, mode, fn) {
  const db = await dbP; if (!db) return null;
  return new Promise(res => {
    const t = db.transaction(name, mode), r = fn(t.objectStore(name));
    t.oncomplete = () => res(r?.result); t.onerror = () => res(null);
  });
}

// ---------- WAV helpers ----------
function encodeWav(samples, rate) {
  const out = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const w = (o, s) => [...s].forEach((c, i) => out.setUint8(o + i, c.charCodeAt(0)));
  w(0, 'RIFF'); out.setUint32(4, 36 + samples.length * 2, true); w(8, 'WAVE'); w(12, 'fmt ');
  out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, 1, true);
  out.setUint32(24, rate, true); out.setUint32(28, rate * 2, true); out.setUint16(32, 2, true); out.setUint16(34, 16, true);
  w(36, 'data'); out.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) out.setInt16(44 + i * 2, Math.max(-1, Math.min(1, samples[i])) * 0x7fff, true);
  return new Blob([out], { type: 'audio/wav' });
}
async function decode(blob) {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  try { return await ctx.decodeAudioData(await blob.arrayBuffer()); } finally { ctx.close(); }
}
// Mono, fixed rate, optionally capped length.
async function resample(buf, rate, maxSec = Infinity) {
  const len = Math.ceil(Math.min(buf.duration, maxSec) * rate);
  const off = new OfflineAudioContext(1, len, rate);
  const src = off.createBufferSource(); src.buffer = buf; src.connect(off.destination); src.start();
  return (await off.startRendering()).getChannelData(0);
}
async function toWav(blob, maxSec) {
  const buf = await decode(blob);
  return { wav: encodeWav(await resample(buf, 24000, maxSec), 24000), seconds: buf.duration };
}
async function joinWavs(blobs) {
  const rate = 24000, gap = new Float32Array(rate * 0.15), parts = [];
  for (const [i, b] of blobs.entries()) { if (i) parts.push(gap); parts.push(await resample(await decode(b), rate)); }
  const all = new Float32Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0; for (const p of parts) { all.set(p, o); o += p.length; }
  return encodeWav(all, rate);
}

// Split text into pieces of at most `max` characters, at sentence ends where possible.
function chunk(text, max = 280) {
  const out = []; let cur = '';
  const push = s => { if (s.trim()) out.push(s.trim()); };
  for (const sent of text.replace(/\s+/g, ' ').split(/(?<=[.!?…。！？])\s+/)) {
    if ((cur + ' ' + sent).trim().length <= max) { cur = (cur + ' ' + sent).trim(); continue; }
    push(cur); cur = '';
    if (sent.length <= max) { cur = sent; continue; }
    for (const word of sent.split(' ')) {
      if ((cur + ' ' + word).trim().length > max) { push(cur); cur = word.slice(0, max); }
      else cur = (cur + ' ' + word).trim();
    }
  }
  push(cur);
  return out;
}

// ---------- Engine: free (Chatterbox on Hugging Face) ----------
let hf = null, hfToken = null;
async function hfClient() {
  const tok = store.get('hfToken') || undefined;
  if (hf && hfToken === tok) return hf;
  const { Client } = await import('./gradio-client.js');
  hf = await Client.connect(SPACE, tok ? { hf_token: tok } : {});
  hfToken = tok;
  return hf;
}
function freeError(err) {
  const m = String(err?.message || err?.title || err || '');
  if (/zerogpu|quota/i.test(m)) return store.get('hfToken')
    ? 'Dagens gratiskvot hos Hugging Face är slut. Försök igen senare eller i morgon.'
    : 'Gratiskvoten är slut just nu. Lägg in en gratis Hugging Face-token i Inställningar så får du mer, eller försök igen senare.';
  if (/sleep|paused|building|not.*running|could not resolve|failed to fetch|network/i.test(m))
    return 'Kunde inte nå gratistjänsten just nu. Kolla internet och försök igen om en stund.';
  if (/token|unauthor|401/i.test(m)) return 'Hugging Face godkände inte din token. Kolla den i Inställningar.';
  return m || 'Något gick fel hos gratistjänsten. Försök igen.';
}
async function speakFree(voice, text, lang, progress) {
  const { handle_file } = await import('./gradio-client.js');
  const app = await hfClient();
  const pieces = chunk(text), out = [];
  for (const [i, piece] of pieces.entries()) {
    progress(pieces.length > 1 ? `Gör ljud… del ${i + 1} av ${pieces.length}` : 'Gör ljud… (kan ta en halv minut)');
    const r = await app.predict('/generate_tts_audio', {
      text_input: piece, language_id: lang, audio_prompt_path_input: handle_file(voice.blob),
      exaggeration_input: 0.5, temperature_input: 0.8, seed_num_input: 0, cfgw_input: 0.5,
    });
    const file = r.data?.[0];
    if (!file?.url) throw new Error('Inget ljud kom tillbaka.');
    const res = await fetch(file.url);
    if (!res.ok) throw new Error('Kunde inte hämta ljudet.');
    out.push(await res.blob());
  }
  return out.length === 1 ? out[0] : joinWavs(out);
}

// ---------- Engine: ElevenLabs ----------
async function xi(path, opts = {}, key = store.get('xiKey')) {
  if (!key) throw new Error('Lägg in din ElevenLabs-nyckel i Inställningar.');
  const res = await fetch(XI + path, { ...opts, headers: { 'xi-api-key': key, ...(opts.headers || {}) } });
  if (!res.ok) {
    let d = '';
    try { const j = await res.json(); d = j.detail?.message || j.detail?.status || (typeof j.detail === 'string' ? j.detail : ''); } catch {}
    if (res.status === 401) d = 'ElevenLabs godkände inte nyckeln.';
    if (/instant_voice_cloning|subscription|plan/i.test(d)) d = 'Kloning hos ElevenLabs kräver betald plan. Byt till Gratis-motorn i Inställningar.';
    throw new Error(d || `ElevenLabs-fel ${res.status}`);
  }
  return res;
}

// ---------- Voices ----------
async function loadVoices() {
  if (engine === 'free') {
    voices = ((await tx('voices', 'readonly', s => s.getAll())) || [])
      .sort((a, b) => a.time - b.time).map(v => ({ ...v, mine: true }));
  } else {
    voices = [];
    if (store.get('xiKey')) {
      try {
        const j = await (await xi('/voices')).json();
        voices = (j.voices || []).map(v => ({ id: v.voice_id, name: v.name, mine: ['cloned','generated','professional'].includes(v.category) }));
      } catch (err) { say($('speakMsg'), err.message, 'err'); }
    }
  }
  renderVoices();
}

function renderVoices() {
  const mine = voices.filter(v => v.mine);
  const list = engine === 'eleven' && $('showPremade').checked ? voices : mine;
  const last = store.get('voice:' + engine);
  $('voiceSel').innerHTML = list.length
    ? list.map(v => `<option value="${esc(v.id)}">${esc(v.name)}${v.mine ? '' : ' (färdig röst)'}</option>`).join('')
    : '<option value="">Inga röster än – lägg till en nedan</option>';
  if (list.some(v => v.id === last)) $('voiceSel').value = last;
  $('voiceList').innerHTML = mine.length
    ? mine.map(v => `<li><div class="grow"><div class="t">${esc(v.name)}</div>${v.seconds ? `<div class="small">${Math.round(v.seconds)} s inspelning</div>` : ''}</div>
        ${v.blob ? `<button data-hear="${esc(v.id)}" aria-label="Lyssna på ${esc(v.name)}">Lyssna</button>` : ''}
        <button data-use="${esc(v.id)}">Välj</button>
        <button data-del="${esc(v.id)}" aria-label="Ta bort ${esc(v.name)}">Ta bort</button></li>`).join('')
    : '<li class="empty">Inga sparade röster än.</li>';
}

$('voiceList').addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  const { use, del, hear } = b.dataset;
  if (hear) play(voices.find(v => v.id === hear).blob);
  if (use) { $('voiceSel').value = use; store.set('voice:' + engine, use); scrollTo({ top: 0, behavior: 'smooth' }); }
  if (del) {
    if (b.dataset.sure !== '1') { b.dataset.sure = '1'; b.textContent = 'Säker?'; setTimeout(() => { b.dataset.sure = ''; b.textContent = 'Ta bort'; }, 3000); return; }
    b.disabled = true;
    try {
      if (engine === 'free') await tx('voices', 'readwrite', s => s.delete(del));
      else await xi('/voices/' + encodeURIComponent(del), { method: 'DELETE' });
      await loadVoices();
    } catch (err) { b.disabled = false; say($('cloneMsg'), err.message, 'err'); }
  }
});
$('voiceSel').addEventListener('change', e => store.set('voice:' + engine, e.target.value));

// ---------- Engine-dependent UI ----------
function applyEngine() {
  const prev = store.get('lang:' + engine) ?? (engine === 'free' ? 'sv' : '');
  $('langSel').innerHTML = LANGS[engine].map(c => `<option value="${c}">${langName(c)}</option>`).join('');
  $('langSel').value = LANGS[engine].includes(prev) ? prev : LANGS[engine][0];
  $('recTip').textContent = engine === 'free'
    ? 'Spela in 10–30 sekunder tydligt prat i ett tyst rum. Spela bara in dig själv, eller någon som har sagt ja till att rösten kopieras.'
    : 'Spela in 30–60 sekunder tydligt prat i ett tyst rum. Spela bara in dig själv, eller någon som har sagt ja till att rösten kopieras.';
  $('modeNote').innerHTML = engine === 'free'
    ? `Gratisläge: rösterna sparas på din mobil. Ljudet görs av Chatterbox på Hugging Face, som kan ha kö och en daglig gräns.${store.get('hfToken') ? '' : ' Tips: lägg in en gratis Hugging Face-token under Inställningar.'}`
    : (store.get('xiKey') ? 'ElevenLabs-läge.' : 'ElevenLabs-läge: lägg in din API-nyckel under Inställningar.');
  loadVoices();
}
$('langSel').addEventListener('change', e => store.set('lang:' + engine, e.target.value));

// ---------- Settings ----------
function syncSetVis() {
  const e = document.querySelector('input[name=engine]:checked')?.value;
  $('freeSet').hidden = e !== 'free'; $('elevenSet').hidden = e !== 'eleven';
}
$('openSettings').addEventListener('click', () => {
  document.querySelector(`input[name=engine][value=${engine}]`).checked = true;
  $('hfToken').value = store.get('hfToken') || '';
  $('apiKey').value = store.get('xiKey') || '';
  $('showPremade').checked = store.get('premade') === '1';
  say($('setMsg'), ''); syncSetVis();
  $('settings').showModal();
});
document.querySelectorAll('input[name=engine]').forEach(r => r.addEventListener('change', syncSetVis));
$('saveSettings').addEventListener('click', async () => {
  const eng = document.querySelector('input[name=engine]:checked').value;
  const tok = $('hfToken').value.trim(), key = $('apiKey').value.trim();
  if (tok && !/^hf_/.test(tok)) return say($('setMsg'), 'En Hugging Face-token börjar med hf_', 'err');
  if (eng === 'eleven' && key && key !== store.get('xiKey')) {
    say($('setMsg'), 'Kollar nyckeln…');
    try { await xi('/voices', {}, key); } catch (err) { return say($('setMsg'), err.message, 'err'); }
  }
  tok ? store.set('hfToken', tok) : store.del('hfToken');
  key ? store.set('xiKey', key) : store.del('xiKey');
  store.set('premade', $('showPremade').checked ? '1' : '0');
  engine = eng; store.set('engine', eng);
  $('settings').close();
  applyEngine();
});
$('closeSettings').addEventListener('click', () => $('settings').close());
$('forget').addEventListener('click', () => {
  store.del('hfToken'); store.del('xiKey'); hf = null;
  $('hfToken').value = ''; $('apiKey').value = '';
  say($('setMsg'), 'Nycklarna är borttagna från mobilen.', 'ok');
  applyEngine();
});

// ---------- Speak ----------
$('text').value = store.get('draft') || '';
const updCount = () => { $('count').textContent = `${$('text').value.length} / 2000`; store.set('draft', $('text').value); };
$('text').addEventListener('input', updCount); updCount();

$('speakBtn').addEventListener('click', async () => {
  const voice = voices.find(v => v.id === $('voiceSel').value), text = $('text').value.trim(), lang = $('langSel').value;
  if (!voice) return say($('speakMsg'), 'Lägg till en röst först.', 'err');
  if (!text) return say($('speakMsg'), 'Skriv något som rösten ska säga.', 'err');
  $('speakBtn').disabled = true;
  const progress = m => say($('speakMsg'), m);
  progress('Gör ljud…');
  try {
    let blob;
    if (engine === 'free') blob = await speakFree(voice, text, lang, progress);
    else {
      const body = lang ? { text, model_id: 'eleven_turbo_v2_5', language_code: lang } : { text, model_id: 'eleven_multilingual_v2' };
      blob = await (await xi(`/text-to-speech/${encodeURIComponent(voice.id)}?output_format=mp3_44100_128`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'audio/mpeg' }, body: JSON.stringify(body),
      })).blob();
    }
    play(blob);
    say($('speakMsg'), '');
    await addHistory({ text, voice: voice.name, lang: langName(lang), blob, time: Date.now() });
  } catch (err) {
    say($('speakMsg'), engine === 'free' ? freeError(err) : err.message, 'err');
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
    return say($('cloneMsg'), 'Mikrofonen är blockerad. Tillåt mikrofon för den här sidan i webbläsarens inställningar.', 'err');
  }
  chunks = [];
  rec = new MediaRecorder(stream);
  rec.ondataavailable = e => e.data.size && chunks.push(e.data);
  rec.onstop = () => setSample(new Blob(chunks, { type: rec.mimeType || 'audio/webm' }));
  rec.start();
  $('recBtn').classList.add('on'); $('recBtn').setAttribute('aria-label', 'Sluta spela in');
  $('recHint').textContent = 'Spelar in… tryck för att sluta';
  t0 = Date.now();
  timer = setInterval(() => {
    const s = Math.floor((Date.now() - t0) / 1000);
    $('recTime').textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
    if (s >= 180) stopRec();
  }, 250);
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
  $('recBtn').classList.remove('on'); $('recBtn').setAttribute('aria-label', 'Börja spela in');
  $('recHint').textContent = 'Tryck för att spela in igen';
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

$('cloneBtn').addEventListener('click', async () => {
  const name = $('voiceName').value.trim();
  $('cloneBtn').disabled = true;
  say($('cloneMsg'), 'Förbereder ljudet…');
  try {
    let wav, seconds;
    try { ({ wav, seconds } = await toWav(sampleBlob, engine === 'free' ? 30 : 180)); }
    catch { throw new Error('Kunde inte läsa ljudet. Prova att spela in igen, eller välj en annan fil.'); }
    const min = engine === 'free' ? 5 : 10;
    if (seconds < min) throw new Error(`Inspelningen är för kort. Spela in minst ${engine === 'free' ? 10 : 30} sekunder.`);
    let id;
    if (engine === 'free') {
      id = 'local-' + Date.now();
      const ok = await tx('voices', 'readwrite', s => s.put({ id, name, blob: wav, seconds: Math.min(seconds, 30), time: Date.now() }));
      if (ok === null) throw new Error('Kunde inte spara rösten på mobilen.');
      say($('cloneMsg'), `”${name}” är sparad. Välj den ovan och skriv något!`, 'ok');
    } else {
      say($('cloneMsg'), 'Skapar rösten hos ElevenLabs…');
      const fd = new FormData();
      fd.append('name', name); fd.append('description', 'Skapad med My Voices'); fd.append('files', wav, 'sample.wav');
      id = (await (await xi('/voices/add', { method: 'POST', body: fd })).json()).voice_id;
      say($('cloneMsg'), `”${name}” är klar. Välj den ovan och skriv något!`, 'ok');
    }
    store.set('voice:' + engine, id);
    $('voiceName').value = ''; $('consent').checked = false; sampleBlob = null; $('sample').hidden = true;
    $('recTime').textContent = '0:00'; $('recHint').textContent = 'Tryck för att spela in'; $('fileIn').value = '';
    await loadVoices();
  } catch (err) {
    say($('cloneMsg'), err.message, 'err');
  } finally { updCloneBtn(); }
});

// ---------- History (last 30 clips) ----------
let clips = [];
async function loadHistory() {
  clips = ((await tx('clips', 'readonly', s => s.getAll())) || []).sort((a, b) => b.time - a.time);
  $('history').innerHTML = clips.length
    ? clips.map((c, i) => `<li><div class="grow"><div class="t">${esc(c.text.length > 80 ? c.text.slice(0, 80) + '…' : c.text)}</div>
        <div class="small">${esc(c.voice)} · ${esc(c.lang)} · ${new Date(c.time).toLocaleString('sv-SE')}</div></div>
        <button data-play="${i}" aria-label="Spela">Spela</button>
        <button data-save="${i}" aria-label="Spara som fil">Spara</button>
        <button data-rm="${i}" aria-label="Ta bort">✕</button></li>`).join('')
    : '<li class="empty">Klippen du gör hamnar här.</li>';
}
async function addHistory(c) {
  await tx('clips', 'readwrite', s => s.put(c));
  const keys = ((await tx('clips', 'readonly', s => s.getAllKeys())) || []).sort((a, b) => b - a);
  for (const k of keys.slice(30)) await tx('clips', 'readwrite', s => s.delete(k));
  loadHistory();
}
$('history').addEventListener('click', async e => {
  const d = e.target.closest('button')?.dataset; if (!d) return;
  if (d.play) play(clips[d.play].blob);
  if (d.save) {
    const c = clips[d.save], ext = /wav/.test(c.blob.type) ? 'wav' : 'mp3';
    const file = new File([c.blob], `my-voices-${c.time}.${ext}`, { type: c.blob.type || 'audio/mpeg' });
    if (navigator.canShare?.({ files: [file] })) { try { await navigator.share({ files: [file] }); return; } catch (err) { if (err.name === 'AbortError') return; } }
    const a = document.createElement('a'); a.href = URL.createObjectURL(file); a.download = file.name; a.click();
  }
  if (d.rm) { await tx('clips', 'readwrite', s => s.delete(clips[d.rm].time)); loadHistory(); }
});

// ---------- Start ----------
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
loadHistory();
applyEngine();
