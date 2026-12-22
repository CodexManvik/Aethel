import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../lib/api";
import type { TaskRecord } from "../../lib/types";
import { Button } from "../../ui/Button";
import { cn } from "../../ui/cn";
import { Timeline } from "./Timeline";

const STATE_LABEL: Record<string, string> = {
  done: "done", failed: "couldn't finish", cancelled: "stopped", paused: "paused", running: "working",
  planning: "planning", waiting_approval: "needs you", verifying: "checking",
};

export function formatDuration(seconds: number | undefined): string {
  if (!seconds) return "";
  return seconds < 60 ? `${Math.round(seconds)} s` : `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`;
}

/** The Tasks screen (spec §4.5): every task, newest first, with a replay of its steps. */
export function TasksView() {
  const { data: tasks = [], isPending, isError, refetch } = useQuery({ queryKey: ["tasks", "recent"], queryFn: () => api<TaskRecord[]>("/api/tasks/recent") });
  const [selected, setSelected] = useState<string | null>(null);
  const current = tasks.find((t) => t.id === selected) ?? tasks[0];

  return (
    <div className="flex h-full bg-paper">
      <aside aria-label="Tasks" className="w-80 shrink-0 overflow-y-auto border-r border-hairline px-4 py-8">
        <h1 className="px-2 font-display text-[36px] leading-none">Tasks</h1>
        {isPending && (
          <div role="status" aria-label="Loading tasks" className="mt-5 space-y-2 px-2">
            {[0, 1, 2].map((i) => <div key={i} className="breathe h-12 rounded-lg bg-well" />)}
          </div>
        )}
        {isError && (
          <div role="alert" className="mt-4 space-y-2 px-2 text-[13.5px] text-ink-2">
            Couldn't load your tasks.
            <div><Button className="h-8" onClick={() => void refetch()}>Try again</Button></div>
          </div>
        )}
        {!isPending && !isError && tasks.length === 0 && (
          <p className="mt-4 px-2 font-voice text-[15px] leading-6 text-muted">
            No tasks yet. Switch the message box to Task and describe what you want done; every step is recorded here.
          </p>
        )}
        <ul className="mt-5 space-y-1">
          {tasks.map((t) => (
            <li key={t.id}>
              <button
                type="button"
                aria-current={t.id === current?.id}
                onClick={() => setSelected(t.id)}
                className={cn("w-full rounded-lg px-3 py-2 text-left", t.id === current?.id ? "bg-canvas" : "hover:bg-canvas/60")}
              >
                <span className="line-clamp-2 text-[13.5px] text-ink">{t.goal}</span>
                <span className="mt-0.5 block text-[12px] text-muted">
                  <span className={cn(t.state === "failed" || t.state === "waiting_approval" ? "font-medium text-accent-ink" : t.state === "done" ? "text-ok" : "")}>
                    {STATE_LABEL[t.state] ?? t.state}
                  </span>
                  {t.active_seconds ? ` · ${formatDuration(t.active_seconds)}` : ""}
                  {` · ${new Date(t.created_at).toLocaleString()}`}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </aside>
      <section className="min-w-0 flex-1 overflow-y-auto px-8 py-8">{current && <Timeline task={current} />}</section>
    </div>
  );
}
