interface Node {
  type: string;
  tagName?: string;
  value?: string;
  children?: Node[];
  properties?: Record<string, unknown>;
}

/** A rehype plugin: every word of the text becomes its own span, so new ones "settle" in. The spans keep their place as
 * the reply grows, so a word already shown isn't animated again. Code is left as it is. */
export function inkWords() {
  const walk = (node: Node) => {
    if (!node.children || node.tagName === "pre" || node.tagName === "code") return;
    node.children = node.children.flatMap((child): Node[] => {
      if (child.type !== "text") {
        walk(child);
        return [child];
      }
      return (child.value ?? "").split(/(\s+)/).filter(Boolean).map((part) =>
        /^\s+$/.test(part) ? { type: "text", value: part }
          : { type: "element", tagName: "span", properties: { className: ["ink-word"] }, children: [{ type: "text", value: part }] });
    });
  };
  return (tree: unknown) => walk(tree as Node);
}
