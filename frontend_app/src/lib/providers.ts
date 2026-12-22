const NAMES: Record<string, string> = { groq: "Groq", gemini: "Gemini", openrouter: "OpenRouter", local: "the model on this PC" };

/** A route's label ("groq:openai/gpt-oss-120b") in words. Two routes of the same provider are told apart by model. */
export function switchedText(from: string, to: string): string {
  const [a, b] = [from, to].map((label) => {
    const at = label.indexOf(":");
    const id = at < 0 ? label : label.slice(0, at);
    return { id, name: NAMES[id] ?? id.replace(/-/g, " "), model: at < 0 ? "" : label.slice(at + 1) };
  });
  const [x, y] = a.id === b.id && a.model !== b.model ? [a.model, b.model] : [a.name, b.name];
  const text = `${x} was unavailable, so ${y} answered instead.`;
  return text[0].toUpperCase() + text.slice(1);
}

/** What was typed for an OpenAI-compatible server, completed: "localhost:1234" → "http://localhost:1234/v1". A path that
 * was given is kept, since some servers keep their API somewhere else. */
export function completeUrl(typed: string): string {
  let text = typed.trim();
  if (!text) return "";
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(text)) {
    const near = /^(localhost|\[|\d{1,3}(\.\d{1,3}){3}|[^./:]+(:|\/|$)|[^/:]+\.local\b)/i.test(text);
    text = `${near ? "http" : "https"}://${text}`;
  }
  try {
    const url = new URL(text);
    if (!/^https?:$/.test(url.protocol)) return text;
    return url.pathname === "/" && !url.search ? `${url.origin}/v1` : text.replace(/\/+$/, "");
  } catch {
    return text; // the server says what's wrong with it
  }
}

// What a provider's models are usually for: a guess the user can untick, the same one the setup screen makes.
export const thinksFirst = (model: string) =>
  ["gpt-oss", "qwen3", "deepseek-r1", "gemma-4", "gemma4", "gemini-2.5", "gemini-3"].some((m) => model.toLowerCase().includes(m));

export const why = (e: unknown) => (e instanceof Error && e.message ? e.message : "That didn't work.");
