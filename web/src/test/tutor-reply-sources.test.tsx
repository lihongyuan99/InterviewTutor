import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { TutorReplySources } from "../app/components/TutorReplySources";
import { observedWebSearch, pendingReplyBody, replySourceView } from "../lib/reply-sources";

const pages = [
  { title: "SQLite FTS5 Extension", url: "https://www.sqlite.org/fts5.html" },
  { title: "SQLite Release History", url: "https://sqlite.org/changes.html" },
  { title: "中文标题示例", url: "https://docs.python.org/3/library/sqlite3.html" },
  { title: "GitHub SQLite", url: "https://github.com/sqlite/sqlite" },
];
const footer = "\n\nMagpie 网页来源：\n\n" + pages.map((item, i) =>
  `- [来源 ${i + 1} · ${new URL(item.url).hostname}](<${item.url}>)`).join("\n");
const report = (options = {}) => observedWebSearch({ provider: "magpie", status: "found", source_count: 4, ...options });

describe("verified tutor citations", () => {
  it("removes only a matching fallback footer and reveals the requested verified source by keyboard", async () => {
    const text = "第一条 \\[1\\]，组合[1，2]，重复[2]，未知[99]。\n\n行内代码 `[1]`。\n\n```txt\n[2]\n```\n\n[普通链接 [1]](https://www.sqlite.org/faq.html)";
    const view = replySourceView(text + footer, report({ sources: pages }));
    expect(view.body).toBe(text);
    const user = userEvent.setup();
    const { container } = render(<TutorReplySources {...view} />);
    const one = screen.getAllByRole("button", { name: "查看来源 1：SQLite FTS5 Extension" });
    expect(one).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "查看来源 2：SQLite Release History" })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: /查看来源 99/ })).toBeNull();
    expect(container.querySelector("code")).toHaveTextContent("[1]");
    expect(screen.getByRole("link", { name: "普通链接 [1]" })).toHaveAttribute("href", "https://www.sqlite.org/faq.html");
    const summary = screen.getByText("来源 4");
    const disclosure = summary.closest("details")!;
    expect(disclosure.open).toBe(false);
    one[0].focus();
    await user.keyboard("{Enter}");
    expect(disclosure.open).toBe(true);
    expect(within(disclosure).getByRole("link", { name: /SQLite FTS5 Extension/ })).toHaveFocus();
    expect(within(disclosure).getByRole("link", { name: /SQLite FTS5 Extension/ })).toHaveAttribute("href", pages[0].url);
    expect(within(disclosure).getAllByRole("link")).toHaveLength(4);
  });

  it("supports the old running server only when its typed report and exact footer agree", () => {
    const text = "先看文档 [1]。";
    const legacyLive = replySourceView(text + footer, report());
    expect(legacyLive.body).toBe(text);
    expect(legacyLive.sources).toHaveLength(4);
    expect(legacyLive.sources[0].title).toBe("www.sqlite.org");

    const spoof = footer.replace("来源 2", "来源 9");
    expect(replySourceView(text + spoof, report())).toEqual({ body: text + spoof, sources: [] });
    expect(replySourceView(text + footer + "\n多了一句", report()).sources).toEqual([]);
    expect(replySourceView(text + footer, report({ status: "failed", source_count: 0 })).sources).toEqual([]);
    expect(replySourceView(text + footer).sources).toEqual([]);
  });

  it("does not relabel legacy links or an arbitrary Markdown href as verified", () => {
    const text = "未验证 [1] 和 [造假](https://www.sqlite.org/fts5.html)。";
    render(<TutorReplySources {...replySourceView(text + footer)} />);
    expect(screen.queryByRole("button", { name: /查看来源/ })).toBeNull();
    expect(screen.queryByText("来源 4")).toBeNull();
    expect(screen.getByRole("link", { name: "造假" })).toHaveAttribute("href", pages[0].url);
  });

  it("folds a recognized raw history footer without assigning trusted badges", async () => {
    const text = "旧答复的 [1] 尚未验证。";
    const old = replySourceView(text + footer, undefined, true);
    expect(old.body).toBe(text);
    expect(old.sources).toEqual([]);
    expect(old.legacy?.markdown).toBe(footer.slice(2));
    const user = userEvent.setup();
    render(<TutorReplySources {...old} />);
    const label = screen.getByText("原回复链接 · 4");
    const details = label.closest("details")!;
    expect(details.open).toBe(false);
    await user.click(label);
    expect(screen.getByText(/旧回复没有可核验/)).toBeVisible();
    expect(within(details).getAllByRole("link")).toHaveLength(4);
    expect(screen.queryByRole("button", { name: /查看来源/ })).toBeNull();
    const malformed = footer.replace("来源 3", "来源 9");
    expect(replySourceView(text + malformed, undefined, true)).toEqual({ body: text + malformed, sources: [] });
  });

  it("holds a partial verified footer during the stream without hiding unrelated text", () => {
    const body = "仍在生成。";
    const actual = report({ sources: pages });
    expect(pendingReplyBody(body + footer.slice(0, 70), actual)).toBe(body);
    expect(pendingReplyBody(body + "\n\nMagpie 网页来源：\n\n这句不是来源尾注", actual)).toContain("这句");
    expect(pendingReplyBody(body + footer, undefined)).toBe(body + footer);
  });

  it("keeps backend metadata numbering intact if a source is invalid or disagrees with raw content", () => {
    const text = "正文 [1]。";
    const altered = pages.map((source, i) => i ? source : { ...source, url: "http://127.0.0.1:8001/private" });
    expect(report({ sources: altered })?.sources).toBeUndefined();
    const unrelated = footer.replace("fts5.html", "something-else.html");
    const result = replySourceView(text + unrelated, report({ sources: pages }));
    expect(result.body).toBe(text + unrelated);
    expect(result.sources[0].url).toBe(pages[0].url);
  });
});
