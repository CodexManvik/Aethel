import { useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { useSettings, useUpdateSettings } from "../settings/useSettings";
import { Onboarding } from "./Onboarding";

export interface LocalServer {
  id: string;
  name: string;
  url: string;
  models: string[];
}

export interface Setup {
  onboarded: boolean;
  ready: boolean;
  has_cloud_key: boolean;
  servers: LocalServer[];
  gguf_files: string[];
  llama_server: boolean;
  personas: string[];
}

/** Shows the first-run screens instead of the app, once, when nothing here could answer a message yet. Boot has already
 * handed the saved keys to the backend by now, so "no key" means there is none. Any doubt shows the app. */
export function FirstRun({ children }: { children: ReactNode }) {
  const [done, setDone] = useState(false);
  const { data: settings, isError } = useSettings();
  const { mutate: update } = useUpdateSettings();
  const isNew = settings?.onboarded === false && !done;
  const { data: setup, isError: noSetup } = useQuery({
    queryKey: ["setup"], queryFn: () => api<Setup>("/api/setup"), enabled: isNew, retry: false,
  });
  const [showing, setShowing] = useState(false); // once begun it stays until it's finished, though a key makes it "ready"
  const ready = setup?.ready;
  useEffect(() => {
    if (!isNew || showing) return;
    if (ready === false) setShowing(true);
    else if (ready) update({ onboarded: true }); // set up before these screens existed
  }, [isNew, ready, showing, update]);

  if (showing && !done) {
    return <Onboarding onDone={() => { setDone(true); update({ onboarded: true }); }} />;
  }
  const deciding = !done && ((!settings && !isError) || (isNew && (setup === undefined ? !noSetup : ready === false)));
  return deciding ? <div className="flex-1" aria-busy="true" /> : <>{children}</>;
}
