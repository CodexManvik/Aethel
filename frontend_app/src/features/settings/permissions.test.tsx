import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Toaster } from "sonner";
import { ApiError } from "../../lib/api";
import { PermissionsSection, type PermissionsInfo } from "./PermissionsSection";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("../../lib/api", async (orig) => ({ ...(await orig<typeof import("../../lib/api")>()), api: apiMock }));

let now: PermissionsInfo;
let puts: unknown[];
let refuse: string | null;
beforeEach(() => {
  now = { read_paths: ["D:\\Notes"], write_paths: [], allowed_commands: ["git status"], always_refused: [{ what: ".env files", reason: "They hold passwords and keys." }],
    blocked_commands: ["rm -rf"], file: "C:\\x\\permissions.yaml", problem: null, task_running: false };
  puts = [];
  refuse = null;
  apiMock.mockReset().mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/reset")) { puts.push("reset"); return now; }
    if (init?.method === "PUT") {
      puts.push(JSON.parse(String(init.body)));
      if (refuse) throw new ApiError(422, refuse);
      now = { ...now, ...JSON.parse(String(init.body)) };
    }
    return now;
  });
});
const view = () => render(<QueryClientProvider client={new QueryClient()}><PermissionsSection /><Toaster /></QueryClientProvider>);

test("a folder is added with Enter and removed, each saved at once with the other lists", async () => {
  view();
  const read = await screen.findByRole("group", { name: "Folders I can read" });
  await userEvent.type(within(read).getByLabelText("Add to Folders I can read"), "D:\\Work{Enter}");
  expect(await within(read).findByText("D:\\Work")).toBeInTheDocument();
  expect(puts).toEqual([{ read_paths: ["D:\\Notes", "D:\\Work"], write_paths: [], allowed_commands: ["git status"] }]);
  await userEvent.click(within(read).getByRole("button", { name: "Remove D:\\Notes" }));
  await waitFor(() => expect(within(read).queryByText("D:\\Notes")).toBeNull());
});

test("what can't be allowed says why, and what was typed stays", async () => {
  refuse = "C:\\Windows can't be allowed.";
  view();
  const write = await screen.findByRole("group", { name: "Folders I can change" });
  const input = within(write).getByLabelText("Add to Folders I can change");
  await userEvent.type(input, "C:\\Windows{Enter}");
  expect(await screen.findByText(refuse)).toBeInTheDocument();
  expect(input).toHaveValue("C:\\Windows");
  expect(within(write).getByText("Nothing, so I always ask.")).toBeInTheDocument();
});

test("reset asks first; a broken file is explained; what's always refused is listed", async () => {
  now.problem = "permissions.yaml couldn't be read, so I ask before everything.";
  view();
  expect(await screen.findByRole("alert")).toHaveTextContent("couldn't be read");
  expect(screen.getByText(".env files")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Reset to defaults…" }));
  expect(puts).toEqual([]);
  await userEvent.click(screen.getByRole("button", { name: "Yes, reset" }));
  await waitFor(() => expect(puts).toEqual(["reset"]));
});
