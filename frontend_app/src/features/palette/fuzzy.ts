/** How well `query` fits `text`: its letters in order, better when they run together or start words. null: it doesn't. */
export function score(query: string, text: string): number | null {
  const q = query.toLowerCase().replace(/\s+/g, ""), t = text.toLowerCase();
  if (!q) return 0;
  const whole = t.indexOf(query.toLowerCase().trim());
  if (whole >= 0) return 1000 - whole * 2 - t.length + (whole === 0 || /\W/.test(t[whole - 1]) ? 200 : 0);
  let total = 0, from = 0, run = 0;
  for (const letter of q) {
    const at = t.indexOf(letter, from);
    if (at < 0) return null;
    run = at === from && from > 0 ? run + 1 : 0;
    total += 1 + run * 4 + (at === 0 || /\W/.test(t[at - 1]) ? 6 : 0) - Math.min(at - from, 10) * 0.5;
    from = at + 1;
  }
  return total - t.length * 0.05;
}

export function rank<T extends { id: string; label: string; words?: string }>(items: T[], query: string, recent: string[]): T[] {
  const lately = (id: string) => (recent.includes(id) ? recent.length - recent.indexOf(id) : 0);
  if (!query.trim()) return [...items].sort((a, b) => lately(b.id) - lately(a.id));
  return items
    .map((item) => {
      const label = score(query, item.label);
      const words = item.words ? score(query, item.words) : null;
      const best = Math.max(label ?? -Infinity, words === null ? -Infinity : words - 100);
      return { item, best: best + lately(item.id) };
    })
    .filter((r) => r.best > -Infinity)
    .sort((a, b) => b.best - a.best)
    .map((r) => r.item);
}

const KEY = "aethel_palette_recent";
const KEEP = 6;

export function recents(): string[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(saved) ? saved.filter((s): s is string => typeof s === "string").slice(0, KEEP) : [];
  } catch {
    return [];
  }
}

export function remember(id: string): void {
  try {
    localStorage.setItem(KEY, JSON.stringify([id, ...recents().filter((r) => r !== id)].slice(0, KEEP)));
  } catch {
    /* storage unavailable */
  }
}
