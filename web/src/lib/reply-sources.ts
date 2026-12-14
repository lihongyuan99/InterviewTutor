/** Sources are accepted only from a server observation or its exact legacy footer. */

export type ReplySource = { title: string; url: string; host: string };
export type ReplySearchReport = {
  provider: "magpie";
  status: "found" | "empty" | "failed" | "cached";
  source_count: number;
  sources?: ReplySource[];
};

function publicSource(value: unknown): ReplySource | undefined {
  if (!value || typeof value !== "object") return;
  const source = value as { title?: unknown; url?: unknown };
  if (typeof source.title !== "string" || typeof source.url !== "string"
      || source.url.length > 2048 || /[<>\s\\]/u.test(source.url)) return;
  try {
    const url = new URL(source.url);
    const host = url.hostname.replace(/\.$/, "");
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password
        || (url.port && !["80", "443"].includes(url.port))
        || !host.includes(".") || !/^[a-z0-9.-]+$/i.test(host)
        || /\.(?:local|localhost|internal|test|lan|example)$/i.test(host)
        || /^\d+(?:\.\d+){3}$/.test(host)) return;
    return { title: source.title.trim().slice(0, 140) || host, url: source.url, host };
  } catch { return; }
}

export function observedWebSearch(value: unknown): ReplySearchReport | undefined {
  if (!value || typeof value !== "object") return;
  const report = value as Partial<ReplySearchReport>;
  const count = report.source_count;
  if (report.provider !== "magpie" || !Number.isInteger(count) || count > 12) return;
  if (report.status === "found" || report.status === "cached") {
    if (count <= 0) return;
  } else if ((report.status !== "empty" && report.status !== "failed") || count !== 0) {
    return;
  }
  const sources = count && Array.isArray(report.sources) && report.sources.length === count
    ? report.sources.map(publicSource) : [];
  const verified = sources.length === count && count > 0 && sources.every(Boolean)
    && new Set(sources.map((item) => item.url)).size === count ? sources as ReplySource[] : undefined;
  return { provider: "magpie", status: report.status, source_count: count, sources: verified };
}

const FOOTER = "\n\nMagpie 网页来源：\n\n";
const SOURCE_LINE = /^- \[来源 (\d+) · ([a-z0-9.-]+)\]\(<(https?:\/\/[^<>\s]+)>\)$/u;

function exactFooter(content: string, count: number) {
  const index = content.lastIndexOf(FOOTER);
  if (index <= 0) return;
  const lines = content.slice(index + FOOTER.length).trimEnd().split("\n");
  if (lines.length !== count) return;
  const sources: ReplySource[] = [];
  const seen = new Set<string>();
  for (const [i, line] of lines.entries()) {
    const match = SOURCE_LINE.exec(line);
    if (!match || match[1] !== String(i + 1)) return;
    const parsed = publicSource({ title: match[2], url: match[3] });
    if (!parsed || parsed.host !== match[2].replace(/\.$/, "") || seen.has(parsed.url)) return;
    sources.push(parsed);
    seen.add(parsed.url);
  }
  return { body: content.slice(0, index), sources };
}

export type ReplySourceView = {
  body: string;
  sources: ReplySource[];
  legacy?: { markdown: string; count: number };
};

export function replySourceView(content: string, report?: ReplySearchReport, recognizeOldHistory = false): ReplySourceView {
  if (!report) {
    // Safely de-clutter an old backend-shaped footer without treating it as
    // evidence. Preserve its exact raw Markdown and keep every URL reachable.
    const index = recognizeOldHistory ? content.lastIndexOf(FOOTER) : -1;
    if (index > 0) {
      const footerMarkdown = content.slice(index + 2);
      const count = content.slice(index + FOOTER.length).trimEnd().split("\n").length;
      const footer = count > 0 && count <= 12 ? exactFooter(content, count) : undefined;
      if (footer) return { body: footer.body, sources: [], legacy: { markdown: footerMarkdown, count } };
    }
    return { body: content, sources: [] };
  }
  if (!["found", "cached"].includes(report.status)) return { body: content, sources: [] };
  const footer = exactFooter(content, report.source_count);
  if (!report.sources?.length) return footer ?? { body: content, sources: [] };
  // Only strip the backend-owned bytes when all exact URLs correspond, in order.
  const same = footer?.sources.every((source, i) => source.url === report.sources[i].url);
  return { body: same ? footer.body : content, sources: report.sources };
}

/** Do not flash a partial raw footer while the backend is sending its final delta. */
export function pendingReplyBody(body: string, report?: ReplySearchReport): string {
  if (!report?.sources?.length || !["found", "cached"].includes(report.status)) return body;
  const index = body.lastIndexOf(FOOTER);
  if (index <= 0) return body;
  const expected = FOOTER + report.sources.map((source, i) =>
    `- [来源 ${i + 1} · ${new URL(source.url).hostname}](<${source.url}>)`).join("\n");
  return expected.startsWith(body.slice(index)) ? body.slice(0, index) : body;
}
