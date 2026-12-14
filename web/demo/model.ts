import { type Bank, mockIds, projectIds, ragIds } from "./questions";
import { exampleChats, exampleFavorites, exampleReports } from "./examples";

export type Mode = "mock" | "practice" | "review" | "project";
export type Answer = { id: string; text: string; score: number };
export type Session = {
  ids: string[];
  mode: Mode;
  title: string;
  answers: Answer[];
  draft: string;
  index: number;
  task?: string;
};
export type Report = Pick<Session, "title" | "mode" | "answers"> & { time: number; example?: boolean };
export type Goal = { role: string; company: string; date: string };
export interface Demo {
  goal: Goal;
  name: string;
  read: boolean;
  lastStudyDay: string;
  streak: number;
  total: number;
  mocks: number;
  completed: string[];
  favorites: string[];
  mistakes: string[];
  reports: Report[];
  session?: Session;
  chats: { query: string; ids: string[] }[];
}

export type DemoScene = "examples" | "blank";
export const storageKey = "interview-tutor-static-demo-v2";
export const sceneKey = storageKey + "-scene";
export const stateKey = (scene: DemoScene) => scene === "blank" ? storageKey + "-blank" : storageKey;

export function restoreScene(): DemoScene {
  try {
    return localStorage.getItem(sceneKey) === "blank" ? "blank" : "examples";
  } catch {
    return "examples";
  }
}

const dateKey = (date: Date) => [
  date.getFullYear(),
  String(date.getMonth() + 1).padStart(2, "0"),
  String(date.getDate()).padStart(2, "0"),
].join("-");

export function day(offset = 0, from = new Date()) {
  const date = new Date(from);
  date.setDate(date.getDate() + offset);
  return dateKey(date);
}

function fromDay(key: string) {
  return new Date(key + "T12:00:00");
}

function consecutive(days: Set<string>, last: string) {
  if (!last) return 0;
  let count = 0;
  while (days.has(day(-count, fromDay(last)))) count++;
  return count;
}

export function seed(scene: DemoScene = "examples", now = new Date()): Demo {
  const examples = scene === "examples";
  const reports = examples ? exampleReports(now) : [];
  const lastStudyDay = reports.length ? dateKey(new Date(reports[0].time)) : "";
  const latest = new Map<string, Answer>();
  for (const report of reports) {
    for (const answer of report.answers) if (!latest.has(answer.id)) latest.set(answer.id, answer);
  }
  return {
    goal: { role: "AI Agent 应用工程师", company: "字节跳动", date: day(12, now) },
    name: "林同学",
    read: false,
    lastStudyDay,
    streak: consecutive(new Set(reports.map((report) => dateKey(new Date(report.time)))), lastStudyDay),
    total: reports.reduce((total, report) => total + report.answers.length, 0),
    mocks: reports.filter((report) => report.mode === "mock").length,
    completed: examples ? ["learn"] : [],
    favorites: examples ? [...exampleFavorites] : [],
    mistakes: [...latest.values()].filter((answer) => answer.score < 75).map((answer) => answer.id),
    reports,
    chats: examples ? exampleChats.map(({ query, ids }) => ({ query, ids: [...ids] })) : [],
  };
}

export function restore(bank: Bank, scene: DemoScene = "examples"): Demo {
  try {
    const saved: Demo = JSON.parse(localStorage.getItem(stateKey(scene)) || "null");
    if (!saved) return seed(scene);
    const ids = [
      ...saved.mistakes,
      ...saved.favorites,
      ...(saved.session?.ids || []),
      ...saved.chats.flatMap((c) => c.ids),
      ...saved.reports.flatMap((r) => r.answers.map((a) => a.id)),
    ];
    if (ids.every((id) => Object.hasOwnProperty.call(bank, id))) return saved;
  } catch {
    // Private browsing and corrupt or outdated local progress should not block the tour.
  }
  return seed(scene);
}

export function tasks(data: Demo) {
  return [
    { key: "learn", title: "Agent 架构设计与选型", type: "知识学习", mins: 15, ids: ["d077c252"] },
    { key: "rag", title: "RAG 检索与重排", type: "专项刷题", mins: 20, ids: ragIds, mode: "practice" },
    {
      key: "mock",
      title: data.goal.company + " · 技术一面",
      type: "模拟面试",
      mins: 30,
      ids: mockIds,
      mode: "mock",
    },
    { key: "review", title: "高频错题巩固", type: "错题复习", mins: 10, ids: data.mistakes, mode: "review" },
    { key: "project", title: "项目架构与选型复盘", type: "简历深挖", mins: 20, ids: projectIds, mode: "project" },
    {
      key: "tools",
      title: "工具调用与异常处理",
      type: "专项刷题",
      mins: 15,
      ids: ["84633765", "8af274bc"],
      mode: "practice",
    },
    { key: "agents", title: "多智能体协作与通信", type: "知识学习", mins: 10, ids: ["1ece87d9"] },
    { key: "evaluate", title: "评测指标与失败归因", type: "专项刷题", mins: 15, ids: ["247f50b8", "92dcff3d"], mode: "practice" },
  ] as const;
}

export const mean = (values: number[]) => Math.round(values.reduce((sum, n) => sum + n, 0) / values.length);
export const scoreOf = (report: Report) => mean(report.answers.map((a) => a.score));

export function finish(data: Demo, session: Session): Demo {
  const { answers, mode, title, task } = session;
  const mistakes = new Set(data.mistakes);
  for (const answer of answers) {
    if (answer.score < 75) mistakes.add(answer.id);
    else mistakes.delete(answer.id);
  }
  const completed = new Set(data.completed);
  if (task) completed.add(task);
  if (!mistakes.size) completed.add("review");
  else completed.delete("review");
  const today = day();
  return {
    ...data,
    // Keep lifetime counts independent of the bounded report history.
    lastStudyDay: today,
    streak: data.lastStudyDay === today ? data.streak : data.lastStudyDay === day(-1) ? data.streak + 1 : 1,
    total: data.total + answers.length,
    mocks: data.mocks + Number(mode === "mock"),
    mistakes: [...mistakes],
    completed: [...completed],
    session: undefined,
    reports: [{ title, mode, answers, time: Date.now() }, ...data.reports].slice(0, 40),
  };
}

const groups: [string, string[]][] = [
  ["Agent 架构", ["architecture", "agent-concepts", "multi-agent"]],
  ["RAG 检索", ["rag"]],
  ["模型评测", ["evaluation", "training", "ai-code-testing"]],
  ["工程实践", ["engineering-pitfalls", "business-ai", "agent-infra", "ai-infra", "project-deep-dive"]],
  ["工具调用", ["tool-management", "fault-tolerance"]],
  ["上下文管理", ["memory-context", "prompt-engineering"]],
];

export function observedSkills(reports: Report[], bank: Bank) {
  const answers = reports.flatMap((r) => [...r.answers].reverse());
  return groups.map(([label, dimensions]) => {
    const recent = answers.filter((a) => dimensions.includes(bank[a.id]?.dimension)).slice(0, 5);
    return { label, value: recent.length ? mean(recent.map((a) => a.score)) : 0, count: recent.length, dimension: dimensions[0] };
  });
}

function masteryOf(skills: ReturnType<typeof observedSkills>) {
  const scores = skills.filter((s) => s.count).map((s) => s.value);
  return scores.length ? mean(scores) : null;
}

export function stats(data: Demo, bank: Bank) {
  const skills = observedSkills(data.reports, bank);
  return {
    skills,
    streak: data.lastStudyDay >= day(-1) ? data.streak : 0,
    total: data.total,
    mocks: data.mocks,
    mastery: masteryOf(skills),
  };
}

export function recentActivity(data: Demo, bank: Bank, now = new Date()) {
  const seen = data.reports.filter((r) => r.time <= now.getTime());
  const seenDays = new Set(seen.map((r) => dateKey(new Date(r.time))));
  const earlier = Math.max(0, data.total - data.reports.reduce((sum, r) => sum + r.answers.length, 0));
  const earlierMocks = Math.max(0, data.mocks - data.reports.filter((r) => r.mode === "mock").length);
  return Array.from({ length: 7 }, (_, i) => {
    const date = day(i - 6, now);
    const through = seen.filter((r) => dateKey(new Date(r.time)) <= date);
    const onDay = through.filter((r) => dateKey(new Date(r.time)) === date);
    return {
      date,
      count: onDay.reduce((sum, r) => sum + r.answers.length, 0),
      mostRecentReport: onDay[0]?.time,
      metrics: [
        earlier + through.reduce((sum, r) => sum + r.answers.length, 0),
        earlierMocks + through.filter((r) => r.mode === "mock").length,
        masteryOf(observedSkills(through, bank)),
        consecutive(seenDays, date),
      ],
    };
  });
}

export function retentionPractice(data: Demo) {
  return data.reports.flatMap((r) =>
    r.answers.filter((a) => data.mistakes.includes(a.id) && a.score < 75)
      .map((answer) => ({ answer, report: r })),
  )[0];
}
