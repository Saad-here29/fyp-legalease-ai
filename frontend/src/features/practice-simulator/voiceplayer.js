import client from "@/api/client";
import { ENDPOINTS } from "@/api/endpoints";

// Server voices: POST /simulator/tts returns an mp3 for one line (edge-tts on the server, cached there).
// Lines are fetched ahead of time and played one after another, never overlapping.
// The caller lights the speaking seat for exactly as long as the audio plays.

const blobs = new Map(); // "lang|role|gender|text" -> Promise<Blob>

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

export function stopAudio() {
  if (current) {
    const c = current;
    current = null;
    c.audio.pause();
    URL.revokeObjectURL(c.url);
    c.finish("stopped");
  }
}

/** Play one line. Resolves { ok, reason, seconds }: reason is "ended", "stopped", "blocked" or "error". */
export async function playLine(line, { onStart } = {}) {
  stopAudio();
  let blob;
  try {
    blob = await fetchLine(line);
  } catch (e) {
    return { ok: false, reason: "fetch", detail: e?.response?.status || 0 };
  }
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
