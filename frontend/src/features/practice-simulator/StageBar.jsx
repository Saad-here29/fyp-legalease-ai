import { useState } from "react";
import { Check, ChevronRight, Loader2 } from "lucide-react";

// The six stages of a hearing, with the buttons that move it on. Forward only: the server refuses to go back.
// Case called and the opposing opening are scripted and already done when the user first answers.

const SHORT = { called: "Called", opposing_opening: "Opening", my_response: "Response", witnesses: "Witnesses", final_arguments: "Final", order: "Order" };
const ORDER = ["called", "opposing_opening", "my_response", "witnesses", "final_arguments", "order"];

export default function StageBar({ hearing, pending, disabled, onAdvance, onEnd, ending }) {
  const [pick, setPick] = useState("");
  const idx = ORDER.indexOf(hearing.stage);
  const witnesses = hearing.cast.witnesses;
  const current = pick || (hearing.stage === "witnesses" ? "" : witnesses[0]?.id || "");
  const over = hearing.stage === "order";
  const chosen = witnesses.find((w) => w.id === current);

  return (
    <section aria-label="Stages of the hearing" className="rounded-ds border border-ds-rule px-3 py-2" data-testid="stagebar">
      <ol className="flex flex-wrap items-center gap-x-0.5 gap-y-1" data-testid="stages">
        {hearing.stages.map((s, n) => {
          const done = n < idx;
          const now = s.id === hearing.stage;
          return (
            <li key={s.id} className="flex items-center gap-1" aria-current={now ? "step" : undefined} data-stage={s.id} data-state={now ? "now" : done ? "done" : "next"}>
              <span title={s.label} className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[13px] ${now ? "bg-ds-ink text-white font-semibold" : done ? "bg-ds-sheet text-ds-text" : "text-ds-text-2"}`}>
                {done && <Check className="h-3.5 w-3.5" aria-hidden="true" />}
                {SHORT[s.id] || s.label}
                {now && s.id === "witnesses" && hearing.witness_id
                  ? `: ${witnesses.find((w) => w.id === hearing.witness_id)?.name || ""}`
                  : ""}
              </span>
              {n < hearing.stages.length - 1 && <ChevronRight className="h-4 w-4 text-ds-text-2" aria-hidden="true" />}
            </li>
          );
        })}
      </ol>

      <div className="mt-2 flex flex-wrap items-center gap-2">
        {over ? (
          <>
            <p className="ds-body font-semibold text-[15px]">The judge has announced the order. The hearing is over.</p>
            <button onClick={onEnd} disabled={ending} className="ds-btn-primary" data-testid="end-after-order" type="button">
              {ending && <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />} End and get feedback
            </button>
          </>
        ) : (
          <>
            <label className="min-w-[170px] flex-1 max-w-[260px]">
              <span className="sr-only">Call a witness</span>
              <select className="ds-input !min-h-[36px] !py-1" value={current} onChange={(e) => setPick(e.target.value)} aria-label="Witness" data-testid="witness-select">
                {hearing.stage === "witnesses" && <option value="">Choose another witness…</option>}
                {witnesses.map((w) => (
                  <option key={w.id} value={w.id} disabled={w.id === hearing.witness_id && hearing.stage === "witnesses"}>
                    {w.name}, {w.relation} ({w.kind})
                  </option>
                ))}
              </select>
            </label>
            <button
              onClick={() => { onAdvance("witnesses", current); setPick(""); }}
              disabled={disabled || pending || !chosen || idx > 3 || (hearing.stage === "witnesses" && current === hearing.witness_id)}
              className="ds-btn-secondary !min-h-[36px] !px-3" data-testid="call-witness" type="button"
            >
              Call witness
            </button>
            <button
              onClick={() => onAdvance("final_arguments")}
              disabled={disabled || pending || idx >= 4}
              className="ds-btn-secondary !min-h-[36px] !px-3" data-testid="to-final" type="button"
            >
              Final arguments
            </button>
            <button
              onClick={() => onAdvance("order")}
              disabled={disabled || pending}
              className="ds-btn-secondary !min-h-[36px] !px-3" data-testid="to-order" type="button"
            >
              {pending && <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />} Judge&apos;s order
            </button>
          </>
        )}
      </div>
    </section>
  );
}
