<div align="center">
  <img src="web/demo/assets/logo.svg" alt="InterviewTutor" width="112" />
  <h1>InterviewTutor</h1>
  <p><strong>面向 AI Agent / LLM 应用工程岗位的目标驱动型面试训练工作台</strong></p>
  <p>把岗位目标、简历、知识学习、刷题、模拟面试和复习计划收束到同一个本地工作区。</p>
</div>

<p align="center">
  <a href="#项目简介"><strong>项目简介</strong></a>
  ·
  <a href="https://lihongyuan-interviewtutor-ebux.zai.site"><strong>在线演示</strong></a>
  ·
  <a href="docs/demo.md"><strong>静态演示与部署</strong></a>
  ·
  <a href="#核心技术实现">核心实现</a>
  ·
  <a href="#能力矩阵">能力矩阵</a>
  ·
  <a href="#快速开始">快速开始</a>
  ·
  <a href="#评测与复现">评测与复现</a>
  ·
  <a href="#技术栈与代码结构">代码结构</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/FastAPI-Agent_Backend-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/LangGraph-Agent_Orchestration-6558D3?style=flat-square" alt="LangGraph" />
  <img src="https://img.shields.io/badge/React-18-149ECA?style=flat-square&logo=react&logoColor=white" alt="React 18" />
  <img src="https://img.shields.io/badge/RAG-SQLite_%2B_FAISS-17A673?style=flat-square" alt="RAG" />
  <img src="https://img.shields.io/badge/Desktop-pywebview-4B6B9B?style=flat-square" alt="Desktop" />
  <img src="https://img.shields.io/badge/License-MIT-A31F34?style=flat-square" alt="MIT License" />
</p>

## 项目简介

**InterviewTutor** 是一个本地优先的 AI 技术面试训练系统。它不把面试准备拆成互不相关的聊天记录，而是围绕一个明确目标持续积累岗位信息、简历证据、学习计划、训练结果、错题和复习进度。

系统把工作分成两类：LLM 负责理解意图、讲解知识、评审回答和生成追问；确定性代码负责目标状态、训练阶段、评分结构、知识快照、数据持久化和失败降级。简单问答走低延迟快路，计划调整、观点评审或深度追问才进入更完整的 Agent 链路。

从目标工作台开始：用简历和 JD 找出有原文支撑的准备要点，问导师或查原题，再通过刷题、诊断和模拟面试检查自己能不能答出来。评分、错题与复习进度会回到同一个目标。随包题库见 [knowledge_manifest.json](data/knowledge_manifest.json)，同步后题量可能不同。

| **592 道题** | **16 个有效维度** | **5 种学习与训练模式** | **2 条独立 RAG 链路** |
| :---: | :---: | :---: | :---: |
| 随包结构化题库 | 覆盖 Agent、RAG、评测与工程化 | 学习 / 刷题 / 诊断 / 模拟 / 复习 | 知识检索 / 对话记忆 |

## 静态演示

**在线体验：https://lihongyuan-interviewtutor-ebux.zai.site**（无需安装，进度只保存在你自己的浏览器里）

打开「AI 导师」可以连续提问、从历史消息新建分支，或切到「多轮面试 Demo」自由作答，比较不同答法带来的追问和总结。也可以从工作台开始三题模拟面试，完成后看报告、复习错题。

侧栏还可以体验按 JD 备战、证据检索，查看合成 RAG 评测结果和完整版能力预览。演示使用虚构样例、随包题库和本地规则，无需配置模型或启动 Python 后端。

想在本地运行或自行部署，在仓库根目录执行：

~~~bash
npm --prefix web ci
npm --prefix web run dev:demo
~~~

演示进度只保存在当前浏览器，评分与示例数据仅供体验。部署时运行 `npm --prefix web run build:demo`，只发布 `web/dist-demo/` 内的文件，不带 `.env` 或 `memory/`。详见 [演示流程与部署指南](docs/demo.md)。

![静态演示工作台](docs/assets/screenshots/demo-workspace.png)

## 运行效果

完整版与静态演示共用工作台布局、插画和能力雷达。完整版通过 FastAPI 读取本机的目标、训练记录、学习计划和当前题库。首次使用时先创建目标，之后打开首页会回到最近一次使用的目标。点击「当前面试目标」可以切换目标或修改面试日期。

| 启动方式 | 在仓库根目录执行 | 构建目录 |
| --- | --- | --- |
| 本地完整版 | `npm --prefix web run build`，再运行 `./scripts/start_backend.sh`，打开 <http://127.0.0.1:8001> | `web/dist/` |
| 公开演示 | `npm --prefix web run build:demo`，将构建目录中的文件上传到静态托管服务 | `web/dist-demo/` |

完整版需要先按[快速开始](#快速开始)安装依赖并配置模型。已有桌面版用户重新构建 `web/dist/` 后即可使用新界面。

<details>
<summary>查看静态演示的导师对话、多轮面试、学习报告、题库与模拟面试截图</summary>

以下截图来自独立静态演示，使用随包题库和虚构训练记录。

### 导师对话

试着问「ReAct 和 Plan-and-Execute 怎么选？」，再让导师举例或扮演面试官追问。点击「考考我」可在对话里自测，点击「练这题」则进入正式计分的练习。切换到「只查题库」时，讲解与导师历史分开。

![静态演示导师对话](docs/assets/screenshots/app-tutor.png)

### 多轮面试 Demo

在「AI 导师」顶部切换到「多轮面试 Demo」。围绕同一个 RAG 客服案例，面试官会根据初答追问，再结合补答给出总结。本地规则无法判断答法时，会请你说得更具体。点「改答并开分支」可以保留原练习，换一种思路再试。

![静态演示多轮面试](docs/assets/screenshots/app-interview.png)

### 目标工作台与学习报告

在完整版中，计划、学情和报告按目标保存。演示可以查看近七天的示例答题记录，从报告或错题直接打开原题复练。

![静态演示学习报告](docs/assets/screenshots/app-workspace.png)

### 知识题库

按 `⌘ K` 或 `Ctrl K` 搜索题目、来源和知识点。打开题目后可以查看参考答案、咨询导师或直接练习。收藏按目标保存在当前浏览器。演示固定使用随包 592 题，完整版的题数会随快照变化。

![静态演示知识题库](docs/assets/screenshots/app-bank.png)

### 模拟面试

完整版和演示版均可选 3、5 或 8 道题，连续作答后统一查看报告和逐题反馈。演示工作台可直接开始三题面试，每道题都提供可改写的示例回答。

![静态演示模拟面试](docs/assets/screenshots/app-mock.png)

</details>

## 产品闭环

~~~text
创建面试目标
  ├─ 岗位与公司信息 ──▶ 生成学习计划 ──▶ 对话调整
  ├─ 上传简历 ───────▶ 项目深挖 / 岗位匹配 / 简历拷打
  ├─ 知识学习 ───────▶ 题库 RAG ──────▶ 带引用讲解
  └─ 刷题 / 诊断 / 模拟面试
              │
              ▼
        评分 · 弱项 · 错题
              │
              ▼
        复习队列与计划回流
~~~

每个目标拥有独立的会话、计划、训练进度、报告、简历和向量记忆。训练会话还会固定创建时的知识库快照，避免后台更新造成题目与参考答案跨版本混用。

## 系统架构

~~~text
React 18 + Vite 6
        │
        ▼
FastAPI /api/v1
        │
  ┌─────┼───────────┬──────────────┐
  ▼     ▼           ▼              ▼
对话 Agent  面试工作流   简历分析流水线    知识库服务
LangGraph  阶段与评分   抽取/解析/深挖    检索/快照/同步
  │         │           │              │
  └─────────┴───────────┴──────────────┘
                    │
                    ▼
     JSON / Markdown / SQLite / FAISS
~~~

主对话、显式训练状态机、简历分析和知识服务共享同一目标工作区，但各自保留清晰的数据边界。模型层支持 OpenAI Compatible、OpenAI Responses 和 Anthropic Messages 协议。

## 核心技术实现

### 1. 目标感知 Agent：三条执行路径

主对话图定义在 <code>app/core/agent_builder.py</code>。Analyzer 生成结构化 <code>ExecutionPlan</code>，再根据当前目标、会话状态和请求类型选择计划状态机、Direct Tutor 或多 Worker 链路。

~~~text
用户请求
   │
   ▼
[Session + Context]
   │
   ▼
[Analyzer] 生成 ExecutionPlan
   │
   ├── 计划对话 ──▶ [Plan 状态机] ───────────────────┐
   ├── 简单答疑 ──▶ [Direct Tutor] ──────────────────┤
   └── 复杂任务 ──▶ [Tutor + Judge（按需并行）]      │
                            │                         │
                            ▼                         │
                     [Inquiry（按需）]                │
                            │                         │
                            ▼                         │
                       [Aggregator] ──────────────────┘
                                             │
                                             ▼
                                          保存回复
                                             ├──▶ 返回响应
                                             └──▶ 后台维护
                                                  摘要 · FAISS · 学习画像
~~~

计划路径和 Direct Tutor 可以直接产出回复；只有多 Worker 路径需要 Aggregator 融合结果。Tutor 与 Judge 可按需并行，Inquiry 随后读取已有评审生成追问。路由或模型调用超时时，系统会退回安全路径，而不是让一次失败中断整个会话。

### 2. 混合知识库 RAG：关键词与向量互补

知识学习入口位于 <code>app/interview/learn.py</code>，核心检索位于 <code>app/knowledge/retriever.py</code>。关键词通道按查询词的子串命中比例排序，使用 SQLite FTS5 索引；缺少 jieba 时使用内置的连续中文片段回退。向量通道用兼容的 Embedding 服务编码查询，与题目向量计算余弦相似度。

~~~text
用户问题
   │
   ▼
[当前 KnowledgeSnapshot]
   │
   ├── 关键词检索
   └── 向量检索
   │
   ▼
合并去重 → 阈值过滤 → Top 4
   │
   ▼
题目 + 专家答案 + 差距分析 + 来源
   │
   ▼
[Tutor] 流式生成 ──▶ 回答 + 引用 + snapshot_id
~~~

两路合并时会提升共同命中的题目；Embedding 服务不可用时，题库讲解可回退到本地关键词检索。导师里的「查题库」只使用题库，不带聊天历史、简历或附件，也不联网搜索。引用保留原题与快照，可返回题目查看或练习。

### 3. 对话记忆 RAG：跨会话召回但按目标隔离

题库 RAG 和对话记忆 RAG 共用 Embedding 客户端，但数据库与索引完全分离。可见回复保存后，后台任务抽取问答对并写入当前目标自己的 FAISS；下一轮只召回其他会话中的相关经历。

~~~text
历史问答 ──▶ Embedding ──▶ FAISS（按目标隔离）
                                  ▲
                                  │ 查询
新问题 ──────────────────────────┘
   │
   ▼
相关历史 Top 3
   │
   ▼
会话摘要 + 按需选取的训练记录 + 相关历史 + 近期完整问答 ──▶ Agent
~~~

新会话第一轮就能召回同一目标下其他会话的相关问答。向量查询无结果时，系统会在当前会话尚未摘要、且不在近期窗口内的问答中尝试字符级 Jaccard 匹配。问到复习或备考时，导师还能参考当前目标的岗位、待复习数和最近作答缺口，不直接拼入整份简历或历史答卷。

对话上下文优先保留当前提问，按完整问答选取近期历史，已摘要部分不再重复注入。默认按 8192 token 的窗口估算（可配置 `CHAT_CONTEXT_WINDOW_TOKENS`），扣除输出上限并留约 10% 余量。长度估算基于 UTF-8 字节数，不等于模型实际分词数。

关闭记忆后，会话原文、会话内摘要和手动笔记仍保留；关闭期间的问答不会在重新开启后补录到学习画像或向量索引。清空摘要、画像或向量记录不会删除聊天原文。

### 对话分支与回复详情（本机完整版）

在已保存的消息旁可选择「编辑并开启新分支」「从这里重建上下文」或「重试这条回答」。先预览保留哪些完整问答，再建立独立分支；原会话不变，也不把记忆、简历、附件和计划带过去。打开分支不调用模型。导师输入框支持 `Enter` 发送、`Shift + Enter` 换行，中文选词时不会误发。

可切换本轮模型，并查看上一条回复的上下文估算、服务端首段及模型服务上报的 Token／缓存用量。估算不等于计费，没上报不算零。

### AI 导师语音输入与朗读（仅本机完整版）

点击输入框旁的麦克风，允许使用麦克风后开始录音。停止或达到 30 秒时只在当前页面暂存，点击「转文字」才经本机 Magpie 发送给 WorkBuddy（`workbuddy/workbuddy-transcribe`）。结果追加到输入框，确认或修改后手动发送。可取消；本项目不将录音写入文件或会话历史。使用支持麦克风和录音的本机浏览器。

在导师回复或历史记录下点击「朗读 · Magpie → WorkBuddy」，才会将所选回复的正文经本机 Magpie 发给 WorkBuddy 合成语音。不是离线合成；涉及敏感内容时请勿点击。不会附带整段历史、提问或简历。合成时可取消、播放时可停止，切换会话会释放音频。

需在本机运行 Magpie 并启用 `workbuddy/workbuddy-tts`，默认端口 3425；如更换网关端口，设置后端 `MAGPIE_TTS_PORT` 后重启。使用 WorkBuddy 默认音色，跳过代码块和链接地址，每条正文最多 2000 字。服务不可用时可手动重试，不切换其他语音服务。静态演示版不接入此功能。

### AI 导师联网搜索

输入 `联网搜索：SQLite FTS5 官网文档` 可明确发起搜索。启用后，符合公开资料条件的问题也可能经路由自动触发。系统只把通过校验的公开关键词交给本机 Magpie 的 MCP `web_search`，不附带历史、简历、附件或项目记忆。供应商可能在线处理查询；导师可用公开摘录生成摘要并附来源链接。不调用 `web_fetch`，也不回退到百度。「只查题库」与静态演示不走这条搜索链路。若不可用，请检查 Magpie 的联网搜索设置和网关端口。

### 作品展示：从已确认的证据到一页展示稿

从「目标材料与备战包 → 作品展示」选择已核对的架构题卡，勾选能公开的事实与不确定项，先核对简报，再单独确认生成。新版不会覆盖历史；右侧产物区可以预览、下载 SVG，也可打开 A4 打印版，在浏览器里另存为 PDF。只使用当时确认的条目，不复制原图、擅自补画连线、调用模型、自动同步或发布。删除题卡不撤回已经保存的展示版本，必要时可独立删除所选版本。

### 按 JD 备战：保留检查点、原题和计划差异

在「目标材料与备战包 → 按 JD 备战」手动选择一份简历和一份 JD。每步写入本机检查点：查看带位置的原文证据、匹配固定题库快照中的原题、核对计划追加草案。部分参与、共同负责和明确缺证分别提示，不把候选片段写成已证实的能力。题库支持不足时不补编；更换或删除来源后旧草案不能再推进。确认只在现有计划末尾追加，不覆盖以前的步骤、勾选、笔记或其他草案；重复确认不会重复追加。

默认全程在本机，不调用模型。可单次选择「由模型选择下一步」，仅发送阶段、数量和已许可步骤能力，不发送材料正文、聊天、题目、URL 或目标标识；该操作可能使用当前模型额度。模型只能选择进行一个当前步骤或提示补资料，不能确认计划。脱敏事件记录步骤与条数，「只读回放」不使用模型，也不写入计划或检查点。

### 4. 显式面试工作流：训练阶段由代码控制

刷题、诊断、模拟面试和复习不依赖模型自由决定流程。<code>app/interview/workflow.py</code> 管理出题、作答、评分、追问、复盘与结束条件，Pydantic 模型约束每个阶段的输入和输出。

| 模式 | 执行方式 | 主要反馈 |
| --- | --- | --- |
| 知识学习 | 按问题与可选维度检索题库 | 流式讲解、题目与来源引用 |
| 刷题训练 | 每次一道题，提交后评分 | L1-L5、覆盖点、缺失点、高手答 |
| 能力诊断 | 固定 3 题并覆盖不同维度 | 逐题简评与最终能力基线 |
| 模拟面试 | 连续 3 / 5 / 8 题 | 中途隐藏详细评分，结束后统一报告 |
| 复习队列 | 优先选择到期且低掌握度题目 | 掌握度更新与下次复习时间 |

评分同时观察正确性、深度、权衡推理、工程证据和表达清晰度。训练结果会回写目标进度、错题、弱项和报告，而不是只停留在当前对话。

### 5. 简历驱动训练：从文件到可追问证据

~~~text
PDF / DOCX / Markdown / TXT
          │
          ▼
文本抽取 → 结构化解析
          │
          ├── 项目与经历深挖题
          ├── 岗位 / 公司匹配
          ├── STAR、指标与措辞建议
          └── 简历拷打会话与现场评分
~~~

简历原文件、结构化结果和拷打记录按目标关联。深挖环节可以连接题库，为项目经历补充架构、RAG、评测和工程化方向的追问，但不会把简历内容写入公共题库。

### 6. 动态知识快照：校验通过后再切换

后台同步不会直接覆盖正在使用的数据库。新版本先进入 staging，完成 Markdown 解析、向量增量构建、SQLite 完整性检查和检索冒烟测试，再通过原子指针切换。

~~~text
检查上游版本
  → 下载并安全解压 Markdown
  → 解析与质量门禁
  → 复用旧向量 + 生成变化向量
  → 构建临时 SQLite
  → quick_check / FTS / 向量 / 检索校验
  → 激活新快照或保留旧版本
~~~

同步失败不会影响当前快照；运行时保留回滚候选，并支持通过 API 手动回退。

## 能力矩阵

| 能力域 | 代表能力 | 关键产物 |
| --- | --- | --- |
| 目标工作区 | 岗位、公司、日期、经验等级、归档与恢复 | 目标档案、计划、时间线 |
| 对话 Agent | 意图路由、受控联网、流式中断、上下文估算与分支 | 回复、来源、执行事件与用量 |
| 岗位备战 | JD 与简历原文核对、固定题库原题、检查点和确认 | 证据、追加式计划草案 |
| 题库学习 | 混合检索、知识快照、带引用讲解 | answer、citations、question_ids |
| 面试训练 | 刷题、诊断、模拟面试、复习调度 | 评分、弱项、错题、报告 |
| 简历分析 | 抽取、结构化、深挖、匹配、优化与拷打 | 结构化简历、追问题、改进建议 |
| 长期记忆 | 摘要压缩、跨会话召回、学习画像 | 摘要、FAISS、learner profile |
| 知识维护 | 增量同步、质量门禁、快照与回滚 | SQLite、manifest、release snapshot |
| 多端交付 | Web 开发模式、FastAPI 同源托管、pywebview | Web 工作台、macOS <code>.app</code> |

## 技术栈与代码结构

| 层 | 技术 |
| --- | --- |
| Frontend | React 18、TypeScript、Vite 6、React Router 7、TanStack Query 5、Tailwind CSS 4 |
| Agent Backend | Python、FastAPI、LangGraph、LangChain、Pydantic、NDJSON / SSE |
| LLM Protocols | OpenAI Compatible、OpenAI Responses、Anthropic Messages |
| Retrieval & Memory | SQLite、FTS5、FAISS、jieba、Qwen3 Embedding |
| Resume | pypdf、python-docx、结构化 LLM 解析 |
| Desktop | pywebview、FastAPI 同源静态托管、macOS <code>.app</code> 构建脚本 |
| Testing | pytest、Vitest、Testing Library、TypeScript typecheck |

仅将 Agent 与 RAG 核心模块展开到三级，其余目录保持概览：

~~~text
InterviewTutor/
├── app/                               # Python 后端
│   ├── core/                          # Agent 核心
│   │   ├── agent_builder.py           # LangGraph 节点、路由与聚合
│   │   ├── models.py                  # AgentState / ExecutionPlan
│   │   ├── prompts.py                 # Agent 提示词
│   │   ├── task_plan/                 # 学习计划状态机
│   │   ├── context_rag.py             # 对话上下文与记忆召回
│   │   ├── vector_store.py            # 对话记忆 FAISS
│   │   └── memory.py                  # 会话与目标持久化
│   ├── knowledge/                     # 知识库 RAG
│   │   ├── retriever.py               # 关键词 + 向量混合检索
│   │   ├── repository.py              # SQLite / FTS5 仓储
│   │   ├── indexer.py                 # 题目向量构建
│   │   ├── service.py                 # RAG 服务入口
│   │   ├── snapshot.py                # 知识快照管理
│   │   └── sync.py                    # 增量同步与质量门禁
│   ├── api/                           # FastAPI 路由
│   ├── interview/                     # 面试训练工作流
│   ├── resume/                        # 简历分析
│   ├── prep/                          # JD 证据、检查点与备战草案
│   └── main.py                        # FastAPI 入口
├── web/                               # React 前端
├── knowledge/                         # 题库 Markdown
├── data/                              # SQLite 与知识索引产物
├── memory/                            # 会话、画像与向量数据
├── scripts/                           # 启动、构建与维护脚本
├── tests/                             # 后端测试
├── assets/                            # 图标资源
├── docs/                              # 演示指南、设计说明与评测报告
├── desktop.py                         # 桌面端启动器
├── requirements.txt                   # Python 依赖
├── .env.example                       # 配置示例
├── LICENSE
└── README.md
~~~

## 评测与复现

| 评测 | 内容 |
| --- | --- |
| [RAG v3 实验与十轮优化](docs/eval/rag-v3-ten-rounds.md) · [v2 独立基线](docs/eval/rag-v2-ten-rounds.md) | 合计 **60 道合成问题**（v2 的 24 道，v3 新增 36 道），分开报告。对比关键词、向量、现有混合和两种回填策略。 |
| [真实检索消融](docs/eval/rag-ablation-real-v1.md) · [早期 WorkBuddy 小样](docs/eval/rag-three-arm-workbuddy-canary-v1.md) | 检索使用本机 oMLX 的真实 Qwen3 Embedding。WorkBuddy 是另一次回答实验；v3 没有调用回答模型。 |
| [JD 工作流评测](docs/eval/jd-ten-rounds.md) | 检查原文证据、原题推荐、缺证处理与草案版本。 |

v3 留出集里，关键词在 **18/18** 道都没有返回候选。索引并不为空：当次环境缺少 jieba，回退分词保留较长的中文片段，所有留出问题的最高词面分都低于固定的 0.5 阈值。向量找回了证据，也带回非金标候选。**这是检索覆盖和取舍，不是回答准确率**，实验回填没有替换产品默认。

在仓库根目录复跑离线门槛，不需要模型网关：

~~~bash
PYTHON=./tutor/bin/python bash scripts/check_rag_v3.sh
~~~

## 快速开始

### 环境要求

- Python 3.10+
- 建议 Node.js 22 与 npm（React Router 声明 Node.js 20+）
- 完整版的导师回复和模型评分需要可用的 OpenAI Compatible、OpenAI Responses 或 Anthropic Messages 服务；静态演示不需要
- 可选：OpenAI 兼容的 Embedding 服务，用于向量检索和对话向量记忆。随包已有 SQLite 题库，首次启动不用先重建
- 构建 macOS 应用包时需要 macOS 11+

### 1. 安装依赖

~~~bash
git clone https://github.com/lihongyuan99/InterviewTutor.git
cd InterviewTutor

python3 -m venv tutor
source tutor/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

npm --prefix web ci
~~~

Windows 激活虚拟环境时使用 <code>tutor\Scripts\activate</code>。

### 2. 配置模型

~~~bash
cp -n .env.example .env
cp -n web/.env.example web/.env
~~~

最小的 DeepSeek 配置：

~~~ini
DEEPSEEK_API_KEY=sk-your-api-key
MODEL_NAME=deepseek-chat
~~~

把示例密钥替换成实际密钥，或启动后在左下角「设置」填入其他服务的地址、协议、模型和凭据。用其他服务时可以去掉 DeepSeek 的占位密钥。模型设置保存在 <code>memory/llm_settings.json</code>；读取 API 会对密钥脱敏，但本地文件未加密。只想使用随包题库，可在 `.env` 设置 `KNOWLEDGE_SYNC_ENABLED=false`。

语义检索、简历深挖、对话向量记忆和知识同步需要维度匹配的 Embedding 服务：

~~~ini
KNOWLEDGE_EMBEDDING_BASE_URL=http://127.0.0.1:8000/v1
KNOWLEDGE_EMBEDDING_MODEL=Qwen3-Embedding-0.6B-4bit-DWQ
KNOWLEDGE_EMBEDDING_API_KEY=local
KNOWLEDGE_EMBEDDING_DIM=1024
~~~

随包数据库中的向量为 1024 维。更换模型或维度后必须重新构建索引，不能只修改环境变量。

### 3. 启动 Web 开发模式

一键启动前后端：

~~~bash
./scripts/start_all.sh
~~~

也可以分别启动：

~~~bash
# 终端 1：FastAPI，8000 预留给本地 Embedding 服务
./scripts/start_backend.sh

# 终端 2：Vite
./scripts/start_frontend.sh
~~~

启动后访问：

- Web 工作台：<http://127.0.0.1:5173>
- OpenAPI 文档：<http://127.0.0.1:8001/docs>
- 后端服务：<http://127.0.0.1:8001>（构建了 `web/dist/` 才会在这个地址展示完整版页面）

开发服务默认只监听本机。端口占用时先确认是否已有实例，不要重复启动。更改后端地址时，同步更新前端的 `VITE_API_BASE_URL`；`8000` 默认留给 Embedding。

### 4. 启动桌面模式

~~~bash
./scripts/start_desktop.sh
~~~

脚本在缺少 <code>web/dist</code> 时会安装前端依赖并构建，然后在同一进程内启动 FastAPI 与 pywebview。前端已有旧构建产物时先运行：

~~~bash
npm --prefix web run build
./scripts/start_desktop.sh
~~~

构建 macOS 应用包：

~~~bash
npm --prefix web run build
./scripts/build_macos_app.sh
open dist/InterviewTutor.app
~~~

当前 <code>.app</code> 启动器会记录仓库和 <code>tutor</code> 虚拟环境的绝对路径；移动仓库或重建环境后需要重新构建。

## 主要 API

所有业务接口均位于 <code>/api/v1</code>。完整请求与响应模型以运行时的 <http://127.0.0.1:8001/docs> 为准。

| 分组 | 主要端点 | 用途 |
| --- | --- | --- |
| 对话 | <code>POST /chat</code>、<code>/chat/stream</code>、<code>/chat/interrupt</code> | 普通回复、NDJSON 流式回复与中断 |
| 目标 | <code>GET/POST /tasks</code>、<code>PATCH/DELETE /tasks/{id}</code> | 目标创建、编辑、归档与删除 |
| 计划 | <code>POST /agent/task-plan/*</code> | 计划生成、提案、确认与会话状态 |
| 历史与分支 | <code>/history/*</code>、<code>/history/tasks/{id}/branches</code>、<code>/notes/*</code> | 时间线、独立分支与笔记 |
| 岗位备战 | <code>/goals/{id}/prep/jd-runs</code> | JD 证据匹配、检查点、草案确认与回放 |
| 训练 | <code>POST /interview/start</code>、<code>/answer</code>、<code>/review</code> | 刷题、诊断、模拟与复习 |
| 学习 | <code>POST /interview/ask</code>、<code>/ask/stream</code> | 题库 RAG 与 SSE 流式讲解 |
| 简历 | <code>/resume/upload</code>、<code>/deep-dive</code>、<code>/match</code>、<code>/grill/*</code> | 简历解析、深挖、匹配与拷打 |
| 知识库 | <code>GET /knowledge/questions</code>、<code>GET /knowledge/question?question_id=…</code>、<code>/knowledge/dimensions</code>、<code>/status</code>、<code>/sync</code>、<code>/rollback</code> | 题目目录与详情、维度、快照、同步与回滚 |
| 设置 | <code>GET/PUT /settings/llm</code> | 模型服务与教学风格 |

## 配置与本地数据

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| <code>DEEPSEEK_API_KEY</code> | 空 | DeepSeek 密钥 |
| <code>MODEL_NAME</code> | <code>deepseek-chat</code> | 初始模型名 |
| <code>MAGPIE_WEB_SEARCH_ENABLED</code> | <code>true</code> | 启用受控公开搜索，含显式发起与合格的公开问题路由 |
| <code>MAGPIE_WEB_SEARCH_PORT</code> | <code>3425</code> | 本机 Magpie MCP 端口 |
| <code>RAG_ENABLED</code> | <code>true</code> | 启用对话历史语义召回 |
| <code>RAG_TOP_K</code> | <code>3</code> | 对话历史召回数量 |
| <code>RAG_SIMILARITY_THRESHOLD</code> | <code>0.8</code> | FAISS L2 距离阈值，越小越严格 |
| <code>KNOWLEDGE_DB_PATH</code> | <code>data/knowledge.db</code> | 随包知识数据库 |
| <code>KNOWLEDGE_SYNC_ENABLED</code> | <code>true</code> | 启用后台知识同步 |
| <code>KNOWLEDGE_SYNC_INTERVAL_SECONDS</code> | <code>21600</code> | 成功后的检查周期 |

运行时数据默认写入 <code>memory/</code> 并被 Git 忽略，包括对话、摘要、计划、训练评分、简历和向量索引。

- <code>memory/</code> 未做静态加密，不要提交到版本库或发送给不可信对象。
- “本地优先”指应用和持久化在本地；模型请求仍会发送给你配置的服务商。
- 简历上传上限为 10 MB；扫描版图片 PDF 暂不支持 OCR。
- 知识同步会访问 GitHub。联网搜索和语音经过本机 Magpie；其在线供应商可能处理公开关键词、录音或选中的朗读正文。本机网关不等于完全离线。

## 知识库维护

当前随包基线：

| 项目 | 值 |
| --- | --- |
| 上游 | <code>ranxi2001/zero2Agent</code> 的 <code>learn-agent-interview</code> |
| 提交 | <code>f7c2e45eacb18546dd879a589c12664ef82d2087</code> |
| 题目 / 有效维度 | 592 / 16 |
| 解析警告 | 0 |
| Embedding | Qwen3-Embedding-0.6B-4bit-DWQ，1024 维 |

实际值以 [knowledge_manifest.json](data/knowledge_manifest.json) 为准。

手动构建与评测：

~~~bash
# 只解析 Markdown 并输出 JSON，不调用 Embedding、不写 SQLite
tutor/bin/python scripts/build_knowledge_index.py --parse-only --output /tmp/interviewtutor-parse

# 完整重建 SQLite、Embedding 与 manifest
tutor/bin/python scripts/build_knowledge_index.py

# 检索评测：Hit@K、MRR、Recall@5
tutor/bin/python scripts/eval_retrieval.py
~~~

## 测试与验证

~~~bash
# 后端
tutor/bin/python -m pytest tests/

# 前端
npm --prefix web test
npm --prefix web run typecheck
npm --prefix web run build
~~~

测试覆盖 Agent 快路与延迟、目标工作区、题库解析/检索/同步/API、面试状态机、简历抽取与联动、模型协议以及前端目标和知识设置交互。

## 许可

项目代码采用 [MIT License](LICENSE)。知识库内容来自外部上游；公开发布或商业使用前，请单独确认内容许可并保留来源信息。

---

> InterviewTutor 提供的是训练反馈与知识辅助。涉及真实求职材料、隐私数据或最终面试决策时，请复核模型输出、第三方服务的数据政策和题库来源授权。
