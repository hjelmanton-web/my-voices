// Card reader (beta): runs a small YOLOv8 model (cards.onnx, MIT, from huggingface.co/mustafakemal0146/playing-cards-yolov8)
// in the browser with onnxruntime-web. The model finds card corners (rank + suit) and names them like "AS", "10H".
const CardReader = (() => {
  const ORT = 'https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/';
  const NAMES = ['10C','10D','10H','10S','2C','2D','2H','2S','3C','3D','3H','3S','4C','4D','4H','4S','5C','5D','5H','5S',
    '6C','6D','6H','6S','7C','7D','7H','7S','8C','8D','8H','8S','9C','9D','9H','9S','AC','AD','AH','AS',
    'JC','JD','JH','JS','KC','KD','KH','KS','QC','QD','QH','QS'];
  const RANK = { '2': 0, '3': 1, '4': 2, '5': 3, '6': 4, '7': 5, '8': 6, '9': 7, '10': 8, J: 9, Q: 10, K: 11, A: 12 };
  const SUIT = { S: 0, H: 1, D: 2, C: 3 };
  const toCard = n => RANK[n.slice(0, -1)] * 4 + SUIT[n.slice(-1)];   // same numbering as odds.js

  let session = null;
  function loadScript(src) {
    return new Promise((res, rej) => { const s = document.createElement('script'); s.src = src; s.onload = res; s.onerror = rej; document.head.appendChild(s); });
  }
  async function init(progress) {
    if (session) return session;
    progress('Laddar kortigenkänning (första gången, ca 12 MB)…');
    if (!window.ort) await loadScript(ORT + 'ort.min.js');
    ort.env.wasm.wasmPaths = ORT; ort.env.wasm.numThreads = 1;
    const res = await fetch('cards.onnx');
    if (!res.ok) throw new Error('model');
    const total = +res.headers.get('content-length') || 12305889, reader = res.body.getReader(), parts = [];
    let got = 0;
    for (;;) { const { done, value } = await reader.read(); if (done) break; parts.push(value); got += value.length; progress(`Laddar kortigenkänning… ${Math.min(100, Math.round(got / total * 100))} %`); }
    const buf = new Uint8Array(got); let o = 0; for (const p of parts) { buf.set(p, o); o += p.length; }
    session = await ort.InferenceSession.create(buf, { executionProviders: ['wasm'] });
    return session;
  }

  // Returns [{card, name, conf}] unique cards, best first.
  async function read(bitmap, progress) {
    const s = await init(progress);
    progress('Letar efter kort…');
    const S = 640, sc = S / Math.max(bitmap.width, bitmap.height);
    const cv = document.createElement('canvas'); cv.width = cv.height = S;
    const ctx = cv.getContext('2d'); ctx.fillStyle = 'rgb(114,114,114)'; ctx.fillRect(0, 0, S, S);
    ctx.drawImage(bitmap, 0, 0, Math.round(bitmap.width * sc), Math.round(bitmap.height * sc));
    const px = ctx.getImageData(0, 0, S, S).data, input = new Float32Array(3 * S * S);
    for (let i = 0; i < S * S; i++) { input[i] = px[i * 4] / 255; input[S * S + i] = px[i * 4 + 1] / 255; input[2 * S * S + i] = px[i * 4 + 2] / 255; }
    const out = await s.run({ [s.inputNames[0]]: new ort.Tensor('float32', input, [1, 3, S, S]) });
    const d = out[s.outputNames[0]].data, N = 8400, C = NAMES.length;
    const best = new Map();
    for (let i = 0; i < N; i++) {
      let bc = 0, bk = -1;
      for (let k = 0; k < C; k++) { const v = d[(4 + k) * N + i]; if (v > bc) { bc = v; bk = k; } }
      if (bc < 0.35) continue;
      const n = NAMES[bk];
      if (!best.has(n) || best.get(n) < bc) best.set(n, bc);
    }
    return [...best.entries()].sort((a, b) => b[1] - a[1]).map(([name, conf]) => ({ name, conf, card: toCard(name) }));
  }
  return { read };
})();
