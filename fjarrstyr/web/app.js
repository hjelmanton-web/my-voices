'use strict';
const $ = (id) => document.getElementById(id);
const canvas = $('screen'), ctx = canvas.getContext('2d');

let ws = null, retry = 0, retryTimer = 0;
let frame = null;                          // latest picture of the PC screen
let cursor = null;                         // mouse pointer, 0..1
let view = { zoom: 1, x: 0, y: 0 };        // x, y: pan in CSS pixels from centred
let quality = localStorage.getItem('quality') || 'mid';
const mods = new Set();
let version = 0;
let monitor = Number(localStorage.getItem('monitor')) || 0, monitors = 1;

// ---------- connection ----------
function send(m) {
  if (ws && ws.readyState === 1) { ws.send(JSON.stringify(m)); return true; }
  return false;
}
function status(text) { $('status').textContent = text; $('status').hidden = !text; }

async function start() {
  clearTimeout(retryTimer);
  if (ws) return;
  let res;
  // Without a limit, a computer that is off leaves the app waiting for minutes.
  const limit = new AbortController(), timer = setTimeout(() => limit.abort(), 8000);
  try { res = await fetch('/api/me', { signal: limit.signal }); } catch { return again(); } finally { clearTimeout(timer); }
  if (res.status === 401) { localStorage.removeItem('paired'); $('app').hidden = true; $('pair').hidden = false; toSay = null; return; }
  if (!res.ok) return again();
  if (ws) return;
  const me = await res.json();
  // The computer has been updated: get the new app too.
  if (version && me.version !== version) return location.reload();
  version = me.version;
  showPrograms(me.program);
  localStorage.setItem('paired', '1');
  $('pair').hidden = true; $('app').hidden = false;
  connect();
}
function again() {
  $('pair').hidden = true; $('app').hidden = false;
  status('Når inte datorn. Kolla att den är på och att Tailscale är igång i mobilen. Försöker igen…');
  clearTimeout(retryTimer);
  retryTimer = setTimeout(start, Math.min(10000, 1000 * 2 ** retry++));
}
function connect() {
  status('Ansluter…');
  const sock = ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  sock.binaryType = 'arraybuffer';
  stopVideo(); stopCall();
  sock.onopen = () => {
    retry = 0;
    if (canVideo()) send({ t: 'video', on: true });
    send({ t: 'quality', value: quality });
    if (monitor) send({ t: 'monitor', i: monitor });  // the screen used last time
    if (canCall()) send({ t: 'call', on: true });
    if (soundOn) openSound();
    // Not if it took long: nobody expects an old command to happen.
    if (toSay && Date.now() - toSay.at < 20000) send(toSay.m);
    toSay = null;
  };
  sock.onmessage = async (e) => {
    if (typeof e.data === 'string') return onInfo(JSON.parse(e.data));
    if (isVideo(e.data)) return decodeVideo(sock, e.data);
    try {
      const next = await decode(e.data);
      if (call && call.live) return;
      if (frame && frame.close) frame.close();
      frame = next; status(''); draw();
    } finally { if (sock === ws) send({ t: 'ack' }); }
  };
  sock.onclose = () => { if (sock === ws) { ws = null; if (!document.hidden) again(); } };
}
// ---------- video call ----------
// The best way to get the picture. Until it works, or if it doesn't, the computer sends pictures as below.
let call = null, callTries = 0;            // call.live: it is what the screen shows
let pictures = 0;                          // delay of the pictures when there is no call, milliseconds
function soundText() { return soundOn && soundDelay ? `, ljud ${Math.round(soundDelay)} ms` : ''; }
function pictureDelay() { return call && call.live ? call.delay || 0 : pictures; }
function watchDelay(c) {
  // From when the computer captured a picture until the phone shows it.
  const v = $('live');
  if (c !== call || !v.requestVideoFrameCallback) return;
  v.requestVideoFrameCallback((now, m) => {
    if (c !== call) return;
    const d = m.expectedDisplayTime - m.captureTime;
    if (d > 0 && d < 3000) c.delay = c.delay ? c.delay + (d - c.delay) * 0.1 : d;
    setTimeout(watchDelay, 100, c);
  });
}
function canCall() { return !!window.RTCPeerConnection; }
let callTimer = 0;
function askForCall(wait) {
  clearTimeout(callTimer);
  callTimer = setTimeout(() => { if (!call && canCall()) send({ t: 'call', on: true }); }, wait);
}
// Never stay with the slower pictures: games can interrupt the call when they change the screen.
setInterval(() => { if (!call && callTries < 4) askForCall(0); }, 30000);
function stopCall() {
  const c = call;
  call = null;
  if (!c) return;
  clearInterval(c.timer); clearTimeout(c.limit);
  c.pc.close();
  $('live').srcObject = null; $('live').hidden = true;
  if (c.live) { frame = c.before; send({ t: 'live', on: false }); }
}
async function onOffer(m) {
  stopCall();
  const pc = new RTCPeerConnection(), c = call = { pc, early: [], live: false, cursor: m.cursor };
  const lost = () => {
    if (c !== call) return;
    stopCall(); draw();
    if (callTries++ < 3) askForCall(5000);
  };
  c.limit = setTimeout(() => { if (!c.live) lost(); }, 12000);
  pc.onicecandidate = (e) => { if (c === call && e.candidate && e.candidate.candidate) send({ t: 'candidate', line: e.candidate.candidate, mid: e.candidate.sdpMid }); };
  pc.onconnectionstatechange = () => {
    if (pc.connectionState === 'failed') lost();
    if (pc.connectionState === 'disconnected') setTimeout(() => { if (pc.connectionState === 'disconnected') lost(); }, 3000);
  };
  pc.ontrack = (e) => {
    if ('jitterBufferTarget' in e.receiver) e.receiver.jitterBufferTarget = 0;  // show at once
    else if ('playoutDelayHint' in e.receiver) e.receiver.playoutDelayHint = 0;
    const v = $('live');
    v.srcObject = new MediaStream([e.track]);
    const begin = () => {
      if (c !== call || !v.videoWidth) return;
      if (!c.live) {
        c.live = true; c.before = frame; callTries = 0;
        stopVideo(); send({ t: 'live', on: true }); status('');
        c.timer = setInterval(() => callStats(c), 2000);
        watchDelay(c);
      }
      frame = { width: v.videoWidth, height: v.videoHeight, live: true };
      v.hidden = false; draw();
    };
    v.onresize = v.onplaying = begin;
    v.play().catch(() => {});
  };
  try {
    await pc.setRemoteDescription({ type: 'offer', sdp: m.sdp });
    await pc.setLocalDescription(await pc.createAnswer());
    send({ t: 'answer', sdp: pc.localDescription.sdp });
    c.ready = true;
    for (const x of c.early.splice(0)) await pc.addIceCandidate(x);
  } catch (err) { lost(); }
}
function onCandidate(m) {
  if (!call) return;
  const x = { candidate: m.line, sdpMid: m.mid };
  if (call.ready) call.pc.addIceCandidate(x).catch(() => {}); else call.early.push(x);
}
async function callStats(c) {
  let now = null, trip = 0;
  (await c.pc.getStats()).forEach((s) => {
    if (s.type === 'inbound-rtp' && s.kind === 'video') now = s;
    if (s.type === 'candidate-pair' && s.nominated && s.currentRoundTripTime) trip = s.currentRoundTripTime;
  });
  if (c !== call || !now) return;
  const was = c.was; c.was = now;
  if (!was) return;
  const time = (now.timestamp - was.timestamp) / 1000, per = (k) => (now[k] || 0) - (was[k] || 0);
  const wait = per('jitterBufferEmittedCount') ? per('jitterBufferDelay') / per('jitterBufferEmittedCount') : 0;
  const unpack = per('framesDecoded') ? per('totalDecodeTime') / per('framesDecoded') : 0;
  $('stats').textContent = `Just nu: ${Math.round(per('framesDecoded') / time)} bilder/s, `
    + `${(per('bytesReceived') * 8 / time / 1e6).toFixed(1).replace('.', ',')} Mbit/s, `
    + `fördröjning ${Math.round(c.delay || (trip / 2 + wait + unpack) * 1000)} ms${soundText()} (videosamtal, ${now.frameWidth}×${now.frameHeight}, `
    + `datorn ser ${c.sending && c.sending.seen !== null ? c.sending.seen : '?'}/s och skickar ${c.sending ? c.sending.fps : '?'}/s`
    + `${c.sending && typeof c.sending.card === 'boolean' ? (c.sending.card ? ' med grafikkortet' : ' med processorn') : ''}`
    + `${c.sending ? { cpu: ', datorn hinner inte med', bandwidth: ', nätet bromsar' }[c.sending.limit] || '' : ''})`;
}

// ---------- video ----------
let worker = null, noVideo = false, gl = null, picture = null;
function canVideo() { return !noVideo && !!window.Worker && !!window.WebAssembly && !!startGl(); }
function isVideo(data) { const b = new Uint8Array(data, 0, 3); return b[0] === 0 && b[1] === 0; }  // JPEG starts with FF D8
function stopVideo() { if (worker) worker.terminate(); worker = null; picture = null; }
function decodeVideo(sock, data) {
  // It was already on its way when this was turned off.
  if (noVideo || (call && call.live)) return send({ t: 'ack' });
  if (!worker) {
    const mine = worker = new Worker('video-worker.js');
    const failed = () => {
      // Go back to plain pictures, which every phone can show.
      if (mine !== worker) return;
      noVideo = true; stopVideo(); send({ t: 'video', on: false });
    };
    mine.onerror = failed;
    mine.onmessage = (e) => {
      if (mine !== worker) return;
      if (sock === ws) send({ t: 'ack' });
      if (e.data.failed) return failed();
      picture = e.data; status(''); draw();
    };
  }
  worker.postMessage(data, [data]);
}
function startGl() {
  if (gl && !gl.isContextLost()) return gl;
  const c = document.createElement('canvas');
  gl = c.getContext('webgl', { alpha: false, antialias: false, depth: false, preserveDrawingBuffer: true });
  if (!gl) return null;
  const shader = (type, code) => { const s = gl.createShader(type); gl.shaderSource(s, code); gl.compileShader(s); return s; };
  const p = gl.createProgram();
  gl.attachShader(p, shader(gl.VERTEX_SHADER,
    'attribute vec2 a; varying vec2 v; void main() { v = vec2(a.x, 1.0 - a.y); gl_Position = vec4(a * 2.0 - 1.0, 0, 1); }'));
  gl.attachShader(p, shader(gl.FRAGMENT_SHADER, `precision mediump float; varying vec2 v; uniform sampler2D Y, U, V;
    void main() {
      float y = 1.1644 * (texture2D(Y, v).r - 0.0627), u = texture2D(U, v).r - 0.502, w = texture2D(V, v).r - 0.502;
      gl_FragColor = vec4(y + 1.596 * w, y - 0.3918 * u - 0.813 * w, y + 2.0172 * u, 1);
    }`));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) { gl = null; return null; }
  gl.useProgram(p);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(gl.getAttribLocation(p, 'a'), 2, gl.FLOAT, false, 0, 0);
  gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  ['Y', 'U', 'V'].forEach((name, i) => {
    gl.activeTexture(gl.TEXTURE0 + i);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.uniform1i(gl.getUniformLocation(p, name), i);
  });
  return gl;
}
function showPicture() {
  // Turns the newest decoded picture into the frame that paint() draws.
  const { width: w, height: h, picture: data } = picture;
  picture = null;
  if (!startGl()) return;
  const c = gl.canvas, n = w * h;
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; gl.viewport(0, 0, w, h); }
  [[w, h, 0], [w / 2, h / 2, n], [w / 2, h / 2, n * 5 / 4]].forEach(([pw, ph, at], i) => {
    gl.activeTexture(gl.TEXTURE0 + i);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, pw, ph, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, data.subarray(at, at + pw * ph));
  });
  gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  if (frame && frame.close) frame.close();
  frame = c;
}

function decode(data) {
  const blob = new Blob([data], { type: 'image/jpeg' });
  if (window.createImageBitmap) return createImageBitmap(blob);
  return new Promise((ok, fail) => {
    const img = new Image(), url = URL.createObjectURL(blob);
    img.onload = () => { URL.revokeObjectURL(url); ok(img); };
    img.onerror = fail; img.src = url;
  });
}
function onInfo(m) {
  if (m.t === 'update') onUpdate(m);
  if (m.t === 'said') onSaid(m);
  if (m.t === 'phrases') onPhrases(m);
  if (m.t === 'mic') onMic(m);
  if (m.t === 'offer') onOffer(m);
  if (m.t === 'candidate') onCandidate(m);
  if (m.t === 'call_ended') { stopCall(); draw(); askForCall(2000); }
  if (m.t === 'sending' && call) call.sending = m;
  if (m.t === 'cursor') { cursor = m; followCursor(); draw(); }
  if (m.t === 'error') { status(m.text); setTimeout(() => status(''), 3000); }
  if (m.t === 'stats') {
    pictures = m.delay;
    $('stats').textContent = m.fps
      ? `Just nu: ${m.fps} bilder/s, ${String(m.mbit).replace('.', ',')} Mbit/s, fördröjning ${m.delay} ms${soundText()}${m.video ? ' (reservbild)' : ' (enkel bild)'}`
      : 'Just nu: bilden står still, inget skickas.';
    if (m.why) $('stats').textContent += ` Videosamtalet startade inte: ${m.why}`;
  }
  if (m.t === 'state') {
    status({
      locked: 'Datorn är låst eller visar en säkerhetsfråga. Det går inte att styra härifrån, den måste låsas upp på plats.',
      capture: 'Datorn svarar men skickar ingen bild just nu. Försöker igen… Orsaken står i fönstret på datorn.',
    }[m.problem] || '');
    if (m.monitors) { monitors = m.monitors; monitor = m.monitor; }
    $('swap').hidden = monitors < 2;
    $('swap').textContent = `Skärm ${monitor + 1}/${monitors}`;
  }
}
document.addEventListener('visibilitychange', () => {
  // Close when the app is in the background, so it uses no mobile data.
  if (document.hidden) { clearTimeout(retryTimer); stopCall(); callTries = 0; closeSound(); if (ws) { const s = ws; ws = null; s.close(); } }
  else { retry = 0; start(); }
});

// ---------- drawing ----------
function rect() {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!frame) return null;
  const s = Math.min(w / frame.width, h / frame.height) * view.zoom;
  const fw = frame.width * s, fh = frame.height * s;
  // Keep the picture inside the view: no panning past its edges.
  const mx = Math.max(0, (fw - w) / 2), my = Math.max(0, (fh - h) / 2);
  view.x = Math.min(mx, Math.max(-mx, view.x));
  view.y = Math.min(my, Math.max(-my, view.y));
  return { x: (w - fw) / 2 + view.x, y: (h - fh) / 2 + view.y, w: fw, h: fh };
}
let queued = false;
function draw() { if (!queued) { queued = true; requestAnimationFrame(paint); } }
function paint() {
  queued = false;
  if (picture) showPicture();
  const dpr = window.devicePixelRatio || 1;
  const w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const r = rect();
  if (!r) return;
  if (frame.live) {
    const v = $('live');
    v.style.width = `${frame.width}px`; v.style.height = `${frame.height}px`;
    v.style.transform = `translate(${r.x}px, ${r.y}px) scale(${r.w / frame.width}, ${r.h / frame.height})`;
  } else ctx.drawImage(frame, r.x, r.y, r.w, r.h);
  if (cursor && !(frame.live && call && call.cursor) && cursor.x >= 0 && cursor.x <= 1 && cursor.y >= 0 && cursor.y <= 1) {
    ctx.save();
    ctx.translate(r.x + cursor.x * r.w, r.y + cursor.y * r.h);
    ctx.beginPath();
    [[0, 0], [0, 17], [4, 13], [7, 19], [10, 18], [7, 12], [12, 12]].forEach(([x, y]) => ctx.lineTo(x, y));
    ctx.closePath();
    ctx.fillStyle = '#fff'; ctx.strokeStyle = '#000'; ctx.lineWidth = 1.5;
    ctx.fill(); ctx.stroke(); ctx.restore();
  }
  $('fit').hidden = view.zoom === 1;
}
function resetView() { view = { zoom: 1, x: 0, y: 0 }; draw(); }
$('fit').onclick = resetView;
$('swap').onclick = () => {
  const i = (monitor + 1) % monitors;
  localStorage.setItem('monitor', i);
  callTries = 0;
  stopCall();
  resetView();
  send({ t: 'monitor', i });
};

// ---------- touch ----------
const HOLD_MS = 450, SLOP = 10;
const fingers = new Map();
let g = null;             // current gesture
let lastTap = null;

function toPc(p, clamp) {
  const r = rect();
  if (!r) return null;
  const x = (p.x - r.x) / r.w, y = (p.y - r.y) / r.h;
  if (!clamp && (x < 0 || x > 1 || y < 0 || y > 1)) return null;
  return { x: Math.min(1, Math.max(0, x)), y: Math.min(1, Math.max(0, y)) };
}
function at(e) { const b = canvas.getBoundingClientRect(); return { x: e.clientX - b.left, y: e.clientY - b.top }; }
function spread() {
  const [a, b] = [...fingers.values()];
  return { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
}

canvas.addEventListener('pointerdown', (e) => {
  e.preventDefault();
  document.activeElement.blur();
  try { canvas.setPointerCapture(e.pointerId); } catch { /* finger already lifted */ }
  fingers.set(e.pointerId, at(e));
  if (fingers.size === 1) {
    const p = at(e), me = g = { mode: 'tap', start: p, last: p, pc: toPc(p), sx: 0, sy: 0 };
    if (!me.pc) me.mode = 'none';
    me.timer = setTimeout(() => {
      if (g === me && me.mode === 'tap') { me.mode = 'hold'; if (navigator.vibrate) navigator.vibrate(15); }
    }, HOLD_MS);
  } else if (fingers.size === 2) {
    clearTimeout(g.timer);
    if (g.mode === 'drag') send({ t: 'up' });
    g = { mode: 'pinch', from: spread(), view: { ...view } };
  }
});
canvas.addEventListener('pointermove', (e) => {
  if (!fingers.has(e.pointerId) || !g) return;
  const p = at(e);
  fingers.set(e.pointerId, p);
  if (g.mode === 'pinch') {
    if (fingers.size !== 2) return;
    const s = spread(), zoom = Math.min(8, Math.max(1, g.view.zoom * s.d / g.from.d)), k = zoom / g.view.zoom;
    const cx = canvas.clientWidth / 2, cy = canvas.clientHeight / 2;
    // The point between the fingers stays between the fingers.
    view = { zoom, x: s.x - cx - (g.from.x - cx - g.view.x) * k, y: s.y - cy - (g.from.y - cy - g.view.y) * k };
    return draw();
  }
  const moved = Math.hypot(p.x - g.start.x, p.y - g.start.y) > SLOP;
  if (g.mode === 'tap' && moved) { clearTimeout(g.timer); g.mode = 'scroll'; }
  if (g.mode === 'hold' && moved) { g.mode = 'drag'; send({ t: 'down', ...g.pc }); }
  if (g.mode === 'scroll') { g.sx += p.x - g.last.x; g.sy += p.y - g.last.y; later(); }
  if (g.mode === 'drag') { g.to = toPc(p, true); later(); }
  g.last = p;
});
// At most one movement message per picture on the phone.
let waiting = false;
function later() { if (!waiting) { waiting = true; requestAnimationFrame(() => { waiting = false; flush(); }); } }
function flush() {
  if (!g) return;
  if (g.mode === 'scroll') {
    const dx = Math.round(-g.sx * 3), dy = Math.round(g.sy * 3);
    if (dx || dy) { g.sx = g.sy = 0; send({ t: 'scroll', ...g.pc, dx, dy }); }
  }
  if (g.mode === 'drag' && g.to) { send({ t: 'move', ...g.to }); g.to = null; }
}
function lift(e) {
  if (!fingers.delete(e.pointerId) || !g) return;
  const cancelled = e.type === 'pointercancel';
  clearTimeout(g.timer);
  flush();
  if (g.mode === 'drag') send({ t: 'up' });
  if (!cancelled && g.mode === 'hold') send({ t: 'click', button: 'right', ...g.pc });
  if (!cancelled && g.mode === 'tap') {
    // Fingers never hit the same spot twice, but Windows wants that for a double click.
    const now = performance.now();
    const twice = lastTap && now - lastTap.time < 400 &&
      Math.hypot(lastTap.p.x - g.start.x, lastTap.p.y - g.start.y) < 30;
    const pc = twice ? lastTap.pc : g.pc;
    lastTap = twice ? null : { time: now, p: g.start, pc };
    send({ t: 'click', button: 'left', ...pc });
  }
  g = fingers.size ? { mode: 'none' } : null;
}
canvas.addEventListener('pointerup', lift);
canvas.addEventListener('pointercancel', lift);
canvas.addEventListener('contextmenu', (e) => e.preventDefault());

// ---------- mouse controls ----------
const stick = { x: 0, y: 0, scroll: 0 };
let stickTimer = 0;
function sendStick() {
  send({ t: 'stick', ...stick });
  clearInterval(stickTimer);
  // Repeated while held: the computer stops by itself if the phone goes quiet.
  if (stick.x || stick.y || stick.scroll) stickTimer = setInterval(() => send({ t: 'stick', ...stick }), 150);
}
function hold(el, on, off) {
  // One finger per control, so that two thumbs can use two controls at once.
  let id = null;
  el.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    if (id !== null) return;
    id = e.pointerId;
    try { el.setPointerCapture(id); } catch { /* finger already lifted */ }
    on(e, true);
  });
  el.addEventListener('pointermove', (e) => { if (e.pointerId === id) on(e, false); });
  const end = (e) => { if (e.pointerId === id) { id = null; off(); } };
  el.addEventListener('pointerup', end);
  el.addEventListener('pointercancel', end);
  el.addEventListener('lostpointercapture', end);
  el.addEventListener('contextmenu', (e) => e.preventDefault());
}
function tick() { if (navigator.vibrate) navigator.vibrate(10); }

function joystick(el, onMove) {
  // Reports x and y from -1 to 1, at most once per picture on the phone.
  const knob = el.querySelector('.knob');
  let x = 0, y = 0, queued = false;
  const report = () => { queued = false; onMove(x, y); };
  hold(el, (e) => {
    const b = el.getBoundingClientRect(), reach = b.width / 2 - 20;
    x = (e.clientX - b.left - b.width / 2) / reach; y = (e.clientY - b.top - b.height / 2) / reach;
    const d = Math.hypot(x, y);
    if (d > 1) { x /= d; y /= d; }
    knob.style.transform = `translate(${x * reach}px, ${y * reach}px)`;
    if (d < 0.12) x = y = 0;  // a resting thumb does nothing
    if (!queued) { queued = true; requestAnimationFrame(report); }
  }, () => { x = y = 0; knob.style.transform = ''; report(); });
}
joystick($('stick'), (x, y) => { stick.x = +x.toFixed(3); stick.y = +y.toFixed(3); sendStick(); });

// WASD mode
const walk = new Set(), held = new Set();
let keysTimer = 0, keysSent = '';
function sendKeys() {
  const down = [...new Set([...walk, ...held])].sort(), key = down.join();
  if (key === keysSent) return;
  keysSent = key;
  send({ t: 'keys', down });
  clearInterval(keysTimer);
  if (down.length) keysTimer = setInterval(() => send({ t: 'keys', down }), 150);
}
joystick($('walk'), (x, y) => {
  walk.clear();
  const d = Math.hypot(x, y);
  if (d > 0.3) {  // eight directions
    if (y / d < -0.38) walk.add('w');
    if (y / d > 0.38) walk.add('s');
    if (x / d < -0.38) walk.add('a');
    if (x / d > 0.38) walk.add('d');
  }
  sendKeys();
});
document.querySelectorAll('[data-hold]').forEach((b) => {
  hold(b, (e, first) => { if (first) { b.classList.add('on'); tick(); held.add(b.dataset.hold); sendKeys(); } },
    () => { b.classList.remove('on'); held.delete(b.dataset.hold); sendKeys(); });
});
function setGame(on) {
  stick.game = on;
  localStorage.setItem('game', on ? '1' : '');
  $('game').setAttribute('aria-pressed', on);
  $('mouse').classList.toggle('game', on);
  $('esc').hidden = !on || $('mouse').hidden;
}
$('game').onclick = () => setGame(!stick.game);
setGame(!!localStorage.getItem('game'));

let wheelSince = 0;
hold($('wheel'), (e, first) => {
  const b = $('wheel').getBoundingClientRect();
  const v = Math.min(1, Math.max(-1, (b.top + b.height / 2 - e.clientY) / (b.height / 2)));
  if (first) {  // a tap is one notch, holding keeps scrolling
    wheelSince = performance.now();
    $('wheel').classList.add('on'); tick();
    send({ t: 'scroll', dy: v > 0 ? 120 : -120 });
    clearTimeout(hold.wheel);
    hold.wheel = setTimeout(sendStick, 300);
  }
  stick.scroll = +v.toFixed(3);
  if (performance.now() - wheelSince > 300) sendStick();
}, () => { clearTimeout(hold.wheel); $('wheel').classList.remove('on'); stick.scroll = 0; sendStick(); });

document.querySelectorAll('[data-click]').forEach((b) => {
  const button = b.dataset.click;
  // Pressed and released like a real button, so holding it and steering drags.
  hold(b, (e, first) => { if (first) { b.classList.add('on'); tick(); send({ t: 'down', button }); } },
    () => { b.classList.remove('on'); send({ t: 'up', button }); });
});
function followCursor() {
  // When zoomed in, keep the pointer in sight while steering.
  if (view.zoom === 1 || stick.game || !(stick.x || stick.y) || !frame) return;
  const r = rect(), w = canvas.clientWidth, h = canvas.clientHeight;
  const x = r.x + cursor.x * r.w, y = r.y + cursor.y * r.h, mx = w * 0.25, my = h * 0.25;
  view.x += Math.max(0, mx - x) - Math.max(0, x - (w - mx));
  view.y += Math.max(0, my - y) - Math.max(0, y - (h - my));
}

// ---------- sound ----------
const RATE = 48000;
const STEPS = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97,
  107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963,
  1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484,
  7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767];
const STEP_CHANGE = [-1, -1, -1, -1, 2, 4, 6, 8];
let soundOn = false, soundSock = null, audio = null;
let playAt = 0, playedTo = 0, lastNumber = 0;       // on the clock of `audio`, in seconds
let clocks = [], quickest = Infinity, slowest = 0, soundDelay = 0;  // milliseconds

function decodeSound(bytes, value, index) {
  // IMA ADPCM: 4 bits per sample.
  const out = new Float32Array(bytes.length * 2);
  for (let i = 0; i < out.length; i++) {
    const n = i & 1 ? bytes[i >> 1] & 15 : bytes[i >> 1] >> 4, step = STEPS[index];
    let d = step >> 3;
    if (n & 4) d += step;
    if (n & 2) d += step >> 1;
    if (n & 1) d += step >> 2;
    value = Math.max(-32768, Math.min(32767, n & 8 ? value - d : value + d));
    index = Math.max(0, Math.min(88, index + STEP_CHANGE[n & 7]));
    out[i] = value / 32768;
  }
  return out;
}
// Sound and picture take different ways here. Each piece of sound says when it was played on the computer, and we
// play it as long after that as the picture is behind, or as soon as it can be done without gaps.
function askClock(sock) { if (sock.readyState === 1) sock.send(String(performance.now())); }
function onClock(m) {
  // The quickest answer gives the best idea of the difference between the clocks.
  const now = performance.now(), trip = now - m.asked;
  clocks.push({ trip, ahead: m.clock - (now + m.asked) / 2 });
  if (clocks.length > 12) clocks.shift();
}
function soundOutputDelay() { return (audio.outputLatency || audio.baseLatency || 0) * 1000; }
function stretch(samples, length) {
  if (samples.length === length) return samples;
  const out = new Float32Array(length), step = (samples.length - 1) / (length - 1);
  for (let i = 0; i < length; i++) {
    const at = i * step, k = Math.min(samples.length - 2, Math.floor(at));
    out[i] = samples[k] + (samples[k + 1] - samples[k]) * (at - k);
  }
  return out;
}
function playSound(data) {
  if (!clocks.length || audio.state !== 'running') return;
  const head = new DataView(data), number = head.getUint32(0, true), half = (data.byteLength - 16) / 2;
  const now = performance.now(), ahead = clocks.reduce((a, b) => (b.trip < a.trip ? b : a)).ahead;
  let age = (now + ahead - head.getUint32(4, true)) % 2 ** 32;  // since it was played on the computer
  if (age < -(2 ** 31)) age += 2 ** 32;
  // The longest time it has taken lately, slowly forgotten. A short stop on the network can't hold it up for long.
  quickest = Math.min(age, quickest + 0.05);
  slowest = Math.min(Math.max(age, slowest - 0.4), quickest + 300);
  const wanted = Math.max(pictureDelay(), slowest + 15 + soundOutputDelay());
  const t = audio.currentTime + (wanted - age - soundOutputDelay()) / 1000;  // when to play it
  const missing = number - lastNumber - 1;  // silence on the computer, or dropped on the way
  lastNumber = number;
  let length = half * 2;
  if (missing > 0 && missing < 100) playAt += missing * length / RATE;
  const off = t - playAt;
  if (playAt && missing >= 0 && missing <= 4 && off < -0.15) return;  // far behind: skip ahead
  // After a silence, nobody hears that it is moved.
  if (!playAt || missing < 0 || missing > 4 || playAt < audio.currentTime + 0.003 || Math.abs(off) > 0.15) {
    if (t < audio.currentTime) return;  // too late for this one
    playAt = Math.max(t, playedTo);
  } else if (Math.abs(off) > 0.008) {
    // Slightly slower or faster until it fits, too little to be heard.
    length += Math.max(-12, Math.min(12, Math.round(off * RATE * 0.05)));
  }
  const buffer = audio.createBuffer(2, length, RATE);
  for (let c = 0; c < 2; c++) {
    buffer.copyToChannel(stretch(decodeSound(new Uint8Array(data, 16 + c * half, half), head.getInt16(8 + c * 4, true), head.getUint8(10 + c * 4)), length), c);
  }
  const source = audio.createBufferSource();
  source.buffer = buffer;
  source.connect(audio.destination);
  source.start(playAt);
  soundDelay = (playAt - audio.currentTime) * 1000 + age + soundOutputDelay();
  playAt += length / RATE;
  playedTo = playAt;
}
function openSound() {
  closeSound();
  playAt = 0; clocks = []; quickest = Infinity; slowest = 0;
  const sock = soundSock = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/sound`);
  sock.binaryType = 'arraybuffer';
  sock.onmessage = (e) => {
    if (sock !== soundSock) return;
    if (typeof e.data !== 'string') return playSound(e.data);
    const m = JSON.parse(e.data);
    if (m.t === 'clock') return onClock(m);
    setSound(false);
    onInfo(m);
  };
  sock.onopen = () => {
    for (let i = 0; i < 5; i++) setTimeout(askClock, i * 150, sock);
    const timer = setInterval(() => { if (sock === soundSock) askClock(sock); else clearInterval(timer); }, 5000);
  };
  sock.onclose = () => {
    if (sock !== soundSock) return;
    soundSock = null;
    // If the picture is also gone, connect() starts the sound again.
    setTimeout(() => { if (soundOn && !soundSock && ws && ws.readyState === 1) openSound(); }, 2000);
  };
}
function closeSound() { const s = soundSock; soundSock = null; if (s) s.close(); }
function setSound(on) {
  soundOn = on;
  $('sound').setAttribute('aria-pressed', on);
  if (!on) { closeSound(); if (audio) audio.suspend(); return; }
  // Must happen in the tap itself, or the phone refuses to play.
  if (!audio) audio = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: RATE });
  audio.resume();
  openSound();
}
$('sound').onclick = () => setSound(!soundOn);

// ---------- keyboard and buttons ----------
function fill(box, buttons) { box.textContent = ''; box.append(...buttons); }
function button(text, onclick, pressed) {
  const b = document.createElement('button');
  b.textContent = text; b.onclick = onclick;
  if (pressed !== undefined) b.setAttribute('aria-pressed', pressed);
  return b;
}
function clearMods() {
  mods.clear();
  document.querySelectorAll('[data-mod]').forEach((b) => b.setAttribute('aria-pressed', 'false'));
}
document.querySelectorAll('[data-mod]').forEach((b) => b.onclick = () => {
  const m = b.dataset.mod;
  if (mods.has(m)) mods.delete(m); else mods.add(m);
  b.setAttribute('aria-pressed', mods.has(m));
});
document.querySelectorAll('[data-key]').forEach((b) => b.onclick = () => {
  const fixed = b.dataset.mods ? b.dataset.mods.split(' ') : [...mods];
  send({ t: 'key', key: b.dataset.key, mods: fixed });
  clearMods();
});
$('textForm').onsubmit = (e) => {
  e.preventDefault();
  const text = $('text').value;
  if (!text) return;
  // With Ctrl, Alt or Win pressed, one character is a shortcut such as Ctrl+S.
  const ok = mods.size && [...text].length === 1
    ? send({ t: 'key', key: text.toLowerCase(), mods: [...mods] })
    : send({ t: 'text', text });
  if (ok) { $('text').value = ''; clearMods(); }
};
function showPrograms(names) {
  fill($('programs'), names.map((n, i) => button(n, () => send({ t: 'launch', i }))));
}
$('lock').onclick = () => {
  if (confirm('Lås datorn? Du kan inte låsa upp den från mobilen, bara på plats.')) send({ t: 'lock' });
};
function showQuality() {
  document.querySelectorAll('[data-quality]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.quality === quality));
}
document.querySelectorAll('[data-quality]').forEach((b) => b.onclick = () => {
  quality = b.dataset.quality; localStorage.setItem('quality', quality);
  showQuality(); send({ t: 'quality', value: quality });
});
document.querySelectorAll('[data-tab]').forEach((b) => b.onclick = () => {
  // Pressing the open tab again hides it, for more room for the picture.
  const open = b.getAttribute('aria-pressed') !== 'true';
  document.querySelectorAll('[data-tab]').forEach((o) => {
    const on = o === b && open;
    o.setAttribute('aria-pressed', on);
    if (o.dataset.tab === 'mouse') { $('mouse').hidden = $('game').hidden = !on; $('app').classList.toggle('mouse', on); $('esc').hidden = !on || !stick.game; }
    else $('p-' + o.dataset.tab).hidden = !on;
    if (o.dataset.tab === 'files' && on) showFiles();
    if (o.dataset.tab === 'more' && on) send({ t: 'phrases' });
  });
});

// ---------- voice ----------
// The phone's own speech recognition turns the voice into text, and the computer decides what to do.
let toSay = null, voiceTimer = 0, asked = null;
let tongue = localStorage.getItem('tongue') || (/^sv/i.test(navigator.language) ? 'sv-SE' : 'en-US');
function showVoice(text, { form = false, sure = false, stay = 0 } = {}) {
  clearTimeout(voiceTimer);
  $('said').textContent = text; $('sayForm').hidden = !form; $('sure').hidden = !sure; $('voice').hidden = false;
  if (stay) voiceTimer = setTimeout(hideVoice, stay);
}
function hideVoice() { clearTimeout(voiceTimer); $('voice').hidden = true; asked = null; }
function say(texts, sure) {
  const m = { t: 'say', texts, sure };
  showVoice(`”${texts[0]}”`);
  if (!send(m)) toSay = { m, at: Date.now() };  // the connection comes back in a moment
}
function typeInstead(why) { showVoice(why, { form: true }); }
let hears = false;
$('talk').onclick = () => {
  if (hears) { if (window.FjarrstyrVoice.stop) window.FjarrstyrVoice.stop(); return; }  // done talking
  if (!$('voice').hidden && !$('sayForm').hidden) return hideVoice();
  send({ t: 'listen' });
  if (!window.FjarrstyrVoice) {
    return typeInstead(/; wv\)/.test(navigator.userAgent)
      ? `Den här appen är för gammal för att lyssna. Öppna ${location.host}/app i Chrome i mobilen och installera den nya, så räcker det att prata. Tills dess kan du skriva här:`
      : 'Skriv ett kommando, eller tryck på mikrofonen på tangentbordet.');
  }
  onListening();
  window.FjarrstyrVoice.listen(tongue);
};
// Also called by the Android app, when it was opened with the button on the home screen.
function onListening() {
  if (audio) audio.suspend();  // or the phone hears the computer instead
  hears = true; $('talk').setAttribute('aria-pressed', 'true');
  showVoice('Lyssnar… Säg vad datorn ska göra.');
}
// Called by the Android app: what it has heard so far.
function onHearing(text) { if (hears && text) showVoice(`Lyssnar… ”${text}”`); }
// Called by the Android app: what it may have been, the best guess first. Null if the phone can't listen.
function onHeard(texts) {
  hears = false; $('talk').removeAttribute('aria-pressed');
  if (audio && soundOn) audio.resume();
  if (!texts) return typeInstead('Mobilen har ingen röstigenkänning. Skriv kommandot i stället.');
  if (!texts.length) return showVoice('Jag hörde inget. Tryck på Röst och försök igen.', { stay: 4000 });
  say(texts);
}
$('sayForm').onsubmit = (e) => {
  e.preventDefault();
  const text = $('sayText').value.trim();
  if (!text) return;
  $('sayText').value = ''; $('sayText').blur();
  say([text]);
};
function onSaid(m) {
  if (m.swap) $('swap').click();
  asked = m.ask || null;
  showVoice(m.note, m.ask ? { sure: true } : { stay: m.busy ? 0 : m.ok ? 3000 : 8000 });
}
$('yes').onclick = () => { if (asked) say(asked, true); };
$('no').onclick = hideVoice;
canvas.addEventListener('pointerdown', () => { if (!asked && !hears) hideVoice(); });

// ---------- the phone as the computer's microphone ----------
const inApp = window.FjarrstyrVoice, micOn = () => $('mic').getAttribute('aria-pressed') === 'true';
$('mic').hidden = $('micHelp').hidden = !inApp;
$('pin').hidden = !inApp || !inApp.pin;
$('pin').onclick = () => inApp.pin();
$('cable').onclick = () => send({ t: 'mic', get: true });
$('mic').onclick = () => {
  if (micOn()) return inApp.talk(false);
  if (!inApp.talk) return showVoice(`Mikrofonen kräver den nya mobilappen. Öppna ${location.host}/app i Chrome i mobilen och installera den.`, { stay: 12000 });
  showVoice('Kopplar på mikrofonen…', { stay: 8000 });
  if (!soundOn) setSound(true);  // to hear the answer; must happen in the tap itself
  send({ t: 'mic' });
};
function onMic(m) {
  if (m.state === 'ready') return inApp && inApp.talk && inApp.talk(true);
  if (m.state === 'live' && micOn()) showVoice(m.note || 'Mikrofonen är på. Datorn hör dig genom mobilen.', { stay: m.note ? 12000 : 4000 });
  if (m.state === 'failed') { if (micOn()) inApp.talk(false); showVoice(m.note, { stay: 12000 }); }
}
// Called by the Android app when the microphone was turned on or off, with the reason if it wasn't the user.
function onTalk(on, why) {
  $('mic').setAttribute('aria-pressed', on);
  if (why) showVoice(why, { stay: 8000 }); else if (!on) showVoice('Mikrofonen är av.', { stay: 2000 });
}

function showTongue() {
  if (inApp && inApp.language) inApp.language(tongue);
  document.querySelectorAll('[data-tongue]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.tongue === tongue));
}
document.querySelectorAll('[data-tongue]').forEach((b) => b.onclick = () => {
  tongue = b.dataset.tongue; localStorage.setItem('tongue', tongue); showTongue();
});
function onPhrases(m) {
  fill($('phrases'), m.all.map((p) => {
    const line = document.createElement('div'), text = document.createElement('div'), what = document.createElement('small');
    line.className = 'phrase';
    text.textContent = `”${p.say}”`; what.textContent = p.do.join(' → '); text.append(what);
    line.append(text,
      button('Ändra', () => { $('phraseSay').value = p.say; $('phraseDo').value = p.do.join('\n'); $('phraseDo').focus(); }),
      button('Ta bort', () => { if (confirm(`Ta bort ”${p.say}”?`)) send({ t: 'phrases', remove: p.say }); }));
    return line;
  }));
  $('phraseNote').textContent = m.saved ? 'Sparat. Tryck på Röst och prova.' : m.note || '';
  if (m.saved) $('phraseSay').value = $('phraseDo').value = '';
}
$('phraseForm').onsubmit = (e) => {
  e.preventDefault();
  if (!send({ t: 'phrases', save: { say: $('phraseSay').value, do: $('phraseDo').value } })) $('phraseNote').textContent = 'Når inte datorn. Försök igen.';
};

// ---------- files ----------
const oldApp = /; wv\)/.test(navigator.userAgent) && !/FjarrstyrApp/.test(navigator.userAgent);
let place = [];                            // folder, then the folders within it
$('oldApp').hidden = !oldApp; $('files').hidden = oldApp;
$('appAddress').textContent = `${location.host}/app`;
function sizeText(n) {
  if (n < 1e6) return `${Math.max(1, Math.round(n / 1e3))} kB`;
  return `${(n < 1e9 ? n / 1e6 : n / 1e9).toFixed(1).replace('.', ',')} ${n < 1e9 ? 'MB' : 'GB'}`;
}
function query(names) { return names.length ? `?${new URLSearchParams({ folder: names[0], path: names.slice(1).join('/') })}` : ''; }
function row(name, small, onclick) {
  const b = document.createElement('button'), n = document.createElement('span'), s = document.createElement('small');
  n.textContent = name; s.textContent = small; b.append(n, s); b.onclick = onclick;
  return b;
}
async function showFiles(next = place) {
  if (oldApp) return;
  let found;
  try {
    const res = await fetch('/api/files' + query(next));
    if (!res.ok) throw new Error();
    found = await res.json();
  } catch { $('sending').textContent = 'Det gick inte att öppna mappen.'; return; }
  place = next;
  const title = document.createElement('span');
  title.textContent = place.join(' › ') || 'Välj en mapp';
  fill($('where'), [...(place.length ? [button('Tillbaka', () => showFiles(place.slice(0, -1)))] : []), title]);
  const rows = found.folders.map((n) => row(n, '›', () => showFiles([...place, n])));
  found.files.forEach((f) => rows.push(row(f.name, sizeText(f.size), () => {
    const a = document.createElement('a');
    a.href = '/api/file' + query([...place, f.name]); a.download = f.name;
    document.body.append(a); a.click(); a.remove();
    $('sending').textContent = `Hämtar ${f.name} till mobilens mapp för hämtade filer.`;
  })));
  if (found.more) rows.push(Object.assign(document.createElement('p'), { textContent: 'Bara de 500 senaste visas.' }));
  if (!rows.length) rows.push(Object.assign(document.createElement('p'), { textContent: 'Mappen är tom.' }));
  fill($('listing'), rows);
}
$('pick').onclick = () => $('picked').click();
function upload(file, onProgress) {
  return new Promise((ok, fail) => {
    const x = new XMLHttpRequest();
    x.open('POST', '/api/upload?' + new URLSearchParams({ name: file.name }));
    x.upload.onprogress = (e) => onProgress(e.loaded / (e.total || 1));
    x.onload = () => (x.status === 200 ? ok(JSON.parse(x.responseText).name) : fail(x.status));
    x.onerror = x.onabort = () => fail(0);
    x.send(file);
  });
}
$('picked').onchange = async () => {
  const files = [...$('picked').files], say = (t) => { $('sending').textContent = t; };
  $('picked').value = '';
  if (!files.length) return;
  $('pick').disabled = true;
  let done = 0;
  try {
    for (const f of files) {
      const which = files.length > 1 ? ` (${done + 1} av ${files.length})` : '';
      await upload(f, (p) => say(`Skickar ${f.name}${which}: ${Math.floor(p * 100)} %. Låt appen vara öppen.`));
      done++;
    }
    say(files.length > 1 ? `Klart. ${done} filer ligger i Hämtade filer på datorn.` : 'Klart. Filen ligger i Hämtade filer på datorn.');
  } catch (status) {
    say(`${files[done].name} kom inte fram${status === 507 ? ', disken på datorn är nästan full' : ''}. Försök igen.`);
  }
  $('pick').disabled = false;
  if (place.length) showFiles();
};

// ---------- new versions ----------
let newVersion = false;
function onUpdate(m) {
  newVersion = m.latest > m.current && m.possible;
  $('version').textContent = m.note || (m.latest > m.current
    ? `Version ${m.latest} finns. ${m.news}${m.possible ? '' : ' Starta Fjärrstyr med Starta.bat för att kunna uppdatera härifrån.'}`
    : `Du har version ${m.current}.`);
  $('update').textContent = newVersion ? `Uppdatera till version ${m.latest}` : 'Sök efter ny version';
  $('update').classList.toggle('primary', newVersion);
  $('update').disabled = m.busy;
  document.querySelector('[data-tab=more]').textContent = newVersion ? 'Mer •' : 'Mer';
}
$('update').onclick = () => {
  if (!newVersion) { $('version').textContent = 'Söker…'; send({ t: 'update', install: false }); return; }
  if (confirm('Uppdatera Fjärrstyr på datorn? Bilden försvinner en kort stund när programmet startar om.')) send({ t: 'update', install: true });
};

// ---------- pairing ----------
$('pairForm').onsubmit = async (e) => {
  e.preventDefault();
  $('pairMsg').textContent = '';
  try {
    const res = await fetch('/api/pair', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: $('code').value }) });
    if (res.ok) { $('code').value = ''; return start(); }
    const { wait } = await res.json();
    $('pairMsg').textContent = wait
      ? `För många försök. Vänta ${wait} sekunder och använd den nya koden på datorn.`
      : 'Fel kod. Kolla den senaste koden i fönstret på datorn.';
  } catch { $('pairMsg').textContent = 'Når inte datorn. Försök igen.'; }
};

// ---------- layout ----------
function fitHeight() {
  // Leaves room for the phone's own keyboard.
  const v = window.visualViewport;
  if (v) { document.documentElement.style.setProperty('--h', v.height + 'px'); window.scrollTo(0, 0); }
  draw();
}
if (window.visualViewport) visualViewport.addEventListener('resize', fitHeight);
new ResizeObserver(draw).observe(canvas);
if (localStorage.getItem('paired')) $('app').hidden = false;  // show "Ansluter…" at once
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js');
fitHeight(); showQuality(); showTongue(); start();
