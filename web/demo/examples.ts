import { evaluate } from "./questions";
import type { Answer, Mode, Report } from "./model";

// Public showcase only. These are hand-authored fictional attempts scored by
// the same local rubric as visitor answers; they are not analytics or records.
const history: { daysAgo: number; title: string; mode: Mode; answers: [string, string][] }[] = [
  { daysAgo: 12, title: "入门诊断 · 检索和事实核对", mode: "practice", answers: [
    ["bd026eb2", "离线先把手册分块并存入向量库。来问题时用语义查找候选，再把段落交给模型。"],
    ["92dcff3d", "先统计正确原文是否进入 Top-K，再对比重排前后的排名。"],
    ["8af274bc", "我会先搜产品手册，用检索证据来回答用户。"],
  ] },
  { daysAgo: 10, title: "简历深挖 · 框架选型与记忆", mode: "project", answers: [
    ["5feb6004", "客服场景的退款要人工审批，我用 LangGraph 把状态和工具分支写清楚。相比自研循环，检查点更易维护，但排查状态图有额外成本。"],
    ["7b6bd3a9", "近几轮保留原文，较早问答生成摘要，减少输入长度。"],
  ] },
  { daysAgo: 8, title: "首次模拟 · Agent 应用工程", mode: "mock", answers: [
    ["d077c252", "开放的客服诉求不确定，我会让 Agent 根据工具的反馈决定下一步。"],
    ["84633765", "先把订单号的类型写进 Schema，运行时用 Pydantic 做校验。"],
    ["247f50b8", "看是否解决问题和成功率，同时记录推理耗时及成本。"],
  ] },
  { daysAgo: 6, title: "错题回练 · 规划与工具边界", mode: "review", answers: [
    ["d077c252", "开放客服按反馈调整；固定日报先规划再执行。数据接口后保存检查点，字段缺失时只重试该步。"],
    ["84633765", "用 Schema 给出类型，Pydantic 校验后回传错误并限制重试次数。还要做业务校验，例如检查订单存在性、当前账号权限和归属。"],
  ] },
  { daysAgo: 4, title: "专项刷题 · 从混合召回到重排", mode: "practice", answers: [
    ["bd026eb2", "离线清洗后分块并保存索引。在线让 BM25 关键词和向量通道各取候选，再统一重排，给后续回答附上原文。"],
    ["c89e44d2", "旧接口的错误码走精确关键词；口语问法走语义。按 RRF 融合两组排名，然后让重排器看问答是否针对同一个问题。"],
    ["92dcff3d", "看 Top-K 有没有正确证据，再看重排是否给了它足够高的位置。"],
  ] },
  { daysAgo: 3, title: "简历深挖 · 上下文与成本", mode: "project", answers: [
    ["7b6bd3a9", "将旧轮次生成摘要，给最近的问题和工具返回保留完整窗口。"],
    ["914ed6a4", "把分类交给小模型路由，给整条流程设置预算上限。已确认的重复查询复用缓存，并监控每个成功任务的费用和完成率。"],
  ] },
  { daysAgo: 2, title: "阶段模拟 · 技术一面", mode: "mock", answers: [
    ["d077c252", "固定流程先规划再执行；不确定的客服请求按工具反馈追加一步。节点保存检查点，遇到超时不重复已经成功的查询。"],
    ["84633765", "工具声明必填和枚举，用 Schema 和 Pydantic 校验；失败回传并限制重试。执行前再检查订单归属和用户权限。"],
    ["247f50b8", "先看任务完成率，再统计端到端延迟和 Token 成本。"],
  ] },
  { daysAgo: 1, title: "近期回练 · 证据与多智能体", mode: "review", answers: [
    ["92dcff3d", "先看召回是否找到正确原文，再检查重排顺序；文档进了上下文以后，我会检查有没有因截断丢掉关键段落。"],
    ["1ece87d9", "让作者与审查者职责隔离，用结构化 JSON 传递修改建议。"],
  ] },
];

export function exampleReports(now: Date): Report[] {
  return history.map((set, index) => {
    const at = new Date(now);
    at.setDate(at.getDate() - set.daysAgo);
    at.setHours(19, index, 0, 0);
    const answers: Answer[] = set.answers.map(([id, text]) => ({ id, text, score: evaluate(id, text).score }));
    return { mode: set.mode, title: set.title, answers, time: at.getTime(), example: true };
  }).reverse();
}

export const exampleChats = [
  { query: "BM25 与向量召回分别适合什么问题？", ids: ["c89e44d2"] },
  { query: "RAG 答错时，怎么区分召回漏证据与生成错误？", ids: ["92dcff3d", "bd026eb2"] },
  { query: "对话摘要怎样保留近期消息和硬性约束？", ids: ["7b6bd3a9"] },
];

export const exampleFavorites = ["d077c252", "92dcff3d", "7b6bd3a9", "247f50b8", "84633765", "5feb6004"];
