import { useEffect, useRef, useState } from "react";
import { cn } from "../../ui/cn";
import { AppearanceSection } from "./AppearanceSection";
import { BrowserSection } from "./BrowserSection";
import { ImagesSection } from "./ImagesSection";
import { LearningSection } from "./LearningSection";
import { LocalModelSection } from "./LocalModelSection";
import { MemorySection } from "./MemorySection";
import { ModeSection } from "./ModeSection";
import { PermissionsSection } from "./PermissionsSection";
import { ProvidersSection } from "./ProvidersSection";
import { RolesSection } from "./RolesSection";
import { sectionId } from "./Section";
import { ToolsSection } from "./ToolsSection";
import { UsageSection } from "./UsageSection";
import { useSettings } from "./useSettings";
import { VoiceSection } from "./VoiceSection";

const SECTIONS = ["Mode", "Providers", "Models", "Local model", "Permissions", "Computer control", "Browser", "Voice",
  "Images", "Learning", "Memory", "Usage", "Appearance"];

/** The page is long: links to its sections, with the one being read marked. */
function SectionLinks() {
  const [current, setCurrent] = useState(SECTIONS[0]);
  const chosen = useRef(0); // when a link was last clicked: the short last sections never reach the line themselves
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const seen = new IntersectionObserver((entries) => {
      const now = entries.find((e) => e.isIntersecting);
      if (now && Date.now() - chosen.current > 800) setCurrent(SECTIONS.find((s) => sectionId(s) === now.target.id) ?? SECTIONS[0]);
    }, { rootMargin: "-20% 0px -80% 0px" }); // whichever crosses a line near the top
    SECTIONS.forEach((s) => {
      const el = document.getElementById(sectionId(s));
      if (el) seen.observe(el);
    });
    return () => seen.disconnect();
  }, []);
  return (
    <nav aria-label="Settings sections" className="sticky top-10 hidden w-36 shrink-0 self-start lg:block">
      <ul className="space-y-0.5 border-l border-hairline">
        {SECTIONS.map((s) => (
          <li key={s}>
            <a href={`#${sectionId(s)}`} aria-current={current === s ? "true" : undefined}
              onClick={(e) => { // no "#…" left in the address: the app's screens don't live there
                e.preventDefault();
                chosen.current = Date.now();
                setCurrent(s);
                const el = document.getElementById(sectionId(s));
                el?.scrollIntoView?.({ block: "start" });
                el?.focus({ preventScroll: true });
              }}
              className={cn("-ml-px block border-l py-1 pl-3 text-[12.5px]",
                current === s ? "border-accent font-medium text-ink" : "border-transparent text-muted hover:text-ink")}>
              {s}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}

export function SettingsView() {
  const { data: settings, error } = useSettings();
  return (
    <div className="h-full overflow-y-auto bg-paper">
      <div className="mx-auto flex max-w-5xl justify-center gap-10 px-10 py-10">
        {settings && <SectionLinks />}
        <div className="min-w-0 max-w-3xl flex-1">
          <h1 className="mb-3 font-display text-[44px] leading-tight">Settings</h1>
          {error && <p role="alert" className="mt-4 text-accent-ink">Settings couldn't be loaded. {error.message}</p>}
          {settings && (
            <>
              <ModeSection settings={settings} />
              <ProvidersSection settings={settings} />
              <RolesSection settings={settings} />
              <LocalModelSection settings={settings} />
              <PermissionsSection />
              <ToolsSection />
              <BrowserSection settings={settings} />
              <VoiceSection settings={settings} />
              <ImagesSection settings={settings} />
              <LearningSection settings={settings} />
              <MemorySection settings={settings} />
              <UsageSection />
              <AppearanceSection />
            </>
          )}
        </div>
      </div>
    </div>
  );
}
