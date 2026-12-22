import { memo } from "react";
import type { UiMessage } from "../../stores/session";
import { useUi } from "../../stores/ui";
import { DevelopingPhoto } from "../images/DevelopingPhoto";
import { ActivityLine } from "./ActivityLine";
import { SourceList, citeText } from "./Citations";
import { RecallFooter } from "./RecallFooter";
import { ReplyText } from "./ReplyText";

/** Memoised: a reply being written redraws the list on every word, and the finished ones needn't be parsed again. */
export const PersonaMessage = memo(function PersonaMessage({ message, onRetry }: { message: UiMessage; onRetry?: (failedId: string) => void }) {
  const setScreen = useUi((s) => s.setScreen);
  return (
    <div className="max-w-[78%] font-voice text-[17px] leading-[1.55] text-ink-2">
      {message.status === "streaming" ? (
        message.content ? (
          <ReplyText text={message.content} writing />
        ) : (
          <span aria-label="Aethel is writing" className="inline-flex gap-1 pt-2">
            <span className="breathe size-1.5 rounded-full bg-faint" />
            <span className="breathe size-1.5 rounded-full bg-faint [animation-delay:200ms]" />
            <span className="breathe size-1.5 rounded-full bg-faint [animation-delay:400ms]" />
          </span>
        )
      ) : (
        message.content && (
          <ReplyText text={message.sources ? citeText(message.content, message.sources) : message.content} />
        )
      )}
      {message.images?.map((photo) => <DevelopingPhoto key={photo.id} photo={photo} />)}
      {message.status === "streaming" && message.activity && <ActivityLine text={message.activity} />}
      {message.status !== "streaming" && message.sources && <SourceList sources={message.sources} />}
      {message.status === "stopped" && <p className="mt-1 font-sans text-[12px] text-faint">stopped</p>}
      {message.recalled && message.status !== "streaming" && <RecallFooter recalled={message.recalled} />}
      {message.status === "error" && (
        <div className="mt-1 flex flex-wrap items-center gap-3 font-sans">
          <p role="alert" className="text-[13px] text-accent-ink">
            {message.error ?? "Something went wrong."}
          </p>
          {message.errorCode === "no_provider" && (
            <button type="button" className="text-[12.5px] text-muted underline underline-offset-2 hover:text-ink" onClick={() => setScreen("settings")}>
              Open settings
            </button>
          )}
          {onRetry && message.errorCode !== "no_provider" && (
            <button type="button" className="text-[12.5px] text-muted underline underline-offset-2 hover:text-ink" onClick={() => onRetry(message.id)}>
              Try again
            </button>
          )}
        </div>
      )}
    </div>
  );
});
