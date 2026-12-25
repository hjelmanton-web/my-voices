// Runs in a browser on the computer: captures the screen and sends it to the phones.
'use strict';
const key = location.hash.slice(1);
const ws = new WebSocket(`ws://${location.host}/share?key=${encodeURIComponent(key)}`);
const send = (m) => { if (ws.readyState === 1) ws.send(JSON.stringify(m)); };
const phones = new Map();
let track = null;

ws.onopen = async () => {
  try {
    const stream = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: 60, cursor: 'never', displaySurface: 'monitor' }, monitorTypeSurfaces: 'include',
    });
    track = stream.getVideoTracks()[0];
    const set = track.getSettings();
    if (set.displaySurface !== 'monitor') throw new Error('fel sorts fönster valdes');
    // Even movement matters more than the last bit of sharpness.
    track.contentHint = 'motion';
    track.onended = () => ws.close();
    const video = document.createElement('video');
    video.muted = true; video.srcObject = stream;
    await video.play();
    send({ t: 'ready', cursor: set.cursor !== 'never', thumb: thumb(video) });
    for (let i = 0; i < 4; i++) {  // the server compares these with the screen
      await new Promise((r) => setTimeout(r, 300));
      send({ t: 'thumb', thumb: thumb(video) });
    }
    video.srcObject = null;
  } catch (e) { send({ t: 'failed', failed: `${e.name}: ${e.message}` }); }
};
function thumb(video) {
  // Halve step by step, so that every pixel counts.
  let from = video, w = video.videoWidth, h = video.videoHeight;
  while (w > 64) {
    const c = document.createElement('canvas');
    c.width = w = Math.ceil(w / 2); c.height = h = Math.ceil(h / 2);
    c.getContext('2d').drawImage(from, 0, 0, w, h);
    from = c;
  }
  const c = document.createElement('canvas');
  c.width = 32; c.height = 18;
  const x = c.getContext('2d');
  x.drawImage(from, 0, 0, 32, 18);
  const d = x.getImageData(0, 0, 32, 18).data, out = [];
  for (let i = 0; i < d.length; i += 4) out.push(Math.round(d[i] * 0.299 + d[i + 1] * 0.587 + d[i + 2] * 0.114));
  return out;
}
ws.onclose = () => {
  // Never go on sharing without the program.
  if (track) track.stop();
  phones.forEach((p) => p.pc.close());
  window.close();
};
ws.onmessage = async (e) => {
  const m = JSON.parse(e.data), p = phones.get(m.id);
  try {
    if (m.t === 'join') await join(m);
    if (!p) return;
    if (m.t === 'leave') { p.pc.close(); phones.delete(m.id); }
    if (m.t === 'params') { p.params = m; await tune(p); }
    if (m.t === 'answer') {
      await p.pc.setRemoteDescription({ type: 'answer', sdp: startFast(m.sdp, p.params.rate) });
      p.answered = true;
      for (const c of p.early.splice(0)) await p.pc.addIceCandidate(c);
      await tune(p);
    }
    if (m.t === 'candidate') {
      const c = { candidate: m.line, sdpMid: m.mid };
      if (p.answered) await p.pc.addIceCandidate(c); else p.early.push(c);
    }
  } catch (err) { console.error(err); }
};
async function join(m) {
  const pc = new RTCPeerConnection({ iceServers: [], bundlePolicy: 'max-bundle' });
  const p = { pc, params: m, early: [], answered: false, last: null };
  phones.set(m.id, p);
  pc.onicecandidate = (e) => { if (e.candidate && e.candidate.candidate) send({ t: 'candidate', id: m.id, line: e.candidate.candidate, mid: e.candidate.sdpMid }); };
  const t = pc.addTransceiver(track, { direction: 'sendonly' });
  p.sender = t.sender;
  // H.264 first: phones and graphics cards have special hardware for it.
  const all = RTCRtpSender.getCapabilities('video').codecs, h264 = (c) => /h264/i.test(c.mimeType);
  t.setCodecPreferences([...all.filter(h264), ...all.filter((c) => !h264(c))]);
  const offer = await pc.createOffer();
  await pc.setLocalDescription(offer);
  send({ t: 'offer', id: m.id, sdp: offer.sdp });
}
function startFast(sdp, rate) {
  // Without this, the first ten seconds or more are tiny and blurry while the speed is worked out.
  return sdp.replace(/^(a=fmtp:\d+ (?!apt=).*)$/gm, `$1;x-google-start-bitrate=${Math.round(rate * 0.6 / 1000)}`);
}
async function tune(p) {
  const s = p.sender.getParameters(), e = s.encodings && s.encodings[0];
  if (!e) return;
  e.maxBitrate = p.params.rate;
  e.maxFramerate = p.params.fps;
  e.scaleResolutionDownBy = Math.max(1, track.getSettings().width / p.params.width);
  s.degradationPreference = 'maintain-framerate';
  await p.sender.setParameters(s);
}
setInterval(() => phones.forEach(async (p, id) => {
  let out = null, seen = null;
  (await p.sender.getStats()).forEach((s) => {
    if (s.type === 'outbound-rtp') out = s;
    if (s.type === 'media-source') seen = Math.round(s.framesPerSecond || 0);  // pictures the browser gets of the screen
  });
  if (out) {
    send({ t: 'sending', id, fps: Math.round(out.framesPerSecond || 0), limit: out.qualityLimitationReason || 'none', seen,
      card: out.powerEfficientEncoder });
  }
}), 2000);
