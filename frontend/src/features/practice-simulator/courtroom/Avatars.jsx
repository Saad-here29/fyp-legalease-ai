// Original, simple illustrated people for the courtroom scene. Flat shapes only; none of
// them depicts a real person or a known character. Each is drawn in a 120 x 120 box and
// takes `speaking` (the mouth moves) and `tone` (skin colour).

const SKIN = { a: "#E3B88F", b: "#C78F66", c: "#9A6A4A", d: "#7A4E36" };
const HAIR = "#2A2421";

function Base({ tone = "a", robe, children, speaking, label, hair = true, bun = false }) {
  const skin = SKIN[tone] || SKIN.a;
  return (
    <svg viewBox="0 0 120 120" role="img" aria-label={label} className={`court-avatar ${speaking ? "is-speaking" : ""}`}>
      {/* shoulders and body */}
      <path d="M8 120 C8 92 34 82 60 82 C86 82 112 92 112 120 Z" fill={robe} />
      {/* neck */}
      <rect x="52" y="68" width="16" height="18" rx="6" fill={skin} />
      {/* head */}
      <ellipse cx="60" cy="48" rx="22" ry="26" fill={skin} />
      {hair && <path d="M37 46 C36 22 52 16 62 17 C80 18 86 32 83 47 C78 36 70 30 60 30 C50 30 42 36 37 46 Z" fill={HAIR} />}
      {bun && <circle cx="60" cy="14" r="8" fill={HAIR} />}
      {/* face */}
      <circle cx="51" cy="50" r="2.4" fill="#2A2421" />
      <circle cx="69" cy="50" r="2.4" fill="#2A2421" />
      <path d="M57 58 Q60 60 63 58" stroke="#8A4B3A" strokeWidth="1.6" fill="none" strokeLinecap="round" opacity="0.5" />
      <ellipse className="court-mouth" cx="60" cy="63" rx="5.5" ry="2.4" fill="#7A2E24" />
      {children}
    </svg>
  );
}

// Judge: black robe, white collar bands, and a plain wig-free look.
export function JudgeAvatar({ speaking, tone = "b", female = true }) {
  return (
    <Base tone={tone} robe="#14201A" speaking={speaking} label="Judge" bun={female}>
      <path d="M44 84 L60 104 L76 84 Z" fill="#F4EFE4" />
      <path d="M57 92 H63 V112 H57 Z" fill="#14201A" />
      <path d="M40 90 Q60 100 80 90" stroke="#9E2B1D" strokeWidth="3" fill="none" opacity="0.8" />
    </Base>
  );
}

// Court reader: glasses, a folder of papers, a grey cardigan.
export function ReaderAvatar({ speaking, tone = "c" }) {
  return (
    <Base tone={tone} robe="#5C6B66" speaking={speaking} label="Court reader">
      <circle cx="51" cy="50" r="7" fill="none" stroke="#14201A" strokeWidth="1.6" />
      <circle cx="69" cy="50" r="7" fill="none" stroke="#14201A" strokeWidth="1.6" />
      <path d="M58 50 H62" stroke="#14201A" strokeWidth="1.6" />
      <rect x="64" y="92" width="34" height="24" rx="2" fill="#FBF8F2" stroke="#D9D0BD" />
      <path d="M70 99 H92 M70 105 H88" stroke="#45504A" strokeWidth="1.5" />
    </Base>
  );
}

// Counsel: dark suit, white shirt and a tie. `side` sets the tie colour (ours is green, theirs red).
export function CounselAvatar({ speaking, tone = "a", side = "ours", female = false, label = "Counsel" }) {
  const tie = side === "ours" ? "#17553A" : "#9E2B1D";
  return (
    <Base tone={tone} robe="#1F2B27" speaking={speaking} label={label} bun={female}>
      <path d="M46 84 L60 100 L74 84 Z" fill="#FBF8F2" />
      <path d="M57 90 L60 96 L63 90 Z" fill={tie} />
      <path d="M58 94 L60 112 L62 94 Z" fill={tie} />
      <path d="M40 84 L52 120 M80 84 L68 120" stroke="#0F1815" strokeWidth="2" />
    </Base>
  );
}

// Client: everyday clothes with a dupatta (shown over the hair) or a plain shirt.
export function ClientAvatar({ speaking, tone = "b", dupatta = true, label = "Client" }) {
  return (
    <Base tone={tone} robe="#B07A4E" speaking={speaking} label={label} hair={!dupatta}>
      {dupatta && (
        <path d="M34 50 C32 24 50 14 62 15 C82 16 90 34 86 52 C84 62 82 76 84 86 L74 82 C78 70 78 60 80 50 C80 36 72 28 60 28 C50 28 42 36 42 50 C42 62 42 72 46 82 L36 86 C36 74 36 62 34 50 Z" fill="#5E7F73" />
      )}
      <path d="M48 84 Q60 94 72 84" stroke="#F4EFE4" strokeWidth="3" fill="none" opacity="0.7" />
    </Base>
  );
}

// Witness: plain light shirt, a little older.
export function WitnessAvatar({ speaking, tone = "c", female = false, label = "Witness" }) {
  return (
    <Base tone={tone} robe="#7C8F86" speaking={speaking} label={label} bun={female}>
      <path d="M44 84 Q60 96 76 84" stroke="#F4EFE4" strokeWidth="3" fill="none" opacity="0.8" />
      <path d="M44 38 Q60 30 76 38" stroke="#C9C2B4" strokeWidth="3" fill="none" />
    </Base>
  );
}
