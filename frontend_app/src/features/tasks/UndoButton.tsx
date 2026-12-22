import { useState } from "react";
import { Undo2 } from "lucide-react";
import { toast } from "sonner";
import { why } from "../../lib/providers";
import { Button } from "../../ui/Button";
import { rollbackTask } from "./taskActions";

/** Which steps "Undo file changes" can restore. */
export const changesFiles = (step: { tool: string; ok: boolean | null }) => step.ok === true && /^fs_write$|_save$/.test(step.tool);

export function UndoButton({ taskId }: { taskId: string }) {
  const [busy, setBusy] = useState(false);
  const undo = async () => {
    setBusy(true);
    try {
      const n = await rollbackTask(taskId);
      toast(n ? `Undid ${n} file change${n === 1 ? "" : "s"}.` : "Nothing left to undo.");
    } catch (e) {
      toast.error(`Couldn't undo. ${why(e)}`);
    } finally {
      setBusy(false);
    }
  };
  return <Button disabled={busy} onClick={() => void undo()}><Undo2 size={13} /> Undo file changes</Button>;
}
