# InterviewTutor 静态演示

这是面向访客的独立前端。初次打开时，访问者会看到一个 AI Agent 应用工程师的示例目标，可以直接开始训练。完整项目仍通过 [原来的启动方式](../README.md#快速开始)运行。

![InterviewTutor 静态演示工作台](assets/screenshots/demo-workspace.png)

## 体验一轮面试

1. 在工作台点击「开始模拟面试」，使用「填入示例回答」，也可以改写后提交。每题都会显示命中的评分要点和改进建议。
2. 三题答完后点击「完成并查看报告」。沿用示例回答时，第一题还缺少规划与执行分离、检查点与失败恢复两个要点。
3. 点击「复习本场错题」，再次填写示例。这次回答包含补充的要点。得分达到 75 分后，该题会从错题队列移除。
4. 回到「学习报告」查看能力分布和最近的训练记录。点击顶部「演示模式」可在「示例历史」和「从零体验」之间切换，也可单独重置当前场景。

也可以按 ⌘ K 或 Ctrl K 搜索 BM25，打开原题、收藏或练习。简历分析页使用虚构的知识库项目，点击「开始项目深挖」可体验另一组问答。

## 启动与构建

使用 Node.js 22 和 npm。在仓库根目录运行以下命令。

```bash
cd web
npm ci
npm run dev:demo
```

构建并在本地预览正式产物时，在 `web/` 下运行以下命令。

```bash
npm run build:demo
npm run preview:demo
```

通过终端显示的 HTTP 地址访问。直接双击 `index.html` 时，浏览器可能阻止模块或题库加载。

## 部署静态站点

| 设置 | 值 |
| --- | --- |
| 项目根目录 | 仓库根目录，需保留 `data/knowledge_parsed.json` |
| 安装命令 | `npm ci --prefix web` |
| 构建命令 | `npm run build:demo --prefix web` |
| 发布目录 | `web/dist-demo` |
| 环境变量、数据库、后端 | 均不需要 |

可直接将发布目录**内的文件**上传至静态托管服务。保留 `index.html`、`assets/` 和 `NOTICE.txt` 的相对位置。使用相对资源路径和哈希路由，支持站点根路径与子目录，不需要服务端重写规则。发布后检查首页、直接刷新 `#/bank`、提交回答和重置演示。

仅发布构建产物。仓库里的 `.env`、`memory/`、`data/knowledge_runtime/`、桌面版 `web/dist/` 均不属于演示包。默认源码链接指向 [InterviewTutor](https://github.com/lihongyuan99/InterviewTutor)，使用派生仓库时可在 [App.tsx](../web/demo/App.tsx) 中调整。

## 演示数据与完整项目的区别

- 目标、简历和初始训练均为虚构样例。示例历史含 20 次作答、2 场模拟；统计和趋势来自这些作答。也可切换到「从零体验」，从空记录开始。完成训练会更新累计数、能力雷达、计划和错题，评分仅供体验。
- 本地练习用精选题的关键词规则评分，其他题对照参考答案自评。AI 导师检索本地题库原文。完整项目的模型调用、语义检索、简历上传和跨会话记忆需要启动后端。
- 进度、答题草稿、最近 40 份报告和 10 轮提问存在本浏览器的 localStorage 中。不同浏览器不共享数据。访客在共用设备上体验后可通过「演示模式 → 重置演示」清除进度。
- 题库由 [zero2Agent 的面试通关 Markdown](https://github.com/ranxi2001/zero2Agent/tree/f7c2e45eacb18546dd879a589c12664ef82d2087/learn-agent-interview) 解析，来自仓库随包的 [592 题快照](../data/knowledge_manifest.json)。静态站点会向浏览器下发整个题库，请保留 [来源与许可说明](../web/demo/public/NOTICE.txt)。更换题库后，运行 `npm test` 检查预置题目是否仍存在。

<details>
<summary>演示视觉素材与生成提示词</summary>

工作台插画和头像使用内置 imagegen 生成，转换为 WebP 后随前端发布。纸飞机标志为本地绘制的 SVG。

[工作台插画](../web/demo/assets/flight.webp)

```text
Use case: illustration-story. A VERY WIDE panoramic 3:1 horizontal web header illustration asset, full-bleed artwork ONLY, no writing, no UI or borders. Composition: the leftmost 35% is soft EMPTY powder light blue sky, almost white at the far left, clean negative space. On the right half at x=66% is the only character: one adorable white small chibi AI robot mascot RIDING astride a single oversized white folded origami paper airplane, happily flying up slightly to the RIGHT. Flying hero pose, one arm waving up. The white plane has sharp graphic triangular folds, icy periwinkle blue and saturated royal blue undersides. Robot features smooth rounded white space suit, large rounded squircle head, glossy dark midnight navy visor with two happy bright cyan curved smiling eyes, blue circular ear pieces, little antenna with blue ball, a flowing royal blue scarf fluttering back to left. Distinct, iconic and expressive, very lovable. Robot and plane together take up 42% of image WIDTH and 76% HEIGHT with good breathing room top and bottom, nothing cropped. A thin medium blue dashed curved flight trail makes a single playful loop behind it to the left in the sky. Background: dreamlike bright sunny sky gradients from powder blue on left to vivid pastel sky blue on right, fluffy tumbling sunlit white cumulus clouds around the lower and right edges with delicate lavender blue shade, tiny distant pale blue modern city skyline low at bottom right peeking out of clouds, a few glinting white and golden four-point sparkles for motion. Bright and optimistic. Style: polished premium Japanese anime gouache digital illustration, graphic silhouettes with controlled elegant fine blue linework, dimensional cel shading and luminous highlights, dreamy painted clouds. Bold rich cobalt accents, clean clear shapes, airy. No letters, no logo, no typography, no watermarks, no airplanes other than one origami paper plane, no people.
```

[演示头像](../web/demo/assets/avatar.webp)

```text
Use case: illustration-story. A single square profile avatar illustration for a modern Chinese interview prep app. Very tight head and shoulders avatar of a friendly young adult Chinese male software developer, looking a little to the right, with tousled short dark navy hair, natural warm peach skin, dark eyes, a subtle confident smile, wearing a cobalt blue hoodie over white tshirt. High quality modern anime editorial cel illustration, crisp ink, cool bright pastel accents, stylish and expressive. Big face, fills frame, hair near the top edge. Solid pale sky-blue background, no other elements, no circle frame, no text or symbols. Designed to look clear at 40px.
```

</details>
