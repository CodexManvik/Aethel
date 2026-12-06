import type { ApprovalUi } from "../../stores/tasks";
import { Eye, ShieldAlert, ShieldQuestion } from "lucide-react";
import { Button } from "../../ui/Button";
import { cn } from "../../ui/cn";
import { decideApproval } from "./taskActions";

const VERBS: Record<string, string> = {
  fs_write: "write a file",
  fs_read: "read a file",
  fs_list: "look inside a folder",
  shell_run: "run a command",
  win_app: "open or switch apps",
  open_url: "open a web page",
  web_read: "read a web page",
  web_search: "search the web",
  browser_click: "click on a web page",
  browser_type: "type on a web page",
  win_click: "click",
  win_type: "type",
  win_shortcut: "press a shortcut",
  word_save: "save a Word document",
  excel_save: "save a workbook",
  ppt_save: "save a presentation",
};
const FAMILIES: [RegExp, string][] = [
  [/^win_/, "use an app on your screen"],
  [/^browser_/, "use its own browser"],
  [/^(word|excel|ppt)_/, "work in Office"],
];

export function approvalVerb(tool: string): string {
  return VERBS[tool] ?? FAMILIES.find(([re]) => re.test(tool))?.[1] ?? `use ${tool}`;
}

const TIER: Record<ApprovalUi["tier"], { label: string; hint: string }> = {
  read: { label: "Looks only", hint: "Nothing on your computer changes." },
  write: { label: "Changes something", hint: "" },
  irreversible: { label: "Can't be undone", hint: "Only this one time: it can't be granted for the whole task." },
};

/** Only file saves can be put back by "Undo file changes"; say so only for those. */
const FILE_WRITES = /^fs_write$|_save$/;
const writeHint = (tool: string) =>
  FILE_WRITES.test(tool) ? "You can undo file changes after the task." : "Aethel can't undo this one afterwards.";

export function ApprovalCard({ approval }: { approval: ApprovalUi }) {
  const verb = approvalVerb(approval.tool);
  const tier = TIER[approval.tier] ?? TIER.write;
  const Icon = approval.tier === "irreversible" ? ShieldAlert : approval.tier === "read" ? Eye : ShieldQuestion;
  return (
    <div
      role="group"
      aria-label="Approval needed"
      aria-live="assertive"
      className={cn(
        "rounded-xl border bg-paper p-4 shadow-[0_8px_24px_-16px_rgb(90_50_30/0.5)]",
        approval.tier === "irreversible" ? "border-accent" : "border-accent/40",
      )}
    >
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px]">
        <span className="inline-flex items-center gap-1.5 font-medium text-accent-ink">
          <Icon size={14} strokeWidth={1.75} aria-hidden="true" />
          Needs your decision
        </span>
        <span className="rounded-full border border-hairline px-2 py-px text-muted">{tier.label}</span>
      </p>
      <p className="mt-2 font-display text-[20px] leading-tight text-ink">Aethel wants to {verb}</p>
      <p className="mt-2 break-all rounded-md border border-hairline bg-well px-2 py-1.5 font-mono text-[12px] text-ink">{approval.summary}</p>
      {approval.reason && <p className="mt-2 text-[12.5px] leading-5 text-ink-2">{approval.reason}</p>}
      <p className="mt-1 text-[12px] leading-5 text-muted">{approval.tier === "write" ? writeHint(approval.tool) : tier.hint}</p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button variant="primary" onClick={() => decideApproval(approval.id, "allow_once")}>Allow once</Button>
        {approval.tier !== "irreversible" && (
          <Button onClick={() => decideApproval(approval.id, "allow_task")}>Allow for this task</Button>
        )}
        <Button variant="danger" onClick={() => decideApproval(approval.id, "deny")}>Deny</Button>
      </div>
    </div>
  );
}
