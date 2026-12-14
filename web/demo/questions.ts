export interface Question {
  id: string;
  dimension: string;
  dimension_label: string;
  title: string;
  source: string;
  expert_answer: string;
  gap_analysis: string;
  tags: string[];
  followups: string[];
}

export type Bank = Record<string, Question>;

// The bundled IDs end in a stable hash. Avoid array positions when referencing a question.
export function indexQuestions(questions: Question[]): Bank {
  const bank: Bank = {};
  for (const q of questions) {
    const id = q.id.slice(-8);
    if (bank[id]) throw new Error("题库 ID 冲突");
    bank[id] = { ...q, id };
  }
  return bank;
}

export const mockIds = ["d077c252", "84633765", "247f50b8"];
export const ragIds = ["bd026eb2", "c89e44d2", "92dcff3d"];
export const projectIds = ["5feb6004", "7b6bd3a9", "914ed6a4"];
export const reviewIds = ["8af274bc", "1ece87d9", "7b6bd3a9", "914ed6a4", "92dcff3d", "84633765"];

type Guide = {
  sample: string;
  reviewSample?: string;
  points: [string, RegExp][];
  tip: string;
};

// The live product uses an LLM. For the static tour only score curated prompts,
// and expose the rubric so that visitors can see exactly what was matched.
export const guides: Record<string, Guide> = {
  d077c252: {
    sample: "我会看任务的不确定性。对于开放式客服，ReAct 可以每一步根据工具反馈调整行动。",
    reviewSample:
      "我会看任务的不确定性。开放式客服用 ReAct，根据工具反馈调整行动。固定的日报生成适合先规划再执行，在调用数据接口后加一个检查点，字段缺失时先重试，避免生成错误报表。",
    points: [
      ["任务的不确定性", /不确定|固定|开放|可预测/],
      ["基于反馈动态决策", /反馈|观察|observation|动态|调整/i],
      ["规划与执行分离", /先规划|规划.{0,10}执行|planner|拆解/i],
      ["检查点与失败恢复", /检查点|checkpoint|回滚|重试|恢复/i],
    ],
    tip: "可以对比固定流程的日报生成，解释先规划再执行的优势。再举一个工具返回字段缺失的例子，说明如何通过检查点触发重试。",
  },
  "84633765": {
    sample:
      "我会在 Schema 中明确字段类型和枚举，用 Pydantic 做运行时校验。校验失败时，将错误信息返回给模型，最多重试两次。",
    points: [
      ["参数规格", /schema|类型|参数描述|枚举/i],
      ["运行时校验", /校验|验证|pydantic/i],
      ["错误回传与重试", /重试|修正|回传|纠错/],
      ["业务层校验", /业务|存在|权限|归属/],
    ],
    tip: "用订单号举例。格式正确并不意味着订单存在，还要确认该用户是否有权限访问它。",
  },
  "247f50b8": {
    sample:
      "以客服为例，我会同时看任务完成率、平均响应延迟和 Token 成本。上线后抽样看用户满意度，并统计失败后的恢复率。",
    points: [
      ["任务效果", /完成率|成功率|解决率/],
      ["时间与成本", /耗时|成本|延迟|token/i],
      ["用户体验", /用户|满意度|人工|抽检/],
      ["鲁棒性与归因", /恢复|失败|归因|鲁棒|异常/],
    ],
    tip: "用一个失败样本串起评测流程，从整体指标下钻到意图识别、工具选择和执行结果。",
  },
  bd026eb2: {
    sample: "离线将文档切片并向量化入库。在线对问题做向量检索，取最相关的片段，作为上下文交给模型生成回答。",
    reviewSample:
      "离线清洗文档并切片，保存向量和关键词索引。在线对问题同时用向量和 BM25 召回，合并后重排，将最相关的段落交给模型并要求标明引用。",
    points: [
      ["离线切片与索引", /切片|分块|切分|索引|chunk/i],
      ["语义召回", /向量|语义|embedding/i],
      ["关键词检索", /关键词|关键字|bm25|稀疏/i],
      ["候选重排", /重排|rerank|精排/i],
    ],
    tip: "可以补充一个检索错误码的场景，用它说明为什么要结合 BM25 和向量召回，再用重排筛选证据。",
  },
  c89e44d2: {
    sample:
      "BM25 擅长精确匹配型号、错误码这类关键词，向量检索擅长语义匹配。两路并行召回后，我会使用 RRF 融合排序，再做重排。",
    points: [
      ["精确匹配", /精确|词频|关键词|错误码/],
      ["语义匹配", /语义|同义/],
      ["结果融合", /融合|加权|rrf/i],
      ["二次排序", /重排|rerank|精排/i],
    ],
    tip: "进一步比较按排名融合和按分数融合的区别，特别是两路分数不在同一尺度时的选择。",
  },
  "92dcff3d": {
    sample: "先抽样检查 Top-K 结果是否包含正确证据，用 Recall@K 衡量召回。再看重排后相关文档是否进入上下文。",
    points: [
      ["检查召回质量", /召回|recall|precision|top.?k/i],
      ["检查排序", /重排|排序|rerank/i],
      ["检查上下文拼接", /上下文|拼接|截断|噪声/],
      ["检查生成约束", /提示词|prompt|幻觉|引用/i],
    ],
    tip: "试试把标准证据直接交给生成模型。如果答案依然错误，就要继续排查提示词、引用约束和模型本身。",
  },
  "5feb6004": {
    sample:
      "项目选用 LangGraph。客服请求需要条件分支和人工确认，用状态图描述流程很清楚。相比自己写循环，自带检查点能减少恢复逻辑的开发量。",
    points: [
      ["框架或自研方案", /框架|自研|langgraph|langchain|dify|sdk/i],
      ["业务需求", /场景|业务|需求|客服/],
      ["执行流程", /状态|编排|分支|工具|流程/],
      ["方案取舍", /相比|代价|成本|缺点|开销|调试/],
    ],
    tip: "补充引入框架后的调试成本，并说明在哪些简单任务上会直接调用模型。",
  },
  "7b6bd3a9": {
    sample: "我会把早期对话压缩成结构化摘要，保留最近几轮原文。历史细节放到向量库，需要时再检索。",
    points: [
      ["摘要压缩", /摘要|压缩/],
      ["近期对话窗口", /窗口|最近|最新|近几轮/],
      ["长期记忆召回", /检索|向量|召回/],
      ["关键约束保留", /约束|限制|否定|关键参数/],
    ],
    tip: "可以把否定条件和硬性约束单独存储，避免摘要把“不要预订”压缩成“预订”。",
  },
  "914ed6a4": {
    sample: "先按任务复杂度做模型路由，简单的分类交给小模型。长对话设置 Token 预算，重复请求走缓存。",
    points: [
      ["模型分级", /路由|分级|小模型/],
      ["预算管理", /预算|限额|上限/],
      ["复用结果", /缓存|复用/],
      ["效果监测", /评估|完成率|成功率|监控|准确率/],
    ],
    tip: "把每个成功任务的平均费用作为指标，同时监控任务完成率，防止省钱的策略损害效果。",
  },
  "8af274bc": {
    sample: "生成前通过 RAG 提供事实，提示词要求仅依据证据回答。生成后做引用校验，无法确认的内容交给人工。",
    points: [
      ["事实依据", /rag|检索|证据/i],
      ["输入约束", /提示词|约束|prompt/i],
      ["结果验证", /校验|验证|核对/],
      ["不确定时降级", /人工|拒答|不知道|降级/],
    ],
    tip: "举一个检索不到答案的例子，说明何时请求用户澄清，何时直接拒答。",
  },
  "1ece87d9": {
    sample: "让编码和审查角色的职责分离，通过结构化 JSON 传递代码和审查意见。限制修改轮次，超过上限转交人工。",
    points: [
      ["角色隔离", /角色|职责|隔离/],
      ["通信格式", /结构化|协议|json/i],
      ["停止条件", /轮次|上限|退出|停止|收敛/],
      ["冲突处理", /裁决|人工|仲裁|冲突/],
    ],
    tip: "说明两个角色反复争执时的处理规则，例如限制轮次后交给第三方裁决。",
  },
};

export function evaluate(id: string, answer: string) {
  const matches = guides[id].points.map(([, pattern]) => pattern.test(answer));
  return { matches, score: Math.round((100 * matches.filter(Boolean).length) / matches.length) };
}

function tokens(input: string) {
  // Strip question openers before extracting Chinese bigrams. Otherwise
  // “如何” alone can match hundreds of unrelated questions.
  const content = input.replace(
    /请问|请解释|什么是|是什么|怎么|如何|为什么|一个|能否|介绍一下|讲讲|的|吗|呢/g,
    " ",
  );
  const parts = content.match(/[a-z0-9]+|[\u3400-\u9fff]+/g) ?? [];
  return [
    ...new Set(
      parts.flatMap((part) => {
        if (part.length === 1 && input.length > 1) return [];
        if (!/[\u3400-\u9fff]/.test(part) || part.length < 3) return [part];
        return Array.from({ length: part.length - 1 }, (_, i) => part.slice(i, i + 2));
      }),
    ),
  ];
}

export function search(bank: Bank, query: string, dimension = "") {
  const all = Object.values(bank).filter((q) => !dimension || dimension === q.dimension);
  const raw = query.trim().toLowerCase();
  if (!raw) {
    // Lead with prompts that can demonstrate automatic scoring.
    return all.sort((a, b) => Number(!!guides[b.id]) - Number(!!guides[a.id]));
  }
  const terms = tokens(raw);
  const topic = terms.join(" ");
  const overview = topic === "rag" ? "8c84eb65" : topic === "agent" || topic === "ai agent" ? "18868297" : "";
  return all
    .map((q) => {
      const title = q.title.toLowerCase();
      const meta = [q.dimension_label, q.source, ...q.tags].join(" ").toLowerCase();
      let score = title === raw ? 1000 : q.id === overview ? 200 : title.includes(raw) ? 100 : 0;
      for (const token of terms) {
        if (title.includes(token)) score += 5;
        if (meta.includes(token)) score += 2;
      }
      return { q, score };
    })
    .filter((item) => item.score > 0)
    .sort((a, b) => b.score - a.score)
    .map((item) => item.q);
}
