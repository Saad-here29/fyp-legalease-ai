// A subtle gavel sound, made with the Web Audio API (no audio file): a short filtered
// noise burst for the strike and a quiet low thump for the wood. It plays only after a
// user gesture (the page opens from a click, so the browser allows it) and at a low volume.

let ctx = null;

const audio = () => {
  if (typeof window === "undefined") return null;
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return null;
  if (!ctx) ctx = new AC();
  if (ctx.state === "suspended") ctx.resume().catch(() => {});
  return ctx;
};

// Returns true if a sound was started.
export function playGavel(volume = 0.16) {
  const ac = audio();
  if (!ac) return false;
  const now = ac.currentTime;
  const master = ac.createGain();
  master.gain.value = volume;
  master.connect(ac.destination);

  // the strike: 60 ms of noise through a band-pass filter
  const length = Math.floor(ac.sampleRate * 0.06);
  const buffer = ac.createBuffer(1, length, ac.sampleRate);
  const data = buffer.getChannelData(0);
  for (let i = 0; i < length; i += 1) data[i] = (Math.random() * 2 - 1) * (1 - i / length);
  const noise = ac.createBufferSource();
  noise.buffer = buffer;
  const band = ac.createBiquadFilter();
  band.type = "bandpass";
  band.frequency.value = 1800;
  const strike = ac.createGain();
  strike.gain.setValueAtTime(1, now);
  strike.gain.exponentialRampToValueAtTime(0.001, now + 0.06);
  noise.connect(band).connect(strike).connect(master);
  noise.start(now);

  // the wood: a short low tone that falls in pitch
  const osc = ac.createOscillator();
  osc.type = "sine";
  osc.frequency.setValueAtTime(190, now);
  osc.frequency.exponentialRampToValueAtTime(70, now + 0.14);
  const body = ac.createGain();
  body.gain.setValueAtTime(0.7, now);
  body.gain.exponentialRampToValueAtTime(0.001, now + 0.16);
  osc.connect(body).connect(master);
  osc.start(now);
  osc.stop(now + 0.18);
  return true;
}

// Words that mean a judge is giving an order or a ruling (English and Urdu). A plain
// question does not ring the gavel.
const ORDER_EN = /\b(order(?:ed|s)?|direct(?:ed|s)?|produce|submit|file|proceed|adjourn(?:ed)?|granted|dismissed|sustained|overruled|silence|noted)\b/i;
const ORDER_UR = /(حکم|پیش کریں|جمع کرائیں|خاموش|برخاست|منظور|مسترد)/;

export const isOrder = (text) => ORDER_EN.test(text || "") || ORDER_UR.test(text || "");
