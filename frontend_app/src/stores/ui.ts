import { create } from "zustand";

export type Screen = "conversation" | "memory" | "tasks" | "settings" | "personas";
export type ThemePref = "light" | "dark" | "system";
export type MotionPref = "system" | "full" | "reduced";

const THEME_KEY = "aethel_theme";
const MOTION_KEY = "aethel_motion";

function read<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const value = localStorage.getItem(key);
    return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : fallback;
  } catch {
    return fallback;
  }
}

function write(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* storage unavailable */
  }
}

export function resolveTheme(pref: ThemePref): "light" | "dark" {
  if (pref !== "system") return pref;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function resolveMotion(pref: MotionPref): "full" | "reduced" {
  if (pref !== "system") return pref;
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "reduced" : "full";
}

function applyAppearance(theme: ThemePref, motion: MotionPref) {
  const root = document.documentElement;
  root.dataset.theme = resolveTheme(theme);
  root.dataset.motion = resolveMotion(motion);
}

const storedTheme = () => read(THEME_KEY, ["light", "dark", "system"] as const, "system");
const storedMotion = () => read(MOTION_KEY, ["system", "full", "reduced"] as const, "system");

export function applyStoredAppearance() {
  applyAppearance(storedTheme(), storedMotion());
}

interface UiState {
  screen: Screen;
  threadsOpen: boolean;
  theme: ThemePref;
  motion: MotionPref;
  taskPanelId: string | null;
  focusMessageId: string | null; // a message to scroll to and highlight once the conversation shows it
  newChatWeb: boolean | null; // the web pill's choice for a conversation that doesn't exist yet (null: follow Settings)
  callOpen: boolean; // the call screen is showing (the call itself lives in stores/voice)
  newChatPersona: string; // who a conversation that doesn't exist yet will be with
  paletteOpen: boolean; // the Ctrl+K command palette
  studioPersonaId: string | null; // the persona the studio opens on (null: the list)
  setPaletteOpen(open: boolean): void;
  setNewChatPersona(id: string): void;
  openStudio(id: string | null): void;
  setCallOpen(open: boolean): void;
  setNewChatWeb(web: boolean | null): void;
  setFocusMessage(id: string | null): void;
  setScreen(screen: Screen): void;
  toggleThreads(): void;
  setThreadsOpen(open: boolean): void;
  setTheme(theme: ThemePref): void;
  setMotion(motion: MotionPref): void;
  openTaskPanel(id: string): void;
  closeTaskPanel(): void;
}

export const useUi = create<UiState>()((set, get) => ({
  screen: "conversation",
  threadsOpen: false,
  theme: storedTheme(),
  motion: storedMotion(),
  taskPanelId: null,
  focusMessageId: null,
  newChatWeb: null,
  callOpen: false,
  newChatPersona: "aethel",
  paletteOpen: false,
  studioPersonaId: null,
  setPaletteOpen: (paletteOpen) => set({ paletteOpen }),
  setNewChatPersona: (newChatPersona) => set({ newChatPersona }),
  openStudio: (studioPersonaId) => set({ studioPersonaId, screen: "personas", threadsOpen: false }),
  setCallOpen: (callOpen) => set({ callOpen }),
  setNewChatWeb: (newChatWeb) => set({ newChatWeb }),
  setFocusMessage: (focusMessageId) => set({ focusMessageId }),
  setScreen: (screen) => set({ screen, threadsOpen: false }),
  toggleThreads: () => set((s) => ({ threadsOpen: !s.threadsOpen })),
  setThreadsOpen: (threadsOpen) => set({ threadsOpen }),
  setTheme: (theme) => {
    write(THEME_KEY, theme);
    applyAppearance(theme, get().motion);
    set({ theme });
  },
  setMotion: (motion) => {
    write(MOTION_KEY, motion);
    applyAppearance(get().theme, motion);
    set({ motion });
  },
  openTaskPanel: (taskPanelId) => set({ taskPanelId }),
  closeTaskPanel: () => set({ taskPanelId: null }),
}));

/** Re-apply when the OS theme / motion preference changes and we follow it. */
export function watchSystemAppearance(): () => void {
  const queries = ["(prefers-color-scheme: dark)", "(prefers-reduced-motion: reduce)"].map((q) => window.matchMedia(q));
  const sync = () => applyAppearance(useUi.getState().theme, useUi.getState().motion);
  queries.forEach((q) => q.addEventListener("change", sync));
  return () => queries.forEach((q) => q.removeEventListener("change", sync));
}
