// Notification bell: polls the unread count and opens a panel of recent notifications that link to their case or page.
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Loader2 } from "lucide-react";
import { notificationsApi } from "./api";

// The bell (every role): the unread count, polled once a minute, and a panel with the latest 20
// notifications. Opening one marks it read and goes to its case (or page).

const POLL_MS = 60_000;

const when = (v) =>
  new Date(v).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export default function NotificationBell({ onInk = true }) {
  const [open, setOpen] = useState(false);
  const qc = useQueryClient();
  const navigate = useNavigate();
  const panel = useRef(null);

  const count = useQuery({
    queryKey: ["notifications-unread"],
    queryFn: notificationsApi.unreadCount,
    refetchInterval: POLL_MS,
    refetchOnWindowFocus: true,
  });
  const list = useQuery({ queryKey: ["notifications"], queryFn: () => notificationsApi.list({ limit: 20 }), enabled: open });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["notifications-unread"] });
    qc.invalidateQueries({ queryKey: ["notifications"] });
  };
  const markRead = useMutation({ mutationFn: notificationsApi.markRead, onSuccess: refresh });
  const markAll = useMutation({ mutationFn: notificationsApi.markAllRead, onSuccess: refresh });

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => e.key === "Escape" && setOpen(false);
    const onClick = (e) => panel.current && !panel.current.contains(e.target) && setOpen(false);
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClick);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClick);
    };
  }, [open]);

  const unread = count.data?.unread || 0;
  const openItem = (n) => {
    if (!n.read_at) markRead.mutate(n.id);
    setOpen(false);
    if (n.link) navigate(n.link);
  };

  return (
    <div ref={panel}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        data-testid="notification-bell"
        className={`relative h-11 w-11 flex items-center justify-center rounded-ds focus-visible:outline focus-visible:outline-2 ${
          onInk ? "text-ds-paper hover:bg-ds-ink-2 focus-visible:outline-ds-paper" : "text-ds-text hover:bg-ds-sheet focus-visible:outline-ds-ink"
        }`}
      >
        <Bell className="h-6 w-6" strokeWidth={1.8} />
        {unread > 0 && (
          <span className="absolute top-1 right-1 min-w-[20px] h-5 px-1 rounded-full bg-ds-seal text-white text-[12px] font-semibold leading-5 text-center"
            data-testid="unread-count">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>

      {open && (
        <div role="dialog" aria-label="Notifications"
          className="fixed z-50 left-4 right-4 top-20 sm:right-auto sm:w-[380px] lg:left-[17rem] lg:top-6 max-h-[70vh] overflow-y-auto rounded-ds border border-ds-rule bg-ds-paper text-ds-text shadow-xl">
          <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-ds-rule">
            <h2 className="ds-h4">Notifications</h2>
            <button type="button" className="ds-link text-[15px]" disabled={!unread || markAll.isPending} onClick={() => markAll.mutate()}>
              Mark all read
            </button>
          </div>
          {list.isLoading ? (
            <p className="flex items-center gap-2 px-4 py-6 ds-body text-ds-text-2">
              <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" /> Loading…
            </p>
          ) : (list.data || []).length === 0 ? (
            <p className="px-4 py-6 ds-body text-ds-text-2">No notifications yet.</p>
          ) : (
            <ul>
              {list.data.map((n) => (
                <li key={n.id} className="border-b border-ds-rule last:border-b-0">
                  <button type="button" onClick={() => openItem(n)}
                    className={`w-full text-left px-4 py-3 hover:bg-ds-sheet ${n.read_at ? "" : "bg-ds-sheet/60"}`}>
                    <span className="flex items-start gap-2">
                      {!n.read_at && <span className="mt-2 h-2 w-2 shrink-0 rounded-full bg-ds-seal" aria-label="Unread" />}
                      <span className="min-w-0">
                        <span className={`block ds-body ${n.read_at ? "" : "font-semibold"}`}>{n.title}</span>
                        {n.body && <span className="block ds-meta">{n.body}</span>}
                        <span className="block ds-meta">{when(n.created_at)}</span>
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
