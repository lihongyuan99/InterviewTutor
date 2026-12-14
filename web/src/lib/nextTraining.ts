import { useQuery } from "@tanstack/react-query";
import { apiGet } from "./api";
import type { GoalProgress } from "./goals";

const modes = ["practice", "diagnostic", "mock", "review"] as const;
type Mode = typeof modes[number];
type Saved = { mode: Mode; id: string; suffix: string };
type Resumable = { path: string; mode: Mode; round: number; finished: boolean; changed: string };

function savedSessions(goalId: string): Saved[] {
  const prefix = "interviewtutor.training." + goalId + ".";
  return Object.keys(localStorage).flatMap((key) => {
    if (!key.startsWith(prefix) || key.endsWith(".draft")) return [];
    const [raw, ...tail] = key.slice(prefix.length).split(".");
    const mode = modes.find((entry) => entry === raw);
    const id = localStorage.getItem(key);
    return mode && id ? [{ mode, id, suffix: tail.join(".") }] : [];
  }).reverse();
}

export function useUnfinishedTraining(goalId: string) {
  const saved = savedSessions(goalId);
  return useQuery({
    queryKey: ["unfinished-training", goalId, saved],
    enabled: Boolean(saved.length),
    queryFn: async ({ signal }) => {
      const sessions = await Promise.all(saved.map(async ({ id, mode, suffix }): Promise<Resumable | null> => {
        try {
          const session = await apiGet<{
            phase: string; goal_id: string; mode: string; round: number; updated_at?: string; question_id?: string;
          }>("/interview/session/" + encodeURIComponent(id), { signal });
          if (session.goal_id !== goalId || session.mode !== mode ||
              !["awaiting_answer", "reviewing"].includes(session.phase)) return null;
          let params = "";
          if (suffix.startsWith("question.")) {
            const questionId = suffix.slice(9);
            if (mode !== "practice" || session.question_id !== questionId) return null;
            params = "?question_id=" + encodeURIComponent(questionId);
          } else if (suffix.startsWith("dimension.")) {
            params = "?dimension=" + encodeURIComponent(suffix.slice(10));
          } else if (suffix === "quick") {
            params = "?quick=1";
          } else if (suffix) return null;
          return { path: "/goals/" + goalId + "/" + mode + params, mode, round: session.round,
            changed: session.updated_at || "", finished: session.phase === "reviewing" };
        } catch { return null; }
      }));
      return sessions.filter(Boolean).sort((a, b) => b.changed.localeCompare(a.changed))[0] ?? null;
    },
    retry: false, staleTime: 0,
  });
}

type NextAction = { href: string; label: string; reason: string; state?: { question: string; focus: string } };
export function nextTrainingAction(goalId: string, progress?: GoalProgress, unfinished?: Resumable | null): NextAction {
  const path = "/goals/" + goalId;
  if (unfinished) {
    const title = { practice: "专项练习", diagnostic: "能力诊断", mock: "模拟面试", review: "复习" }[unfinished.mode];
    return { href: unfinished.path, label: "继续" + title,
      reason: unfinished.finished ? "已完成作答，还有一题等你复盘。" : "已保存进度，可从第 " + unfinished.round + " 题继续。" };
  }
  const due = progress?.review_due_count ?? progress?.review_queue?.length ?? 0;
  if (due) return { href: path + "/review", label: "复习到期题", reason: "有 " + due + " 道到期题，先独立回答一题。" };
  const gap = progress?.wrong_questions?.find((q) => q.last_level != null && q.question_id);
  if (gap) {
    const focus = gap.missing_points?.[0] || "重新组织思路，先讲清楚关键判断和依据。";
    return { href: path + "/practice?question_id=" + encodeURIComponent(gap.question_id),
      label: "补练上次缺口", reason: focus, state: { question: gap.question, focus } };
  }
  if (!progress?.total_attempted)
    return { href: path + "/practice?quick=1", label: "开始第一道题", reason: "先答一道题拿到反馈，不用上传简历或设置公司。" };
  return { href: path + "/practice?quick=1", label: "再练一道题", reason: "暂无到期复习或明确缺口，继续积累练习证据。" };
}
