/** A step's line where there's little room: a long path keeps its end, which is the part that tells files apart. */
export function shortSummary(summary: string): string {
  if (summary.length <= 40 || !/^([a-z]:[\\/]|\\\\|\/)[^\n"<>|]*$/i.test(summary)) return summary;
  const sep = summary.includes("\\") ? "\\" : "/";
  return `…${sep}${summary.split(sep).filter(Boolean).slice(-2).join(sep)}`;
}
