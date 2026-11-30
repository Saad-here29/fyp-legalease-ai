import { Maximize2, Minimize2 } from "lucide-react";
import { isUrdu } from "../meta";
import { Mixed } from "../bidi";
import { ClientAvatar, CounselAvatar, JudgeAvatar, ReaderAvatar, WitnessAvatar } from "./Avatars";
import { buildSeats } from "./seats";
import "../urdu.css";
import "./courtroom.css";

// Two rooms. A HEARING is the courtroom: the judge on a raised bench with the court reader beside
// it, the user's counsel table (with their client) on the left, the other side's table on the right,
// the witness box in the middle. A CLIENT INTERVIEW is in chambers: you and the client at one table,
// no bench, no opposing counsel, no gavel. In both, whoever speaks is lit with a sound wave and what
// they say is a subtitle (right to left, in Nastaliq, when it is Urdu).
//
// `stage` says who is speaking now: { seat, label, text }. `thinkingSeat` is the seat about to answer.
// Seats: judge, reader, userCounsel, userClient, opposing, opposingClient, witness.

function Gavel({ strike }) {
  return (
    <svg key={strike} viewBox="0 0 60 28" className={`court-gavel ${strike ? "is-striking" : ""}`} aria-hidden="true">
      <rect x="2" y="12" width="40" height="5" rx="2" fill="#c9a27a" />
      <rect x="34" y="3" width="22" height="16" rx="3" fill="#e0bb90" stroke="#8a6446" strokeWidth="1.5" />
    </svg>
  );
}

function Seat({ id, spec, stage, thinkingSeat, children }) {
  if (spec.show === false) return null;
  const preparing = Boolean(stage?.preparing) && stage?.seat === id;   // the audio is being prepared: not lit yet
  const active = stage?.seat === id && !stage?.preparing;
  const cls = [
    "court-seat",
    id === "judge" ? "is-judge" : "",
    spec.small ? "is-small" : "",
    spec.large ? "is-large" : "",
    spec.dim ? "is-dim" : "",
    spec.empty ? "is-empty" : "",
    active ? "is-active" : "",
    thinkingSeat === id || preparing ? "is-thinking" : "",
  ].join(" ");
  return (
    <div className={cls} data-seat={id} data-active={active ? "true" : "false"}>
      <span className="court-think" aria-hidden="true"><i /><i /><i /></span>
      <div className="court-figure">{children(active)}</div>
      <span className="court-wave" aria-hidden="true"><i /><i /><i /><i /><i /></span>
      <div className="court-plate" title={spec.plate.filter(Boolean).join(" · ")}>
        {spec.plate[0]}
        {spec.plate[1] && <small>{spec.plate[1]}</small>}
      </div>
    </div>
  );
}

// The strip above the room: its name on the left, the clock and full screen on the right. It is part of
// the layout (not laid over the picture), so it can never overlap the bench or a seat.
function Head({ label, clock, fullscreen, onFullscreen }) {
  return (
    <div className="court-head">
      <span className="court-label">{label}</span>
      <div className="court-toolbar">
        {clock && <span className={`court-chip ${clock.warn ? "is-warn" : ""}`}>{clock.label}: {clock.value}</span>}
        <span className="court-chip">
          <button type="button" onClick={onFullscreen} className="inline-flex items-center gap-1" aria-pressed={fullscreen}>
            {fullscreen ? <Minimize2 className="h-3.5 w-3.5" aria-hidden="true" /> : <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />}
            {fullscreen ? "Exit full screen" : "Full screen"}
          </button>
        </span>
      </div>
    </div>
  );
}

function Subtitle({ stage, idleText }) {
  const rtl = isUrdu(stage?.text);
  return (
    <div className="court-subtitle" aria-live="polite">
      {stage?.preparing ? (
        <>
          <span className="court-who">{stage.label}</span>
          <span className="court-idle" data-testid="speaking-soon">is speaking…</span>
        </>
      ) : stage?.text ? (
        <>
          <span className="court-who">{stage.label}</span>
          <span className={rtl ? "ds-urdu" : ""} dir={rtl ? "rtl" : undefined} lang={rtl ? "ur" : undefined}><Mixed text={stage.text} /></span>
        </>
      ) : (
        <span className="court-idle">{idleText}</span>
      )}
    </div>
  );
}

export default function CourtroomScene({
  scenario, hotseat, participants, hearing, stage, thinkingSeat, gavelKey, clock, fullscreen, onFullscreen, idleText, rootRef,
}) {
  const seats = buildSeats(scenario, hotseat, participants, hearing);
  const cast = hearing?.cast;
  const female = scenario.ai_gender === "f";
  const oppFemale = cast ? cast.opposing_counsel.gender === "f" : scenario.opposing_gender === "f";
  const boxWitness = hearing?.stage === "witnesses" ? cast.witnesses.find((w) => w.id === hearing.witness_id) : null;
  const head = { clock, fullscreen, onFullscreen };

  if (scenario.mode === "client_interview") {
    // Chambers: a desk, you on one side and the client on the other. Nobody else is in the room.
    return (
      <div ref={rootRef} className="court-scene is-chambers" role="group" aria-label="Chambers">
        <Head label="Interview in chambers" {...head} />
        <div className="court-chambers">
          <span className="court-window" aria-hidden="true" />
          <span className="court-shelf" aria-hidden="true" />
          <div className="court-desk">
            <Seat id="userCounsel" spec={{ ...seats.userCounsel, large: true }} stage={stage} thinkingSeat={thinkingSeat}>
              {(on) => <CounselAvatar speaking={on} side="ours" tone="a" label="You, the lawyer" />}
            </Seat>
            <Seat id="userClient" spec={{ ...seats.userClient, small: false, large: true }} stage={stage} thinkingSeat={thinkingSeat}>
              {(on) => <ClientAvatar speaking={on} tone="b" dupatta={scenario.ai_gender !== "m"} label="Client" />}
            </Seat>
          </div>
        </div>
        <Subtitle stage={stage} idleText={idleText} />
      </div>
    );
  }

  return (
    <div ref={rootRef} className="court-scene" role="group" aria-label="The courtroom">
      <Head label={hearing ? `${hearing.court} · ${hearing.case_no}` : "Family court"} {...head} />
      <div className="court-grid">
        <div className="court-bench">
          <Seat id="judge" spec={seats.judge} stage={stage} thinkingSeat={thinkingSeat}>
            {(on) => <JudgeAvatar speaking={on} female={female} tone="b" />}
          </Seat>
          <Seat id="reader" spec={seats.reader} stage={stage} thinkingSeat={thinkingSeat}>
            {(on) => <ReaderAvatar speaking={on} />}
          </Seat>
          <Gavel strike={gavelKey} />
        </div>

        <div className="court-table" aria-label="Your counsel table">
          <Seat id="userCounsel" spec={seats.userCounsel} stage={stage} thinkingSeat={thinkingSeat}>
            {(on) => <CounselAvatar speaking={on} side="ours" tone="a" label="Your counsel" />}
          </Seat>
          <Seat id="userClient" spec={seats.userClient} stage={stage} thinkingSeat={thinkingSeat}>
            {(on) => <ClientAvatar speaking={on} tone="b" dupatta={cast ? cast.my_client.gender === "f" : true} label="Your client" />}
          </Seat>
        </div>

        <div className="court-box" aria-label="Witness box">
          <Seat id="witness" spec={seats.witness} stage={stage} thinkingSeat={thinkingSeat}>
            {(on) => (
              <WitnessAvatar speaking={on} tone="c"
                female={cast ? boxWitness?.gender === "f" : female && scenario.mode === "cross_examination"} />
            )}
          </Seat>
        </div>

        <div className="court-table" aria-label="Opposing counsel table">
          <Seat id="opposing" spec={seats.opposing} stage={stage} thinkingSeat={thinkingSeat}>
            {(on) => <CounselAvatar speaking={on} side="theirs" tone="c" female={oppFemale} label="Opposing counsel" />}
          </Seat>
          <Seat id="opposingClient" spec={seats.opposingClient} stage={stage} thinkingSeat={thinkingSeat}>
            {(on) => <ClientAvatar speaking={on} tone="a" dupatta={cast ? cast.opposing_party.gender === "f" : false} label="Opposing party" />}
          </Seat>
        </div>
      </div>
      <Subtitle stage={stage} idleText={idleText} />
    </div>
  );
}
