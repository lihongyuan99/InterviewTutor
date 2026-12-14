type Node = { type: string; value?: string; children?: Node[]; data?: Record<string, unknown> };

const ignored = new Set(["code", "inlineCode", "html", "math", "inlineMath", "link", "linkReference", "image", "imageReference"]);
const citation = /\[((?:[1-9]\d?\s*[,，、]\s*)*[1-9]\d?)\]/g;

/** Transform only text nodes, never Markdown link labels, code, math, or raw HTML. */
export function remarkTutorCitations({ count }: { count: number }) {
  return (tree: Node) => {
    function visit(parent: Node) {
      if (!parent.children?.length || ignored.has(parent.type)) return;
      parent.children = parent.children.flatMap((node): Node[] => {
        if (node.type !== "text" || !node.value) {
          visit(node);
          return [node];
        }
        const out: Node[] = [];
        let cursor = 0;
        for (const match of node.value.matchAll(citation)) {
          const refs = match[1].split(/[,，、]/).map(Number);
          if (refs.some((ref) => ref < 1 || ref > count)) continue;
          const start = match.index ?? 0;
          if (start > cursor) out.push({ type: "text", value: node.value.slice(cursor, start) });
          refs.forEach((ref) => out.push({
            type: "tutorCitation",
            data: {
              hName: "span",
              hProperties: { "data-tutor-source-index": ref },
              hChildren: [{ type: "text", value: String(ref) }],
            },
          }));
          cursor = start + match[0].length;
        }
        if (!out.length) return [node];
        if (cursor < node.value.length) out.push({ type: "text", value: node.value.slice(cursor) });
        return out;
      });
    }
    visit(tree);
  };
}
