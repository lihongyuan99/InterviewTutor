import { useId, useMemo, useRef } from "react";
import { ChevronDown, ExternalLink, Link2 } from "lucide-react";
import type { ReplySourceView } from "../../lib/reply-sources";
import { MarkdownPreview } from "./MarkdownPreview";

export function TutorReplySources({ body, sources, legacy, textOnlySources = false }: ReplySourceView & { textOnlySources?: boolean }) {
  const details = useRef<HTMLDetailsElement>(null);
  const rows = useRef<Record<number, HTMLAnchorElement>>({});
  const id = useId();
  const citationControls = useMemo(() => sources.length ? {
    titles: sources.map((source) => source.title),
    onJump(index: number) {
      if (!details.current) return;
      details.current.open = true;
      rows.current[index]?.focus();
    },
  } : undefined, [sources]);

  return <>
    {body && <MarkdownPreview content={body} className="chat-reading-body" tutorCitations={citationControls} sourceOnly={textOnlySources} />}
    {sources.length > 0 && (
      <details className="chat-sources" ref={details}>
        <summary aria-controls={id}>
          <Link2 size={14} aria-hidden="true" />
          <span>来源 {sources.length}</span>
          <ChevronDown size={13} className="chat-source-chevron" aria-hidden="true" />
        </summary>
        <ol id={id} className="chat-source-list">
          {sources.map((source, i) => (
            <li key={source.url}>
              <a href={source.url} target="_blank" rel="noopener noreferrer" title={source.title}
                ref={(element) => { if (element) rows.current[i + 1] = element; else delete rows.current[i + 1]; }}>
                <span className="chat-source-index" aria-hidden="true">{i + 1}</span>
                <span className="chat-source-info">
                  <strong>{source.title}</strong>
                  {source.title !== source.host && <small>{source.host}</small>}
                </span>
                <ExternalLink size={13} aria-hidden="true" />
              </a>
            </li>
          ))}
        </ol>
      </details>
    )}
    {legacy && (
      <details className="chat-sources chat-sources-legacy">
        <summary>
          <Link2 size={14} aria-hidden="true" />
          <span>原回复链接 · {legacy.count}</span>
          <ChevronDown size={13} className="chat-source-chevron" aria-hidden="true" />
        </summary>
        <p className="chat-legacy-notice">旧回复没有可核验的来源记录。以下保留原有链接。</p>
        <MarkdownPreview content={legacy.markdown} className="chat-reading-body chat-legacy-links" />
      </details>
    )}
  </>;
}
