import { useEffect, useRef, useState } from "react";
import { Bell, BellOff, MonitorUp, Settings, Volume2, VolumeX } from "lucide-react";

// A small Settings menu: Gavel, Voice, the kind of microphone input, and Projector view.
// It closes on Escape and on a click outside it.

export default function SettingsMenu({ soundOn, onSound, voiceOn, voiceAvailable, onVoice, speechPath, onSpeechPath, projector, onProjector }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => ref.current && !ref.current.contains(e.target) && setOpen(false);
    const onKey = (e) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const Row = ({ icon, label, on, onClick, disabled, testid }) => (
    <button type="button" role="menuitemcheckbox" aria-checked={on} onClick={onClick} disabled={disabled} data-testid={testid}
      className="flex w-full items-center justify-between gap-6 rounded-ds-sm px-3 py-2 text-left hover:bg-ds-sheet disabled:opacity-50">
      <span className="flex items-center gap-2">{icon}{label}</span>
      <span className={`ds-meta font-semibold ${on ? "text-ds-ink" : ""}`}>{on ? "On" : "Off"}</span>
    </button>
  );

  return (
    <div className="relative" ref={ref}>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-haspopup="menu" aria-expanded={open} data-testid="settings"
        className="ds-btn-secondary !min-h-[36px] !px-3">
        <Settings className="h-4 w-4" aria-hidden="true" /> Settings
      </button>
      {open && (
        <div role="menu" aria-label="Settings" data-testid="settings-menu"
          className="absolute right-0 z-30 mt-2 w-72 rounded-ds border border-ds-rule bg-ds-paper p-2 shadow-xl ds-body">
          <Row icon={soundOn ? <Bell className="h-4 w-4" aria-hidden="true" /> : <BellOff className="h-4 w-4" aria-hidden="true" />}
            label="Gavel sound" on={soundOn} onClick={onSound} testid="set-gavel" />
          {voiceAvailable && (
            <Row icon={voiceOn ? <Volume2 className="h-4 w-4" aria-hidden="true" /> : <VolumeX className="h-4 w-4" aria-hidden="true" />}
              label="Voices" on={voiceOn} onClick={onVoice} testid="set-voice" />
          )}
          <Row icon={<MonitorUp className="h-4 w-4" aria-hidden="true" />} label="Projector view" on={projector} onClick={onProjector} testid="set-projector" />
          <div className="mt-1 border-t border-ds-rule px-3 pt-2 pb-1" role="group" aria-label="Microphone input" data-testid="speech-path">
            <p className="ds-meta mb-1">Microphone input</p>
            <div className="inline-flex w-full rounded-ds border border-ds-ink overflow-hidden">
              {[["chrome", "Browser mic"], ["whisper", "Server (Whisper)"]].map(([v, l]) => (
                <button key={v} type="button" onClick={() => onSpeechPath(v)} aria-pressed={speechPath === v}
                  title={v === "chrome" ? "Chrome's own recognition (ur-PK / en-US)" : "Record, then Whisper large-v3 on the server"}
                  className={`min-h-[36px] flex-1 px-2 font-semibold ${speechPath === v ? "bg-ds-ink-2 text-white" : "bg-transparent text-ds-text hover:bg-ds-sheet"}`}>
                  {l}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
