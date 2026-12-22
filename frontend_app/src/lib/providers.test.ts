import { completeUrl, switchedText } from "./providers";

test.each([
  ["localhost:1234", "http://localhost:1234/v1"], ["http://127.0.0.1:1234/", "http://127.0.0.1:1234/v1"], ["192.168.1.5:8000", "http://192.168.1.5:8000/v1"],
  ["mybox:8000", "http://mybox:8000/v1"], ["api.example.com", "https://api.example.com/v1"], ["https://x.example/openai/v1/", "https://x.example/openai/v1"],
  ["http://127.0.0.1:1234/v1", "http://127.0.0.1:1234/v1"], ["", ""], ["ftp://x", "ftp://x"],
])("%s → %s", (typed, full) => expect(completeUrl(typed)).toBe(full));

test("a switch is told in names, or models when it's the same provider", () => {
  expect(switchedText("gemini:a", "local:b")).toBe("Gemini was unavailable, so the model on this PC answered instead.");
  expect(switchedText("groq:big", "groq:small")).toBe("Big was unavailable, so small answered instead.");
});
