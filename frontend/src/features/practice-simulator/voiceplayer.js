// Plays server-generated voices for simulator lines, fetching and playing the audio sentence by sentence.
import client from "@/api/client";
import { ENDPOINTS } from "@/api/endpoints";

// Server voices: POST /simulator/tts returns an mp3 for one line (edge-tts on the server, cached there).
// A line is split into sentences; each sentence is fetched as soon as it's known (in the background,
// all at once) and played as soon as its own audio is ready, so the opening words of a long reply are
// heard without waiting for the whole paragraph to synthesize.
// The caller lights the speaking seat for exactly as long as the audio plays.

const blobs = new Map(); // "lang|role|gender|text" -> Promise<Blob>

// Mirrors the backend's own sentence split (app/simulator/service.py's _SENTENCE_END): also splits on
// the Urdu full stop (۔) and question mark (؟).
const SENTENCE_END = /(?<=[.!?۔؟])\s+/;

export function splitSentences(text) {
  const parts = (text || "")
    .split(SENTENCE_END)
    .map((s) => s.trim())
    .filter(Boolean);
  return parts.length ? parts : [text];
}

const keyOf = (l) => `${l.language}|${l.role}|${l.gender}|${l.text}`;

export function fetchLine(line) {
  const key = keyOf(line);
  if (!blobs.has(key)) {
    const p = client
      .post(
        ENDPOINTS.simulator.tts,
        { text: line.text, language: line.language, role: line.role, gender: line.gender },
        { responseType: "blob", timeout: 70_000 }
      )
      .then((r) => r.data);
    p.catch(() => blobs.delete(key)); // a failed fetch is retried next time
    blobs.set(key, p);
  }
  return blobs.get(key);
}

let current = null; // { audio, url, finish }
let playToken = 0; // bumped on every stop, so a playLine() loop mid-sentence notices and gives up

export function stopAudio() {
  playToken += 1;
  if (current) {
    const c = current;
    current = null;
    c.audio.pause();
    URL.revokeObjectURL(c.url);
    c.finish("stopped");
  }
}

function playBlob(blob, { onStart } = {}) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    let done = false;
    const finish = (reason) => {
      if (done) return;
      done = true;
      if (current && current.audio === audio) current = null;
      URL.revokeObjectURL(url);
      resolve({ ok: reason === "ended" || reason === "stopped", reason, seconds: audio.duration || 0 });
    };
    current = { audio, url, finish };
    audio.onended = () => finish("ended");
    audio.onerror = () => finish("error");
    audio.play().then(
      () => onStart?.(),
      (e) => finish(e?.name === "NotAllowedError" ? "blocked" : "error")
    );
  });
}

/** Play one line, sentence by sentence. Every sentence's fetch starts immediately, in the background,
 * so only the first sentence's synthesis time sits on the critical path before sound starts.
 * Resolves { ok, reason, seconds }: reason is "ended", "stopped", "blocked", "error" or "fetch". */
export async function playLine(line, { onStart } = {}) {
  stopAudio();
  const myToken = ++playToken;
  const sentences = splitSentences(line.text);
  const pending = sentences.map((text) => fetchLine({ ...line, text }));
  let seconds = 0;
  for (let i = 0; i < pending.length; i++) {
    if (myToken !== playToken) return { ok: false, reason: "stopped", seconds };
    let blob;
    try {
      blob = await pending[i];
    } catch (e) {
      return { ok: false, reason: "fetch", detail: e?.response?.status || 0 };
    }
    if (myToken !== playToken) return { ok: false, reason: "stopped", seconds };
    const res = await playBlob(blob, i === 0 ? { onStart } : {});
    seconds += res.seconds || 0;
    if (res.reason !== "ended") return { ...res, seconds };
  }
  return { ok: true, reason: "ended", seconds };
}
