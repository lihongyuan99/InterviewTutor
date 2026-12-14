import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { questions } from "../../data/knowledge_parsed.json";
import { App } from "./App";
import { day, finish, recentActivity, restore, seed, stateKey, stats, tasks } from "./model";
import { evaluate, guides, indexQuestions, mockIds, ragIds, search } from "./questions";

const bank = indexQuestions(questions);

it("演示题单、评分规则和预置收藏与随包题库一致", () => {
  const data = seed();
  const ids = [...tasks(data).flatMap((task) => [...task.ids]), ...data.favorites, ...Object.keys(guides)];
  for (const id of ids) expect(bank[id], id).toBeDefined();
  const weak = mockIds.filter((id) => evaluate(id, guides[id].sample).score < 75);
  expect(weak).toEqual([mockIds[0]]);
  expect(evaluate(weak[0], guides[weak[0]].reviewSample!).score).toBe(100);
});

it("检索区分概念问答、具体题目和无关问题", () => {
  expect(search(bank, "什么是 RAG？")[0].title).toContain("解释 RAG");
  expect(search(bank, "Agent 是什么？")[0].title).toContain("模型和 Agent");
  expect(search(bank, bank[ragIds[0]].title)[0].id).toBe(ragIds[0]);
  expect(search(bank, "如何做饭？")).toHaveLength(0);
});


it("样例的总数可从8场训练20次问答中逐条算出，而且有回练后的改善", () => {
  const now = new Date(2026, 11, 14, 12);
  const data = seed("examples", now);
  expect([data.reports.length, data.total, data.mocks, data.chats.length, data.favorites.length]).toEqual([8, 20, 2, 3, 6]);
  expect(new Set(data.reports.map((r) => r.time)).size).toBe(8);
  const observed = new Map<string, number>();
  for (const report of data.reports) {
    expect(report.example).toBe(true);
    expect(report.time).toBeLessThan(now.getTime());
    expect(new Set(report.answers.map((a) => a.id)).size).toBe(report.answers.length);
    for (const a of report.answers) {
      expect(bank[a.id]).toBeDefined();
      expect(a.score).toBe(evaluate(a.id, a.text).score);
      if (!observed.has(a.id)) observed.set(a.id, a.score);
    }
  }
  expect(data.mistakes).toEqual([...observed].filter(([, score]) => score < 75).map(([id]) => id));
  expect(data.reports[0].example).toBe(true);
  expect(day(12, now)).toBe(data.goal.date);
  expect(data.streak).toBe(4);
  expect(observed.get("84633765")).toBe(100);
});

it("按七个本地日期计算趋势，从零场景不借用样例的分数和记录", () => {
  const now = new Date(2026, 11, 14, 12);
  const history = seed("examples", now);
  const series = recentActivity(history, bank, now);
  expect(series.map((x) => x.count)).toEqual([2, 0, 3, 2, 3, 2, 0]);
  expect(series[6].metrics[0]).toBe(20);
  expect(series[6].metrics[1]).toBe(2);
  expect(series[6].mostRecentReport).toBeUndefined();
  expect(series[5].mostRecentReport).toBe(history.reports[0].time);
  const blank = seed("blank", now);
  expect([blank.total, blank.mocks, blank.streak, blank.reports.length, blank.mistakes.length, blank.favorites.length]).toEqual([0, 0, 0, 0, 0, 0]);
  expect(stats(blank, bank).mastery).toBeNull();
  expect(recentActivity(blank, bank, now).every((x) => x.count === 0 && x.metrics[2] === null)).toBe(true);
});

it("追加访客回答只计一次，不改动已完成的示例报告", () => {
  const data = seed();
  const before = data.reports[0];
  const answer = { id: "d077c252", text: guides.d077c252.reviewSample!, score: 100 };
  const updated = finish(data, { ids: [answer.id], mode: "review", title: "当场回练", answers: [answer], draft: "", index: 0 });
  expect(updated.total).toBe(21);
  expect(updated.mocks).toBe(2);
  expect(updated.reports[0].example).toBeUndefined();
  expect(updated.reports[1]).toBe(before);
  expect(data.total).toBe(20);
});

it("两个场景分别读写，并保留旧版本已有的演示目标和记录", () => {
  const old = { ...seed(), total: 128, reports: [], name: "已有访客" };
  const blank = { ...seed("blank"), name: "空白访客" };
  localStorage.setItem(stateKey("examples"), JSON.stringify(old));
  localStorage.setItem(stateKey("blank"), JSON.stringify(blank));
  expect(restore(bank,"examples")).toEqual(old);
  expect(restore(bank,"blank")).toEqual(blank);
  localStorage.removeItem(stateKey("examples"));
  localStorage.removeItem(stateKey("blank"));
});


const button = (name: string) => screen.getByRole("button", { name });
const link = (name: string | RegExp) => screen.getByRole("link", { name });
const answer = () => screen.getByRole("textbox", { name: "你的回答" });

function openDemo() {
  return render(
    <MemoryRouter>
      <App bank={bank} />
    </MemoryRouter>,
  );
}

describe("InterviewTutor 静态演示", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("保存后重新打开工作台可接续答题，完成面试后能针对错题复习", async () => {
    const user = userEvent.setup();
    const firstVisit = openDemo();
    await user.click(button("开始模拟面试"));
    expect(button("提交回答")).toBeDisabled();
    await user.type(answer(), "我更喜欢 ReAct。");
    await user.click(button("提交回答"));
    await user.click(button("下一题"));

    const draft = "Schema 约束参数类型，校验失败后重试，并检查业务权限。";
    await user.type(answer(), draft);
    await user.click(link("保存并退出"));
    firstVisit.unmount();
    openDemo();
    await user.click(link("继续模拟面试"));
    expect(answer()).toHaveValue(draft);
    await user.click(button("提交回答"));
    await user.click(button("下一题"));
    await user.type(answer(), "同时看任务完成率、成本、用户满意度与异常恢复情况。");
    await user.click(button("提交回答"));
    await user.click(button("完成并查看报告"));

    expect(screen.getByRole("heading", { name: "模拟面试报告" })).toBeInTheDocument();
    for (const id of mockIds) {
      expect(screen.getByRole("heading", { name: bank[id].title })).toBeInTheDocument();
    }
    await user.click(button("复习本场错题"));
    expect(screen.getByRole("heading", { name: bank[mockIds[0]].title })).toBeInTheDocument();
    await user.type(answer(), "开放问题按反馈调整，固定任务先规划再执行，并设置检查点。");
    await user.click(button("提交回答"));
    await user.click(button("完成并查看报告"));
    expect(screen.getByRole("heading", { name: "错题复习报告" })).toBeInTheDocument();
    await user.click(link(/^错题复习/));
    expect(screen.queryByText(bank[mockIds[0]].title)).not.toBeInTheDocument();
    await user.click(link("学习报告"));
    expect(screen.getByText("训练记录")).toBeInTheDocument();
  });

  it("全局搜索可查看并收藏题目，重新打开后仍能从收藏中移除", async () => {
    const user = userEvent.setup();
    const firstVisit = openDemo();
    const title = bank[ragIds[1]].title;
    await user.keyboard("{Control>}k{/Control}");
    await user.type(screen.getByRole("textbox", { name: "搜索关键词" }), "BM25");
    await user.click(screen.getByText(title));
    const detail = within(screen.getByRole("dialog", { name: "题目详情" }));
    expect(detail.getByText("参考答案")).toBeInTheDocument();
    await user.click(detail.getByRole("button", { name: "收藏题目" }));
    await user.click(button("关闭"));
    firstVisit.unmount();

    openDemo();
    await user.click(link("我的收藏"));
    expect(screen.getByText(title)).toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "搜索关键词" }), "BM25");
    await user.click(button("取消收藏"));
    expect(screen.queryByText(title)).not.toBeInTheDocument();
  });

  it("普通题支持对照自评，未掌握的题目进入错题队列", async () => {
    const user = userEvent.setup();
    const question = Object.values(bank).find((q) => !guides[q.id])!;
    openDemo();
    await user.click(button("搜索题库"));
    await user.click(screen.getByRole("textbox", { name: "搜索关键词" }));
    await user.paste(question.title);
    await user.click(screen.getByText(question.title));
    await user.click(button("练习此题"));
    await user.type(answer(), "暂时没有思路");
    await user.click(button("对照自评"));
    expect(screen.getByRole("heading", { name: "参考答案" })).toBeInTheDocument();
    await user.click(button("需复习 · 50 分"));
    await user.click(button("完成并查看报告"));
    await user.click(link(/^错题复习/));
    expect(screen.getByText(question.title)).toBeInTheDocument();
  });

  it("重置需二次确认，恢复示例目标并清除进行中的训练", async () => {
    const user = userEvent.setup();
    openDemo();
    await user.click(button("当前面试目标"));
    const role = screen.getByLabelText("目标岗位");
    await user.clear(role);
    await user.type(role, "测试岗位");
    await user.click(button("保存修改"));
    expect(screen.getByRole("heading", { name: "测试岗位" })).toBeInTheDocument();
    await user.click(button("开始模拟面试"));
    await user.click(button("填入示例回答"));
    expect(answer()).not.toHaveValue("");
    await user.click(button("偏好设置"));
    await user.click(button("重置演示"));
    await user.click(button("取消"));
    expect(answer()).not.toHaveValue("");
    await user.click(button("偏好设置"));
    await user.click(button("重置演示"));
    await user.click(button("确认重置"));
    expect(screen.getByRole("heading", { name: seed().goal.role })).toBeInTheDocument();
    await user.click(button("开始模拟面试"));
    expect(answer()).toHaveValue("");
  });

  it("从工作台点开样例报告，点击待巩固原题后可进入训练", async () => {
    const user = userEvent.setup();
    openDemo();
    await user.click(link(/近期回练 · 证据与多智能体/));
    expect(screen.getByRole("heading", { name: "错题复习报告" })).toBeInTheDocument();
    expect(screen.getByText(/示例记录 · 近期回练/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: bank["1ece87d9"].title })).toBeInTheDocument();
    await user.click(button("复习本场错题"));
    expect(screen.getByRole("heading", { name: bank["1ece87d9"].title })).toBeInTheDocument();
    expect(answer()).toHaveValue("");
  });

  it("从零体验与示例历史互相切换时保留各自的目标和草稿", async () => {
    const user = userEvent.setup();
    openDemo();
    await user.click(button("演示模式"));
    await user.click(button("从零体验"));
    expect(screen.queryByText("训练记录")).not.toBeInTheDocument();
    await user.click(button("开始模拟面试"));
    await user.type(answer(), "空场景中的草稿");
    await user.click(link("保存并退出"));
    await user.click(button("演示模式"));
    await user.click(button("带示例历史"));
    expect(screen.getByText("训练记录")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "继续模拟面试" })).not.toBeInTheDocument();
    await user.click(link("学习报告"));
    expect(screen.getByRole("heading", { name: "近 7 天训练" })).toBeInTheDocument();
    expect(button("回练这道原题")).toBeInTheDocument();
    await user.click(button("演示模式"));
    await user.click(button("从零体验"));
    await user.click(link("继续模拟面试"));
    expect(answer()).toHaveValue("空场景中的草稿");
  });

});
