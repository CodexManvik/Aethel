import { useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Check, Cloud, HardDrive } from "lucide-react";
import { api } from "../../lib/api";
import { browseFile, canBrowse } from "../../lib/browse";
import { saveKey } from "../../lib/keys";
import { why } from "../../lib/providers";
import { useUi } from "../../stores/ui";
import { Button } from "../../ui/Button";
import { cn } from "../../ui/cn";
import { inputClass } from "../../ui/Field";
import { DownloadButton } from "../settings/Downloads";
import type { LocalServer, Setup } from "./FirstRun";

const CLOUD = [
  { id: "groq", name: "Groq", note: "Free to start, and very fast. Its free tier can be tight for long tasks.", keys: "https://console.groq.com/keys" },
  { id: "gemini", name: "Gemini", note: "Free to start. It can also read your screen when a task needs it.", keys: "https://aistudio.google.com/apikey" },
  { id: "openrouter", name: "OpenRouter", note: "One key for many models. You pay for what you use.", keys: "https://openrouter.ai/keys" },
] as const;

const STEPS = ["Welcome", "How I think", "Who I am", "Ready"];

function Screen({ step, title, children, actions }: { step: number; title: string; children: ReactNode; actions: ReactNode }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), []); // a new screen: start reading from its title
  return (
    <div className="mx-auto flex min-h-full w-full max-w-2xl flex-col justify-center px-10 py-12">
      <ol aria-label="Setup steps" className="mb-8 flex gap-2">
        {STEPS.map((s, i) => (
          <li key={s} aria-current={i === step ? "step" : undefined} className={cn("h-1 w-10 rounded-full", i <= step ? "bg-accent" : "bg-hairline")}>
            <span className="sr-only">{s}</span>
          </li>
        ))}
      </ol>
      <h1 ref={heading} tabIndex={-1} className="font-display text-[46px] leading-tight text-ink outline-none">{title}</h1>
      {children}
      <div className="mt-8 flex flex-wrap items-center gap-3">{actions}</div>
    </div>
  );
}

const Say = ({ children }: { children: ReactNode }) => <p className="mt-3 max-w-xl font-voice text-[17px] leading-[1.55] text-ink-2">{children}</p>;

function Choice({ on, icon, title, note, onClick }: { on: boolean; icon: ReactNode; title: string; note: string; onClick(): void }) {
  return (
    <button type="button" aria-pressed={on} onClick={onClick}
      className={cn("flex flex-1 items-start gap-3 rounded-xl border p-4 text-left", on ? "border-accent bg-accent-soft" : "border-hairline bg-paper hover:border-muted")}>
      <span className={on ? "text-accent-ink" : "text-muted"}>{icon}</span>
      <span>
        <span className="block text-[14px] font-medium text-ink">{title}</span>
        <span className="mt-0.5 block text-[12.5px] leading-5 text-muted">{note}</span>
      </span>
    </button>
  );
}

interface Using { use(run: () => Promise<{ model: string }>): Promise<void>; busy: boolean }

const choose = (body: object) => api<{ model: string }>("/api/setup/use", { method: "POST", body: JSON.stringify(body) });

function CloudChoice({ use, busy }: Using) {
  const [provider, setProvider] = useState<(typeof CLOUD)[number]>(CLOUD[0]);
  const [key, setKey] = useState("");
  const submit = () => use(async () => {
    await saveKey(provider.id, key.trim());
    try {
      return await choose({ kind: "cloud", provider: provider.id });
    } catch (e) {
      await saveKey(provider.id, null).catch(() => {}); // a key that doesn't work isn't kept
      throw e;
    }
  });
  return (
    <div className="mt-5">
      <div role="radiogroup" aria-label="Provider" className="flex flex-wrap gap-2">
        {CLOUD.map((c) => (
          <label key={c.id} className={cn("cursor-pointer rounded-full border px-4 py-1.5 text-[13px] has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent",
            c.id === provider.id ? "border-ink text-ink" : "border-hairline text-muted hover:text-ink")}>
            <input type="radio" name="provider" className="sr-only" checked={c.id === provider.id} onChange={() => setProvider(c)} />
            {c.name}
          </label>
        ))}
      </div>
      <p className="mt-3 text-[13px] leading-5 text-muted">
        {provider.note}{" "}
        <a href={provider.keys} target="_blank" rel="noreferrer" className="text-accent-ink underline underline-offset-2">Get a key</a>
      </p>
      <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (key.trim() && !busy) void submit(); }}>
        <input type="password" autoComplete="off" aria-label={`${provider.name} API key`} placeholder={`Paste your ${provider.name} key`}
          className={`${inputClass} min-w-0 flex-1`} value={key} onChange={(e) => setKey(e.target.value)} />
        <Button type="submit" variant="primary" disabled={!key.trim() || busy}>{busy ? "Checking…" : "Check and use"}</Button>
      </form>
      <p className="mt-2 text-[12.5px] text-faint">It's kept in Windows Credential Manager. What you write goes to {provider.name} to be answered.</p>
    </div>
  );
}

function ServerRow({ server, use, busy }: { server: LocalServer } & Using) {
  const [model, setModel] = useState("");
  return (
    <li className="flex flex-wrap items-center gap-2 py-3">
      <span className="min-w-0 flex-1 text-[13.5px] text-ink">{server.name} <span className="text-muted">is running</span></span>
      {server.id !== "local" && server.models.length > 1 && (
        <select aria-label={`${server.name} model`} value={model} onChange={(e) => setModel(e.target.value)}
          className="h-9 max-w-56 rounded-lg border border-hairline bg-paper px-2 text-[13px] text-ink">
          <option value="">Pick one for me</option>
          {server.models.map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
      )}
      <Button variant="primary" disabled={busy} onClick={() => void use(() => choose({ kind: "server", provider: server.id, model }))}>Use it</Button>
    </li>
  );
}

const fileName = (p: string) => p.split(/[\\/]/).pop() ?? p;

function LocalChoice({ use, busy }: Using) {
  const qc = useQueryClient();
  const { data: setup, isFetching } = useQuery({ queryKey: ["setup"], queryFn: () => api<Setup>("/api/setup") });
  const again = () => void qc.invalidateQueries({ queryKey: ["setup"] });
  const useFile = (path: string) => use(() => choose({ kind: "file", model: path }));
  const servers = setup?.servers ?? [], files = setup?.gguf_files ?? [];
  return (
    <div className="mt-5">
      <ul className="divide-y divide-hairline">
        {servers.map((s) => <ServerRow key={s.id} server={s} use={use} busy={busy} />)}
        {setup?.llama_server && files.map((f) => (
          <li key={f} className="flex items-center gap-2 py-3">
            <span className="min-w-0 flex-1 break-all text-[13.5px] text-ink">{fileName(f)}</span>
            <Button variant="primary" disabled={busy} onClick={() => void useFile(f)}>Use it</Button>
          </li>
        ))}
      </ul>
      {servers.length === 0 && (
        <p className="text-[13px] leading-5 text-muted">
          I looked for LM Studio, Ollama and llama.cpp on this PC, and none is answering. Start one and look again, or choose a
          model file you already have.
        </p>
      )}
      {setup && !setup.llama_server && (
        <div className="mt-3 flex flex-wrap items-center gap-3 rounded-xl border border-hairline p-4">
          <p className="basis-full text-[13px] leading-5 text-muted">To run a model file myself I need llama.cpp's server. It's a small download.</p>
          <DownloadButton name="llama-vulkan" label="With a graphics card (33 MB)" onDone={again} />
          <DownloadButton name="llama-cpu" label="Processor only (19 MB)" onDone={again} />
        </div>
      )}
      <div className="mt-4 flex gap-2">
        <Button disabled={isFetching} onClick={again}>{isFetching ? "Looking…" : "Look again"}</Button>
        {setup?.llama_server && canBrowse() && (
          <Button disabled={busy} onClick={() => void browseFile("Choose a model (.gguf)", [{ name: "GGUF model", extensions: ["gguf"] }]).then((f) => { if (f) void useFile(f); })}>
            Choose a .gguf file…
          </Button>
        )}
      </div>
    </div>
  );
}

/** The first-run screens. Every one can be skipped; what's chosen is saved as it's chosen. */
export function Onboarding({ onDone }: { onDone(): void }) {
  const qc = useQueryClient();
  const [step, setStep] = useState(0);
  const [where, setWhere] = useState<"cloud" | "local">("cloud");
  const [using, setUsing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const use = async (run: () => Promise<{ model: string }>) => {
    setBusy(true);
    setError(null);
    try {
      setUsing((await run()).model);
      ["settings", "providers", "models", "local-status"].forEach((k) => void qc.invalidateQueries({ queryKey: [k] }));
    } catch (e) {
      setUsing(null);
      setError(why(e));
    } finally {
      setBusy(false);
    }
  };
  const next = <T extends string>(label: T) => <Button variant="primary" onClick={() => setStep((s) => s + 1)}>{label} <ArrowRight size={14} /></Button>;
  const skip = <Button className="border-transparent bg-transparent text-muted" onClick={onDone}>Skip setup</Button>;

  let screen: ReactNode;
  if (step === 0) {
    screen = (
      <Screen key={0} step={0} title="Hello, I'm Aethel." actions={<>{next("Begin")}{skip}</>}>
        <Say>I'm a companion who lives on your computer. We can talk, by text or out loud, and I can do things for you here: find and
          write files, look things up, work in your apps.</Say>
        <Say>I ask before I change anything you haven't said I may, and what I remember about you stays on this PC.</Say>
      </Screen>
    );
  } else if (step === 1) {
    screen = (
      <Screen key={1} step={1} title="How should I think?" actions={<>
        {using ? next("Continue") : <Button onClick={() => setStep(2)}>Later</Button>}
        <Button className="border-transparent bg-transparent text-muted" onClick={() => setStep(0)}>Back</Button>
        {skip}
      </>}>
        <Say>I need a language model. You can change this at any time in Settings.</Say>
        <div className="mt-5 flex flex-col gap-3 sm:flex-row">
          <Choice on={where === "cloud"} icon={<Cloud size={18} strokeWidth={1.5} />} title="With a cloud model" note="Quick and capable on any PC. Needs a key." onClick={() => { setWhere("cloud"); setError(null); }} />
          <Choice on={where === "local"} icon={<HardDrive size={18} strokeWidth={1.5} />} title="On this PC" note="Private and free. Needs a good graphics card." onClick={() => { setWhere("local"); setError(null); }} />
        </div>
        {where === "cloud" ? <CloudChoice use={use} busy={busy} /> : <LocalChoice use={use} busy={busy} />}
        <div aria-live="polite" className="mt-3 min-h-6 text-[13px]">
          {using && <p className="flex items-center gap-1.5 text-ink"><Check size={14} className="text-accent-ink" /> Ready to use {using}.</p>}
        </div>
        {error && <p role="alert" className="text-[13px] leading-5 text-accent-ink">{error}</p>}
      </Screen>
    );
  } else if (step === 2) {
    screen = (
      <Screen key={2} step={2} title="Who would you like to talk to?" actions={<>{next("Stay with Aethel")}
        <Button onClick={() => { useUi.getState().openStudio(null); onDone(); }}>Make my own companion</Button>
        <Button className="border-transparent bg-transparent text-muted" onClick={() => setStep(1)}>Back</Button></>}>
        <Say>I'm happy to be myself. Or you can write someone new, with their own character, voice and face, and the two of you keep
          your own memories.</Say>
        <Say>You can do that later as well, under Personas.</Say>
      </Screen>
    );
  } else {
    screen = (
      <Screen key={3} step={3} title={using ? "That's everything." : "Almost there."} actions={<><Button variant="primary" onClick={onDone}>Start talking <ArrowRight size={14} /></Button>
        {!using && <Button onClick={() => setStep(1)}>Choose a model</Button>}</>}>
        {!using && <Say>I can't answer until I have a model. You can choose one now, or later in Settings.</Say>}
        <ul className="mt-4 space-y-3 text-[14px] leading-6 text-ink-2">
          <li><strong className="font-medium text-ink">Task</strong>, beside the message box, has me do something rather than talk about it.</li>
          <li><kbd className="rounded border border-hairline bg-paper px-1.5 py-0.5 font-sans text-[12px]">Ctrl K</kbd> finds any screen or action.</li>
          <li><kbd className="rounded border border-hairline bg-paper px-1.5 py-0.5 font-sans text-[12px]">Ctrl Alt Esc</kbd> stops everything I'm doing, at once.</li>
        </ul>
      </Screen>
    );
  }
  return <div className="flex-1 overflow-y-auto bg-canvas" data-testid="onboarding">{screen}</div>;
}
