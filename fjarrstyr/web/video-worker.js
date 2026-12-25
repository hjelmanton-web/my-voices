// Decodes H.264 outside the page's own thread, so that touches stay quick.
'use strict';
importScripts('tinyh264.js');
const PICTURE_READY = 1, SIZE = 1024 * 1024;
const waiting = [];
let decode = null;
Module().then((m) => {
  const storage = m._h264bsdAlloc(), input = m._malloc(SIZE);
  const out = m._malloc(4), w = m._malloc(4), h = m._malloc(4);
  m._h264bsdInit(storage, 0);
  decode = (data) => {
    const bytes = new Uint8Array(data);
    if (bytes.length > SIZE) return postMessage({ failed: true });
    m.HEAPU8.set(bytes, input);
    const result = m._h264bsdDecode(storage, input, bytes.length, out, w, h);
    if (result !== PICTURE_READY) return postMessage({ failed: true });
    const width = m.getValue(w, 'i32'), height = m.getValue(h, 'i32'), at = m.getValue(out, 'i8*');
    const picture = m.HEAPU8.slice(at, at + width * height * 3 / 2);
    postMessage({ width, height, picture }, [picture.buffer]);
  };
  waiting.splice(0).forEach(decode);
}).catch(() => postMessage({ failed: true }));
onmessage = (e) => { if (decode) decode(e.data); else waiting.push(e.data); };
