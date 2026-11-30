import { useState } from "react";

// Tabs for the right-hand side of the session screen: Case brief, Exhibits, Goals.
// `tabs` is [{ id, label, content }]. Arrow keys move between tabs.

export default function SideTabs({ tabs, footer }) {
  const [active, setActive] = useState(tabs[0].id);
  const onKey = (e) => {
    const i = tabs.findIndex((t) => t.id === active);
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      setActive(tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length].id);
    }
  };
  const current = tabs.find((t) => t.id === active) || tabs[0];
  return (
    <div className="flex min-h-0 flex-col rounded-ds border border-ds-rule bg-ds-paper" data-testid="side-tabs">
      <div role="tablist" aria-label="The case" onKeyDown={onKey} className="flex border-b border-ds-rule">
        {tabs.map((t) => (
          <button key={t.id} id={`tab-${t.id}`} role="tab" type="button" aria-selected={active === t.id} aria-controls={`panel-${t.id}`}
            tabIndex={active === t.id ? 0 : -1} onClick={() => setActive(t.id)} data-testid={`tab-${t.id}`}
            className={`flex-1 px-3 py-2.5 text-[14px] font-semibold ${active === t.id ? "border-b-2 border-ds-ink text-ds-text" : "text-ds-text-2 hover:bg-ds-sheet"}`}>
            {t.label}
          </button>
        ))}
      </div>
      <div id={`panel-${current.id}`} role="tabpanel" aria-labelledby={`tab-${current.id}`}
        className="max-h-[46vh] min-h-[160px] overflow-y-auto p-4 ds-body" data-testid={`panel-${current.id}`}>
        {current.content}
      </div>
      {footer && <div className="border-t border-ds-rule p-3">{footer}</div>}
    </div>
  );
}
