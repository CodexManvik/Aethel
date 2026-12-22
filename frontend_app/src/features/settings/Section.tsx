import type { ReactNode } from "react";

/** Where the list of sections beside Settings links to: "Local model" → "settings-local-model". */
export const sectionId = (title: string) => `settings-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;

export function Section({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <section id={sectionId(title)} aria-label={title} tabIndex={-1} className="scroll-mt-4 border-t border-hairline py-8 outline-none first:border-t-0">
      <h2 className="font-display text-[26px] leading-tight text-ink">{title}</h2>
      {description && <p className="mt-1.5 max-w-xl font-voice text-[15px] text-muted">{description}</p>}
      <div className="mt-4 divide-y divide-hairline">{children}</div>
    </section>
  );
}
