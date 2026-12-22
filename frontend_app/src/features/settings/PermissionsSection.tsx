import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { toast } from "sonner";
import { api } from "../../lib/api";
import { browseFile, canBrowse } from "../../lib/browse";
import { why } from "../../lib/providers";
import { Button } from "../../ui/Button";
import { inputClass } from "../../ui/Field";
import { IconButton } from "../../ui/IconButton";
import { Section } from "./Section";

interface Lists {
  read_paths: string[];
  write_paths: string[];
  allowed_commands: string[];
}

export interface PermissionsInfo extends Lists {
  always_refused: { what: string; reason: string }[];
  blocked_commands: string[];
  file: string;
  problem: string | null;
  task_running: boolean;
}

function EditableList({ title, hint, items, placeholder, folders = false, busy, onChange }: {
  title: string; hint: string; items: string[]; placeholder: string; folders?: boolean; busy: boolean;
  onChange(next: string[]): Promise<boolean>;
}) {
  const [adding, setAdding] = useState("");
  const add = async (item: string) => {
    if (item.trim() && (await onChange([...items, item.trim()]))) setAdding("");
  };
  return (
    <div className="py-4" role="group" aria-label={title}>
      <h3 className="text-[13.5px] font-medium text-ink">{title}</h3>
      <p className="mt-0.5 text-[12.5px] leading-5 text-muted">{hint}</p>
      <ul className="mt-2">
        {items.length === 0 && <li className="py-1.5 text-[13px] text-faint">Nothing, so I always ask.</li>}
        {items.map((item) => (
          <li key={item} className="flex items-center justify-between gap-3 rounded-lg py-0.5 pl-2 hover:bg-well/50">
            <span className="min-w-0 break-all font-mono text-[12.5px] text-ink-2">{item === "*" ? "* (everything)" : item}</span>
            <IconButton label={`Remove ${item}`} className="size-8 shrink-0" disabled={busy} onClick={() => void onChange(items.filter((i) => i !== item))}>
              <X size={14} />
            </IconButton>
          </li>
        ))}
      </ul>
      <form className="mt-2 flex gap-2" onSubmit={(e) => { e.preventDefault(); void add(adding); }}>
        <input aria-label={`Add to ${title}`} className={`${inputClass} min-w-0 flex-1`} value={adding} placeholder={placeholder}
          onChange={(e) => setAdding(e.target.value)} />
        {folders && canBrowse() && (
          <Button disabled={busy} onClick={() => void browseFile("Choose a folder", undefined, true).then((f) => { if (f) void add(f); })}>Browse…</Button>
        )}
        <Button type="submit" disabled={busy || !adding.trim()}><Plus size={14} /> Add</Button>
      </form>
    </div>
  );
}

/** Which folders and commands Aethel may use without asking first (~/.aethel/permissions.yaml). */
export function PermissionsSection() {
  const qc = useQueryClient();
  const [resetting, setResetting] = useState(false);
  const { data, error } = useQuery({ queryKey: ["permissions"], queryFn: () => api<PermissionsInfo>("/api/permissions") });
  const save = useMutation({
    mutationFn: (lists: Lists | "reset") => lists === "reset"
      ? api<PermissionsInfo>("/api/permissions/reset", { method: "POST" })
      : api<PermissionsInfo>("/api/permissions", { method: "PUT", body: JSON.stringify(lists) }),
    onSuccess: (next) => {
      qc.setQueryData(["permissions"], next);
      toast(next.task_running ? "Saved. The task that's running follows it from its next step." : "Permissions saved");
    },
    onError: (e) => toast.error(why(e)),
  });
  const known = Array.isArray(data?.read_paths) ? data : undefined;
  const change = (patch: Partial<Lists>) => {
    if (!known) return Promise.resolve(false);
    const { read_paths, write_paths, allowed_commands } = known;
    return save.mutateAsync({ read_paths, write_paths, allowed_commands, ...patch }).then(() => true, () => false);
  };
  return (
    <Section title="Permissions" description="What tasks may do without asking you. Anything else waits for your OK first.">
      {error && <p role="alert" className="py-4 text-[13px] text-accent-ink">{why(error)}</p>}
      {known?.problem && (
        <p role="alert" className="py-4 text-[13px] leading-5 text-accent-ink">
          {known.problem} Saving a change here starts again from the defaults and keeps the old file beside it.
        </p>
      )}
      {known && (
        <>
          <EditableList title="Folders I can read" hint="Everything inside them too." folders busy={save.isPending}
            items={known.read_paths} placeholder={"C:\\Users\\you\\Documents"} onChange={(read_paths) => change({ read_paths })} />
          <EditableList title="Folders I can change" hint="I can create and edit files here. Tasks keep what a file said before, so you can undo them." folders
            busy={save.isPending} items={known.write_paths} placeholder={"C:\\Users\\you\\Projects"} onChange={(write_paths) => change({ write_paths })} />
          <EditableList title="Commands I can run" hint="Matched from the start: “git status” also covers “git status --short”. Chained commands are refused."
            busy={save.isPending} items={known.allowed_commands} placeholder="git status" onChange={(allowed_commands) => change({ allowed_commands })} />
          <details className="py-4">
            <summary className="cursor-pointer text-[13.5px] font-medium text-ink">Always refused</summary>
            <p className="mt-1 text-[12.5px] leading-5 text-muted">No setting or approval opens these.</p>
            <ul className="mt-2 space-y-1.5 text-[12.5px] leading-5">
              {known.always_refused.map((r) => (
                <li key={r.what}><span className="break-all text-ink-2">{r.what}</span> <span className="text-muted">{r.reason}</span></li>
              ))}
              <li>
                <span className="text-ink-2">Commands containing </span>
                {known.blocked_commands.map((c) => <code key={c} className="mr-1 rounded bg-well px-1 font-mono text-[12px]">{c}</code>)}
              </li>
            </ul>
          </details>
          <div className="flex flex-wrap items-center justify-between gap-3 py-4">
            <p className="min-w-0 break-all text-[12.5px] text-faint">{known.file}</p>
            {resetting ? (
              <div role="group" aria-label="Confirm resetting permissions" className="flex items-center gap-2">
                <span className="text-[12.5px] text-muted">Replace all three lists?</span>
                <Button variant="danger" disabled={save.isPending} onClick={() => save.mutate("reset", { onSettled: () => setResetting(false) })}>Yes, reset</Button>
                <Button onClick={() => setResetting(false)}>Cancel</Button>
              </div>
            ) : (
              <Button onClick={() => setResetting(true)}>Reset to defaults…</Button>
            )}
          </div>
        </>
      )}
    </Section>
  );
}
