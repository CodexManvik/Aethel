import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { setSocketForTests } from "../../lib/session";
import { useSession } from "../../stores/session";
import { MessageList } from "./MessageList";
import { ReplyText } from "./ReplyText";

test("a table is a table, and ~ is left alone", () => {
  render(<ReplyText text={"| City | AQI |\n|---|--:|\n| Pune | ~90 |\n\nabout ~5 to ~6 minutes"} />);
  expect(screen.getByRole("cell", { name: "Pune" })).toBeInTheDocument();
  expect(screen.getByRole("cell", { name: "~90" })).toHaveStyle({ textAlign: "right" });
  expect(document.querySelector("del")).toBeNull();
});

test("a reply being written is formatted already, its words settle, and shown words keep their place", () => {
  const { rerender, container } = render(<ReplyText writing text={"**Hello** there `a b`"} />);
  expect(container.querySelector("strong")).toHaveTextContent("Hello");
  expect(container.querySelector("code .ink-word")).toBeNull();
  const word = [...container.querySelectorAll(".ink-word")].find((w) => w.textContent === "there")!;
  rerender(<ReplyText writing text={"**Hello** there `a b` friend"} />);
  expect(container.contains(word)).toBe(true);
});

test("code can be copied; a remote picture is only a link", async () => {
  const user = userEvent.setup();
  render(<ReplyText text={"```py\nprint(1)\n```\n\n![cat](https://x.example/track.png)"} />);
  await user.click(screen.getByRole("button", { name: "Copy code" }));
  expect(await navigator.clipboard.readText()).toBe("print(1)");
  expect(document.querySelector("img")).toBeNull();
  expect(screen.getByRole("link", { name: "cat" })).toBeInTheDocument();
});

test("a failed reply can be tried again, but only the last one", async () => {
  const sent: unknown[] = [];
  setSocketForTests({ send: (e) => void sent.push(e), subscribe: () => () => {}, onStatus: () => () => {} });
  const failed = (id: string) => ({ id, role: "assistant" as const, content: "", status: "error" as const, error: "Groq is busy." });
  useSession.getState().setConversation("c1", [
    { id: "u1", role: "user", content: "first", status: "complete" }, failed("a1"),
    { id: "u2", role: "user", content: "second", status: "complete" }, failed("a2")]);
  render(<QueryClientProvider client={new QueryClient()}><MessageList /></QueryClientProvider>);
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(sent).toEqual([expect.objectContaining({ type: "user_message", text: "second" })]));
  setSocketForTests(null);
});

test("the message box is ready to type in", async () => {
  const { PromptBox } = await import("./PromptBox");
  render(<PromptBox onSend={() => {}} onStop={() => {}} streaming={false} />);
  expect(screen.getByLabelText("Message")).toHaveFocus();
});
