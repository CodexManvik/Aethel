import { useEffect, useMemo, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useUi } from "../../stores/ui";
import { Button } from "../../ui/Button";
import { cn } from "../../ui/cn";
import { inputClass } from "../../ui/Field";
import { useStartTask } from "../conversation/useConversations";
import type { Skill } from "../memory/memoryApi";
import { rank, recents, remember } from "./fuzzy";
import { goalOf, paramsOf, useCommands, type Command } from "./useCommands";

/** Ctrl+K: everything that can be done or opened, by name. */
export function Palette() {
  const open = useUi((s) => s.paletteOpen);
  const setOpen = useUi((s) => s.setPaletteOpen);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen(!useUi.getState().paletteOpen);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setOpen]);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/20" />
        <Dialog.Content aria-describedby={undefined}
          className="fixed top-[16vh] left-1/2 z-50 w-[min(560px,calc(100vw-32px))] -translate-x-1/2 overflow-hidden rounded-2xl border border-hairline bg-paper text-ink shadow-lift outline-none">
          <Dialog.Title className="sr-only">Find an action</Dialog.Title>
          <Contents close={() => setOpen(false)} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function Contents({ close }: { close(): void }) {
  const commands = useCommands();
  const [query, setQuery] = useState("");
  const [at, setAt] = useState(0);
  const [skill, setSkill] = useState<Skill | null>(null);
  const [recent] = useState(recents); // the order doesn't move while it's open
  const list = useRef<HTMLUListElement>(null);
  const found = useMemo(() => rank(commands, query, recent), [commands, query, recent]);
  const index = Math.min(at, found.length - 1);

  useEffect(() => {
    list.current?.children[index]?.scrollIntoView?.({ block: "nearest" });
  }, [index]);

  const pick = (c: Command | undefined) => {
    if (!c) return;
    remember(c.id);
    if (c.skill) return setSkill(c.skill);
    close();
    c.run?.();
  };
  if (skill) return <SkillForm skill={skill} close={close} back={() => setSkill(null)} />;
  return (
    <>
      <input autoFocus role="combobox" aria-expanded="true" aria-controls="palette-list" aria-autocomplete="list" aria-label="Find an action"
        aria-activedescendant={found[index] ? `palette-${index}` : undefined} placeholder="What would you like to do?" value={query}
        onChange={(e) => { setQuery(e.target.value); setAt(0); }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          const move = { ArrowDown: 1, ArrowUp: -1 }[e.key];
          if (move && found.length) {
            e.preventDefault();
            setAt((index + move + found.length) % found.length);
          } else if (e.key === "Enter") {
            e.preventDefault();
            pick(found[index]);
          }
        }}
        className="h-13 w-full border-b border-hairline bg-transparent px-5 text-[15px] text-ink outline-none placeholder:text-faint" />
      <ul ref={list} id="palette-list" role="listbox" aria-label="Actions" className="max-h-[46vh] overflow-y-auto p-2">
        {found.map((c, i) => (
          <li key={c.id} id={`palette-${i}`} role="option" aria-selected={i === index} onMouseMove={() => i !== index && setAt(i)} onClick={() => pick(c)}
            className={cn("flex cursor-pointer items-center justify-between gap-4 rounded-lg px-3 py-2 text-[13.5px]", i === index && "bg-well")}>
            <span className="truncate">{c.label}</span>
            <span className="shrink-0 text-[11.5px] text-muted">{c.group}</span>
          </li>
        ))}
      </ul>
      {found.length === 0 && <p role="status" className="px-5 pb-5 font-voice text-[15px] text-muted italic">Nothing by that name.</p>}
    </>
  );
}

/** A learned skill's goal with gaps to fill in: "Search YouTube for ____". */
function SkillForm({ skill, close, back }: { skill: Skill; close(): void; back(): void }) {
  const startTask = useStartTask();
  const params = paramsOf(skill);
  const [values, setValues] = useState<Record<string, string>>({});
  const ready = params.every((p) => values[p]?.trim());
  return (
    <form className="p-5" onSubmit={(e) => {
      e.preventDefault();
      if (!ready) return;
      close();
      useUi.getState().setScreen("conversation");
      void startTask(goalOf(skill, values));
    }}>
      <h2 className="font-display text-[22px] leading-tight">{skill.title}</h2>
      <div className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-2 text-[14px] leading-9 text-ink-2">
        {(skill.template ?? "").split(/(\{p\d+\})/).filter(Boolean).map((part, i) => (/^\{p\d+\}$/.test(part)
          ? <input key={i} autoFocus={part === params[0]} aria-label={`Value ${params.indexOf(part) + 1}`} className={`${inputClass} w-44`}
              value={values[part] ?? ""} onChange={(e) => setValues((v) => ({ ...v, [part]: e.target.value }))} />
          : <span key={i}>{part.trim()}</span>))}
      </div>
      <div className="mt-5 flex gap-2">
        <Button type="submit" variant="primary" disabled={!ready}>Do it</Button>
        <Button onClick={back}>Back</Button>
      </div>
    </form>
  );
}
