import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApiError } from "../../lib/api";
import { useUi } from "../../stores/ui";
import { FirstRun, type Setup } from "./FirstRun";

const apiMock = vi.hoisted(() => vi.fn());
const saveKey = vi.hoisted(() => vi.fn());
vi.mock("../../lib/api", async (orig) => ({ ...(await orig<typeof import("../../lib/api")>()), api: apiMock }));
vi.mock("../../lib/keys", () => ({ saveKey }));

let onboarded: boolean, setup: Setup | null, uses: unknown[], patches: unknown[], fail: string | null;
beforeEach(() => {
  onboarded = false; uses = []; patches = []; fail = null;
  setup = { onboarded: false, ready: false, has_cloud_key: false, servers: [], gguf_files: [], llama_server: false, personas: [] };
  saveKey.mockReset().mockResolvedValue(undefined);
  apiMock.mockReset().mockImplementation(async (path: string, init?: RequestInit) => {
    if (path === "/api/settings") {
      if (init?.method === "PATCH") patches.push(JSON.parse(String(init.body)));
      return { onboarded: onboarded || patches.length > 0 };
    }
    if (path === "/api/setup") { if (!setup) throw new ApiError(500, "no"); return setup; }
    if (path === "/api/setup/use") {
      if (fail) throw new ApiError(502, fail);
      uses.push(JSON.parse(String(init!.body)));
      return { model: "the-model" };
    }
    return {};
  });
});
const view = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><FirstRun><p>the app</p></FirstRun></QueryClientProvider>);

test("someone already set up goes straight in", async () => {
  onboarded = true;
  view();
  expect(await screen.findByText("the app")).toBeInTheDocument();
  expect(apiMock).not.toHaveBeenCalledWith("/api/setup");
});

test("an install from before these screens is marked as set up, once", async () => {
  setup!.ready = true;
  view();
  expect(await screen.findByText("the app")).toBeInTheDocument();
  await waitFor(() => expect(patches).toEqual([{ onboarded: true }]));
});

test("when it can't tell, the app is shown", async () => {
  setup = null;
  view();
  expect(await screen.findByText("the app")).toBeInTheDocument();
});

test("a key is checked and used, then the app opens", async () => {
  view();
  await userEvent.click(await screen.findByRole("button", { name: "Begin" }));
  expect(screen.getByRole("heading", { name: "How should I think?" })).toHaveFocus();
  fail = "Groq didn't accept that key.";
  await userEvent.type(screen.getByLabelText("Groq API key"), "bad{Enter}");
  expect(await screen.findByRole("alert")).toHaveTextContent("didn't accept");
  expect(saveKey.mock.calls).toEqual([["groq", "bad"], ["groq", null]]); // it isn't kept
  fail = null;
  setup!.ready = true; // from here on the backend could answer: the screens must not vanish
  await userEvent.click(screen.getByRole("radio", { name: "Gemini" }));
  await userEvent.click(screen.getByRole("button", { name: "Check and use" }));
  expect(await screen.findByText(/Ready to use the-model/)).toBeInTheDocument();
  expect(uses).toEqual([{ kind: "cloud", provider: "gemini" }]);
  await userEvent.click(screen.getByRole("button", { name: "Continue" }));
  await userEvent.click(screen.getByRole("button", { name: "Stay with Aethel" }));
  expect(patches).toEqual([]);
  await userEvent.click(screen.getByRole("button", { name: "Start talking" }));
  expect(await screen.findByText("the app")).toBeInTheDocument();
  await waitFor(() => expect(patches).toEqual([{ onboarded: true }]));
});

test("a model server that's running is offered", async () => {
  setup!.servers = [{ id: "ollama", name: "Ollama", url: "u", models: ["a", "b"] }];
  view();
  await userEvent.click(await screen.findByRole("button", { name: "Begin" }));
  await userEvent.click(screen.getByRole("button", { name: /On this PC/ }));
  await userEvent.selectOptions(await screen.findByLabelText("Ollama model"), "b");
  await userEvent.click(screen.getByRole("button", { name: "Use it" }));
  expect(await screen.findByText(/Ready to use/)).toBeInTheDocument();
  expect(uses).toEqual([{ kind: "server", provider: "ollama", model: "b" }]);
});

test("it can be skipped, and a companion made instead", async () => {
  const first = view();
  await userEvent.click(await screen.findByRole("button", { name: "Skip setup" }));
  expect(await screen.findByText("the app")).toBeInTheDocument();
  first.unmount();
  patches = [];
  view();
  await userEvent.click(await screen.findByRole("button", { name: "Begin" }));
  await userEvent.click(screen.getByRole("button", { name: "Later" }));
  await userEvent.click(screen.getByRole("button", { name: "Make my own companion" }));
  expect(await screen.findByText("the app")).toBeInTheDocument();
  expect(useUi.getState().screen).toBe("personas");
});
