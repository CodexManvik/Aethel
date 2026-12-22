import { Children, useRef, useState } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Copy } from "lucide-react";
import { inkWords } from "./inkWords";

function CodeBlock({ children }: { children?: React.ReactNode }) {
  const ref = useRef<HTMLPreElement>(null);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText((ref.current?.textContent ?? "").replace(/\n$/, ""));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* no clipboard here: the text can still be selected */
    }
  };
  return (
    <div className="group relative mb-3 last:mb-0">
      <pre ref={ref} tabIndex={0} className="overflow-x-auto rounded-lg border border-hairline bg-paper p-3 pr-11 font-mono text-[13px] leading-5 [&_code]:bg-transparent [&_code]:p-0 [&_code]:text-[13px]">
        {children}
      </pre>
      <button type="button" aria-label={copied ? "Copied" : "Copy code"} title="Copy code" onClick={() => void copy()}
        className="absolute top-2 right-2 grid size-7 place-items-center rounded-md border border-hairline bg-paper text-muted opacity-0 transition-opacity hover:text-ink focus-visible:opacity-100 group-hover:opacity-100">
        {copied ? <Check size={13} /> : <Copy size={13} />}
      </button>
    </div>
  );
}

const heading = "mt-5 mb-2 font-display leading-tight text-ink first:mt-0";
const align = (style?: React.CSSProperties) => (style?.textAlign ? { textAlign: style.textAlign } : undefined);

// Each renderer drops react-markdown's `node` prop so it never reaches the DOM.
const components: Components = {
  p: ({ node: _n, ...props }) => <p className="mb-3 last:mb-0" {...props} />,
  a: ({ node: _n, ...props }) =>
    props.title === "cite" ? ( // a footnote: citeText marks the [n] it turned into links
      <sup className="mx-px font-sans text-[0.7em]">
        <a className="text-accent-ink no-underline hover:underline" target="_blank" rel="noreferrer" href={props.href}
          aria-label={`Source ${Children.toArray(props.children).join("")}`}>{props.children}</a>
      </sup>
    ) : (
      <a className="text-accent-ink underline decoration-accent/40 underline-offset-2" target="_blank" rel="noreferrer" {...props} />
    ),
  // A reply sits under the page's own headings, so its levels start lower.
  h1: ({ node: _n, ...props }) => <h3 className={`${heading} text-[25px]`} {...props} />,
  h2: ({ node: _n, ...props }) => <h3 className={`${heading} text-[22px]`} {...props} />,
  h3: ({ node: _n, ...props }) => <h4 className={`${heading} text-[19px]`} {...props} />,
  h4: ({ node: _n, ...props }) => <h5 className="mt-4 mb-1.5 font-semibold text-ink first:mt-0" {...props} />,
  h5: ({ node: _n, ...props }) => <h6 className="mt-4 mb-1.5 font-semibold text-ink first:mt-0" {...props} />,
  h6: ({ node: _n, ...props }) => <h6 className="mt-4 mb-1.5 font-semibold text-muted first:mt-0" {...props} />,
  ul: ({ node: _n, className, ...props }) => (
    <ul className={`mb-3 last:mb-0 ${className?.includes("contains-task-list") ? "list-none pl-1" : "list-disc pl-5"}`} {...props} />
  ),
  ol: ({ node: _n, ...props }) => <ol className="mb-3 list-decimal pl-5 last:mb-0" {...props} />,
  blockquote: ({ node: _n, ...props }) => <blockquote className="mb-3 border-l-2 border-hairline pl-4 text-muted italic last:mb-0" {...props} />,
  hr: () => <hr className="my-5 border-hairline" />,
  code: ({ node: _n, ...props }) => <code className="rounded bg-well px-1 py-0.5 font-mono text-[0.85em]" {...props} />,
  pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  table: ({ node: _n, ...props }) => (
    <div className="mb-3 overflow-x-auto last:mb-0" tabIndex={0} role="region" aria-label="Table">
      <table className="w-full border-collapse font-sans text-[13.5px] leading-5" {...props} />
    </div>
  ),
  th: ({ node: _n, style, ...props }) => <th className="border-b border-muted/50 px-3 py-1.5 text-left font-medium text-ink first:pl-0" style={align(style)} {...props} />,
  td: ({ node: _n, style, ...props }) => <td className="border-b border-hairline px-3 py-1.5 align-top first:pl-0" style={align(style)} {...props} />,
  // A picture named in a reply would be fetched from wherever it says: show what it is instead.
  img: ({ alt, src }) => (typeof src === "string" && /^https?:/.test(src)
    ? <a className="text-accent-ink underline underline-offset-2" target="_blank" rel="noreferrer" href={src}>{alt || "picture"}</a> : <>{alt}</>),
};

const gfm: [typeof remarkGfm, { singleTilde: boolean }] = [remarkGfm, { singleTilde: false }]; // "~5 minutes" is not struck out

/** A reply's Markdown. While it's being written, each word settles in like ink. */
export function ReplyText({ text, writing = false }: { text: string; writing?: boolean }) {
  return <Markdown components={components} remarkPlugins={[gfm]} rehypePlugins={writing ? [inkWords] : []}>{text}</Markdown>;
}
