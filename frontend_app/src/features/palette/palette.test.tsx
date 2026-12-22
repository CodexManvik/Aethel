import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { setSocketForTests } from "../../lib/session";
import { useSession } from "../../stores/session";
import { useUi } from "../../stores/ui";
import { rank, recents, remember, score } from "./fuzzy";
import { Palette } from "./Palette";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("../../lib/api", async (orig) => ({ ...(await orig<typeof import("../../lib/api")>()), api: apiMock }));

let sent: unknown[], patches: unknown[];
const skill = (id: string, title: string, status: string, template: string | null = null) => ({ id, title, status, template, intent: "", apps: [], steps: [], pitfalls: [] });
beforeEach(() => {
  localStorage.clear();
  sent = []; patches = [];
  setSocketForTests({ send: (e) => void sent.push(e), subscribe: () => () => {}, onStatus: () => () => {} });
  useUi.setState({ paletteOpen: false, screen: "conversation", newChatPersona: "aethel", newChatWeb: null });
  useSession.getState().setConversation("c1", []);
  apiMock.mockReset().mockImplementation(async (path: string, init?: RequestInit) => {
    if (init?.method === "PATCH") { patches.push([path, JSON.parse(String(init.body))]); return {}; }
    if (path === "/api/personas") return [{ id: "aethel", name: "Aethel" }, { id: "mira", name: "Mira" }];
    if (path === "/api/conversations") return [{ id: "c1", persona_id: "aethel", web: null }];
    if (path === "/api/settings") return { private_mode: false, internet: false };
    if (path === "/api/memory/skills") return [skill("s1", "Search YouTube", "approved", "search YouTube for {p1}"), skill("s2", "Unchecked one", "quarantined")];
    return {};
  });
});
afterEach(() => setSocketForTests(null));
const view = () => render(<QueryClientProvider client={new QueryClient()}><Palette /></QueryClientProvider>);

test("the scorer wants the letters in order and prefers whole words", () => {
  expect(score("xyz", "Settings")).toBeNull();
  expect(score("sett", "Settings")!).toBeGreaterThan(score("sett", "Start a set of tests")!);
  const items = ["Stop all tasks", "Tasks", "Start a call"].map((label) => ({ id: label, label }));
  expect(rank(items, "tasks", []).map((i) => i.label)[0]).toBe("Tasks");
  expect(rank(items, "sat", []).map((i) => i.label)).toContain("Stop all tasks");
  expect(rank(items, "", ["Tasks"])[0].id).toBe("Tasks");
});

test("recents survive a broken store", () => {
  localStorage.setItem("aethel_palette_recent", "{oops");
  expect(recents()).toEqual([]);
  remember("a"); remember("b"); remember("a");
  expect(recents()).toEqual(["a", "b"]);
});

test("Ctrl+K opens it, arrows and Enter pick, Esc closes", async () => {
  view();
  await userEvent.keyboard("{Control>}k{/Control}");
  const box = await screen.findByRole("combobox", { name: "Find an action" });
  expect(box).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  await waitFor(() => expect(useUi.getState().paletteOpen).toBe(false));
  await userEvent.keyboard("{Control>}k{/Control}");
  await userEvent.type(await screen.findByRole("combobox"), "memory");
  expect(screen.getAllByRole("option")[0]).toHaveAttribute("aria-selected", "true");
  await userEvent.keyboard("{Enter}");
  expect(useUi.getState().screen).toBe("memory");
  expect(useUi.getState().paletteOpen).toBe(false);
});

test("actions use the app's own: persona, web, private mode, stop", async () => {
  view();
  const run = async (text: string, option: RegExp) => {
    useUi.getState().setPaletteOpen(true);
    await userEvent.type(await screen.findByRole("combobox"), text);
    await userEvent.click(await screen.findByRole("option", { name: option }));
  };
  await run("web", /Turn on the web/);
  await waitFor(() => expect(patches).toContainEqual(["/api/conversations/c1", { web: true }]));
  await run("private", /Turn on private mode/);
  await waitFor(() => expect(patches).toContainEqual(["/api/settings", { private_mode: true }]));
  await run("stop", /Stop all tasks/);
  expect(sent).toContainEqual({ type: "kill_switch" });
  await run("mira", /Talk to Mira/);
  expect(useUi.getState().newChatPersona).toBe("mira");
});

test("an approved skill asks for its value and starts the task", async () => {
  view();
  useUi.getState().setPaletteOpen(true);
  await screen.findByRole("option", { name: /Search YouTube/ });
  expect(screen.queryByRole("option", { name: /Unchecked/ })).toBeNull();
  await userEvent.type(screen.getByRole("combobox"), "youtube{Enter}");
  expect(screen.getByRole("button", { name: "Do it" })).toBeDisabled();
  await userEvent.type(screen.getByLabelText("Value 1"), "lofi beats{Enter}");
  await waitFor(() => expect(sent).toContainEqual(expect.objectContaining({ type: "start_task", conversation_id: "c1", goal: "search YouTube for lofi beats" })));
});
