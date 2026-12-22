import { toast } from "sonner";
import { why } from "../../lib/providers";
import { useSession } from "../../stores/session";
import { resolveTheme, useUi } from "../../stores/ui";
import { useVoice } from "../../stores/voice";
import { useConversations, useSetWeb, useStartCall, useStartTask } from "../conversation/useConversations";
import { useSkills, type Skill } from "../memory/memoryApi";
import { talkTo, useActivePersonaId, usePersonas } from "../personas/personasApi";
import { useSettings, useUpdateSettings } from "../settings/useSettings";
import { stopEverything } from "../tasks/taskActions";

export interface Command {
  id: string;
  label: string;
  group: string;
  words?: string; // other things it might be looked for by
  run?(): void;
  skill?: Skill;  // needs its values first
}

export const paramsOf = (skill: Skill) => [...new Set(skill.template?.match(/\{p\d+\}/g) ?? [])];
export const goalOf = (skill: Skill, values: Record<string, string>) =>
  (skill.template || skill.title).replace(/\{p\d+\}/g, (p) => values[p]?.trim() ?? p);

export function useCommands(): Command[] {
  const conversationId = useSession((s) => s.conversationId);
  const newChatWeb = useUi((s) => s.newChatWeb);
  const theme = useUi((s) => s.theme);
  const call = useVoice((s) => s.state);
  const activeId = useActivePersonaId();
  const { data: personas } = usePersonas();
  const { data: skills } = useSkills();
  const { data: settings } = useSettings();
  const { data: conversations } = useConversations();
  const update = useUpdateSettings();
  const setWeb = useSetWeb();
  const startCall = useStartCall();
  const startTask = useStartTask();

  const ui = useUi.getState();
  const here = Array.isArray(conversations) ? conversations.find((c) => c.id === conversationId) : undefined;
  const priv = settings?.private_mode ?? false;
  const webOn = !priv && ((conversationId ? here?.web : newChatWeb) ?? settings?.internet ?? false);
  const dark = resolveTheme(theme) === "dark";
  const inCall = !["idle", "ended", "error"].includes(call);

  const commands: Command[] = [
    { id: "new", group: "Do", label: "New conversation", words: "chat start fresh", run: () => talkTo(activeId) },
    { id: "call", group: "Do", label: inCall ? "Back to the call" : "Start a call", words: "voice talk speak phone",
      run: () => { ui.setScreen("conversation"); if (inCall) ui.setCallOpen(true); else void startCall(); } },
    { id: "stop", group: "Do", label: "Stop all tasks", words: "kill cancel halt emergency",
      run: () => { stopEverything(); toast("Stopping everything."); } },
  ];
  if (settings) {
    commands.push({ id: "private", group: "Do", label: priv ? "Turn off private mode" : "Turn on private mode", words: "local offline cloud",
      run: () => update.mutate({ private_mode: !priv }, {
        onSuccess: () => toast(priv ? "Private mode is off." : "Private mode is on. Everything stays on this PC."),
        onError: (e) => toast.error(why(e)),
      }) });
    if (!priv) {
      commands.push({ id: "web", group: "Do", label: webOn ? "Turn off the web in this conversation" : "Turn on the web in this conversation",
        words: "internet search browse", run: () => void setWeb(!webOn) });
    }
  }
  commands.push({ id: "theme", group: "Do", label: dark ? "Switch to light theme" : "Switch to dark theme", words: "appearance night day",
    run: () => ui.setTheme(dark ? "light" : "dark") });
  for (const p of Array.isArray(personas) ? personas : []) {
    if (p.id !== activeId) commands.push({ id: `persona:${p.id}`, group: "Talk to", label: `Talk to ${p.name}`, words: "persona switch companion", run: () => talkTo(p.id) });
  }
  for (const [screen, label, words] of [["conversation", "Conversation", "chat"], ["tasks", "Tasks", "history undo"], ["memory", "Memory", "facts skills notes remember"],
    ["personas", "Personas", "companions studio"], ["settings", "Settings", "keys models providers permissions preferences"]] as const) {
    commands.push({ id: `screen:${screen}`, group: "Go to", label, words, run: () => ui.setScreen(screen) });
  }
  for (const s of Array.isArray(skills) ? skills : []) {
    if (s.status !== "approved") continue;
    const params = paramsOf(s);
    commands.push({ id: `skill:${s.id}`, group: "Skills", label: s.title, words: s.intent,
      ...(params.length ? { skill: s } : { run: () => { ui.setScreen("conversation"); void startTask(goalOf(s, {})); } }) });
  }
  return commands;
}
