"use strict";

const el = (id) => document.getElementById(id);
const percent = (p) => `${Math.round(p * 100)}%`;
const LEVELS = { "very low": "Very low confidence", low: "Low confidence", medium: "Medium confidence", high: "High confidence" };
const SECONDS_NEEDED = 20;

// Text always goes in through textContent: names and words come from other people.
function node(tag, text, className) {
  const n = document.createElement(tag);
  n.textContent = text;
  if (className) n.className = className;
  return n;
}

function showGuess(prefix, guess, note) {
  el(prefix).textContent = guess ? guess.name : note;
  el(prefix).classList.toggle("unknown", !guess);
  el(`${prefix}-confidence`).textContent = guess
    ? [`${percent(guess.confidence)} · ${LEVELS[guess.level]}`, note].filter(Boolean).join(", ") : "";
  const meter = el(`${prefix}-meter`);
  meter.style.width = guess ? percent(guess.confidence) : "0";
  meter.parentElement.hidden = !guess;
}

function statusLine(s) {
  if (s.phase === "idle") return "No session";
  const phase = { loading: "Loading models", listening: "Listening", paused: "Paused", failed: "Stopped" }[s.phase];
  const parts = [`${phase} · ${s.participant}`];
  if (s.estimate) parts.push(`${Math.round(s.estimate.seconds)} s of speech`);
  if (s.estimate?.languages.length) parts.push(s.estimate.languages.join(", "));
  parts.push(`${s.minutes_left} min left`);
  return parts.join(" · ");
}

function emptyText(s) {
  if (s.phase === "idle") return "Type /origin start in Discord. Listening begins once the participant has agreed.";
  if (s.phase === "failed") return s.error;
  if (s.phase === "loading") return "The first start downloads several gigabytes of models and can take a while.";
  if (!s.audio_frames && s.undecryptable_frames > 50) return "Audio arrives but cannot be decrypted. See Troubleshooting in the README.";
  if (s.audio_frames === 0) return "No audio from the participant yet. Are they muted?";
  return "Collecting speech. The first estimate appears after about 20 seconds of talking.";
}

function render(s) {
  el("status").textContent = statusLine(s);
  const ready = Boolean(s.estimate?.ready);
  el("empty").hidden = ready;
  el("result").hidden = !ready;
  if (!ready) {
    el("empty-text").textContent = emptyText(s);
    el("progress").hidden = s.phase !== "listening";
    el("progress").value = Math.min(1, (s.estimate?.seconds ?? 0) / SECONDS_NEEDED);
    return;
  }
  const e = s.estimate;
  showGuess("country", e.country, "");
  showGuess("region", e.region, e.region_note);

  el("evidence").replaceChildren(...e.evidence.map((item) => {
    const li = node("li", "", item.supports_estimate ? "" : "against");
    li.append(node("span", item.kind, "kind"), node("span", item.text, "text"),
      node("span", `${item.supports_estimate ? "Fits" : "Points elsewhere"}: ${item.points_to}`, "points"));
    return li;
  }));
  el("alternatives").replaceChildren(...(e.alternatives.length
    ? e.alternatives.map((a) => {
        const li = node("li", "");
        li.append(node("span", a.name), node("span", percent(a.confidence), "number"));
        return li;
      })
    : [node("li", "None above 3%")]));
  const notes = [...e.notes];
  if (s.windows_dropped) notes.push(`This computer cannot keep up: ${s.windows_dropped} stretches of speech were skipped. Try a smaller WHISPER_MODEL.`);
  el("notes").replaceChildren(...notes.map((n) => node("p", n)));
}

async function poll() {
  try {
    const response = await fetch("/api/state");
    if (!response.ok) throw new Error(response.statusText);
    render(await response.json());
  } catch {
    // Do not leave a result on screen that may since have been erased.
    render({ phase: "idle" });
    el("status").textContent = "The app is not running";
  }
  setTimeout(poll, 2000);
}
poll();
