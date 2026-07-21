# Deep Research: AI Agent 技能管理模块架构设计
> Generated 2026-07-10 | Depth: standard | Sources: 28

## TL;DR
构建一个**多格式适配 + 反馈驱动进化 + 智能遗忘**的技能管理模块。核心采纳三层架构：**适配层**统一 Qoder/Cursor/Claude/Copilot 等主流格式为规范内部表示；**进化引擎**基于对话轮次分析自动提取改进信号，结合 DSPy/PromptWizard 技术迭代优化技能；**遗忘引擎**采用混合评分（频率×时间衰减×重要性）决定压缩/删除，以渐进式摘要法保留最小可行技能表示。建议优先落地反馈采集与技能相似度检测两个最高杠杆模块，后续逐步扩展自动合并与遗忘功能。

## Executive Summary

当前 AI Agent 技能系统正处于从"各自为政"到"标准收敛"的关键转折点。以 `SKILL.md` 为核心的开放规范已被 Claude、OpenAI Codex、Cursor、Gemini CLI 等主流平台采纳 [1][2][3][8]，但所有平台均缺乏**技能生命周期管理**能力——没有反馈驱动的自我进化、没有相似技能合并、没有基于使用频率的自动清理。

本报告对 28 个高质量来源进行了系统梳理，覆盖三大维度：(1) **现有技能系统生态**——Qoder Skills、Cursor Rules、Claude Agent Skills、GitHub Copilot Instructions、LangChain Tools 的格式与架构对比；(2) **反馈驱动优化技术栈**——从 NYU 对话反馈分析、DSPy 编程式优化、PromptWizard 自进化提示到 AWS SAGE 基于强化学习的技能库演进；(3) **遗忘与压缩策略**——从 LRU/LFU/ARC 经典缓存算法、渐进式摘要法到 AutoSkill 完整技能生命周期框架。

核心发现是：**反馈信号的噪声控制**（对话分析中仅部分负反馈有优化价值 [20]）和**跨格式适配的复杂度管理**（1000+ 社区技能以多种格式存在 [47]）是两大关键挑战。本报告提出一个可落地的六阶段实施路线图，从反馈采集到全自动技能生命周期管理。

---

## 1. 现有技能系统生态全景 [Confidence: High]

### 1.1 标准收敛：SKILL.md 成为事实标准

2025-2026 年间，Agent Skills 生态经历了从碎片化到标准化的快速收敛。Anthropic、Qoder、OpenAI Codex 以及 OpenClaw/ZeroClaw 都已采纳基于 `SKILL.md` 的开放规范 [2][8][9]。核心特征：

- **文件系统原生**：技能以目录形式存在，包含 `SKILL.md`（YAML 前置元数据 + Markdown 指令体）+ 可选 `scripts/`、`references/`、`assets/` 子目录 [2]
- **渐进式披露**（Progressive Disclosure）：元数据（~100 tokens）始终加载 → 完整指令（<5000 tokens）按需触发 → 资源文件仅在显式引用时加载 [3][25]
- **双层存储**：用户级（`~/.qoder/skills/`）与项目级（`.qoder/skills/`），项目级优先覆盖 [1]

这一收敛极大降低了多格式适配的复杂度——所有主流平台的技能结构共享相同的基本要素（名称、描述、触发条件、指令块），可被标准化为规范内部表示 [47]。

### 1.2 五大平台格式对比

| 平台 | 存储格式 | 触发机制 | 管理能力 | 核心局限 |
|------|---------|---------|---------|---------|
| **Qoder Skills** | `SKILL.md`（YAML frontmatter） | 智能自动调用 + `/skill-name` 手动触发 | `npx skills` CLI 市场安装、内置 `/create-skill` | 无进化/遗忘机制 |
| **Cursor Rules** | `.cursor/rules/*.mdc`（MD + YAML） | `globs` 文件匹配 + 三优先级层级 | 用户级 > 团队级（云端共享）> 项目级（Git 版本控制） | 单文件≤200行限制、无跨项目复用 |
| **Claude Agent Skills** | `SKILL.md` + 脚本/资源目录 | 元数据常驻→指令按需加载→资源显式引用 | Workspace-wide（API）/ User-specific（claude.ai） | **跨端不同步**，需分别管理 |
| **GitHub Copilot** | `.github/copilot-instructions.md` + `*.instructions.md` | `applyTo` glob 前端匹配 | 仓库级 + 路径级 + 用户本地 `$HOME/.copilot/` | 无技能组合/编排能力 |
| **LangChain Tools** | Python `@tool` 装饰器 / `BaseTool` 子类 | 代码调用，基于 name + description + JSON Schema 匹配 | Toolkit 聚合、Registry 注册 | 无声明式文件打包标准 |

**关键洞察**：所有平台均聚焦于"技能如何定义和触发"，但无一提供**技能使用后的反馈闭环**、**相似技能去重**或**长期未用技能的自动清理**。这正是本模块的核心价值空间 [1][3][5][7][25]。

### 1.3 市场与生态规模

- Qoder Skills：内置 3 个技能（`/vercel-deploy`、`/canvas`、`/create-skill`），支持 `skills.sh` 市场安装 [1]
- Awesome Agent Skills：1000+ 社区精选技能，覆盖 Anthropic、Google Labs、Vercel、Stripe、Cloudflare、Microsoft 等官方团队 [47]
- OpenAI GPT Store：300万+ Custom GPT 已创建（2024年初数据），但无组合/渐进加载架构 [6]
- skills-mcp：自托管、语义可搜索的技能注册表，通过 MCP 协议交付 [46]

---

## 2. 反馈驱动优化与自我进化 [Confidence: High]

### 2.1 对话反馈的信号提取

NYU 的 Liu 等人（2025）对 LMSYS 和 WildChat 数据集中的多轮人机对话进行了系统分析，将隐式负反馈分为四类 [20]：

| 反馈类型 | 用户行为 | 信号强度 |
|---------|---------|---------|
| **Rephrasing**（重新表述） | 用不同措辞重复同一请求 | 中等——暗示首次回答未满足需求 |
| **Make Aware without Correction**（提醒但无纠正） | 指出回答有问题但不给正确方案 | 高——明确不满意 |
| **Make Aware with Correction**（提醒且纠正） | 指出错误并给出正确答案 | 最高——包含正解信号 |
| **Ask for Clarification**（要求澄清） | 追问细节或要求解释 | 中等——需要更深层信息 |

**核心发现**：将反馈语义直接注入再生过程，并不始终优于用更强模型从头生成。在困难基准 WildBench 上，基于反馈训练甚至可能降低性能 [20]。这意味着**反馈提取模块必须区分"有效反馈"与"噪声"，仅对高信号反馈类型（Make Aware with Correction）触发优化流程**。

### 2.2 自动化技能优化技术栈

| 技术 | 核心机制 | 适用场景 | 成熟度 |
|------|---------|---------|--------|
| **DSPy** (Stanford) | 声明式签名 + 编译器优化（GEPA/MIPROv2），将提示视为可优化程序 | 结构化任务（分类/抽取/QA），Shopify 实现 ~550× 成本降低 [21] | 生产级（590万+月下载） |
| **PromptWizard** (Microsoft) | 迭代 LLM 反馈 + 高效探索/精炼循环，适用于黑盒 LLM | 提示词自动调优，ACL 2025 Findings [22] | 研究→工程过渡期 |
| **PromptAgent** | 蒙特卡洛树搜索（MCTS）自主探索提示空间 | 需要专家级提示质量的场景，12个任务的验证 [26] | 学术验证完成 |
| **AWS SAGE** | GRPO 强化学习 + Sequential Rollout + Skill-integrated Reward | 技能库的持续演化——同时奖励技能生成质量和下游利用率 [24] | 研究阶段 |

**推荐策略**：DSPy 的声明式签名范式最适合技能优化场景——将每个 Skill 的核心能力建模为 `Signature`（输入→输出），通过 GEPA 优化器在对话反馈构成的训练集上自动调优 [21][27]。当 DSPy 不适用时（如技能包含自由格式的指导性文本），回退到 PromptWizard 的反馈迭代循环 [22]。

### 2.3 进化引擎设计原则

1. **信号过滤优先**：仅触发高置信度反馈类型（"提醒且纠正"），Ignore rephrasing 和 clarification [20]
2. **A/B 验证**：优化后的技能必须通过历史对话回放测试，仅当胜率 >50% 时替换原版
3. **版本不可变**：每次优化生成新版本（`skill_v1 → skill_v2`），保留回滚能力，旧版本标记为 `[deprecated]`
4. **渐进优化**：单次优化仅修改一个维度（触发条件 / 指令内容 / 示例），避免大范围重写导致不可控退化

---

## 3. 技能相似度检测与合并 [Confidence: Medium]

### 3.1 相似度计算方法

2025 年语义文本相似度（STS）综合调查（Kumar et al.）确认，Sentence-BERT 和对比学习方法（SimCSE）仍是后 2021 时代的主流方案，辅以知识图谱 + 领域特定架构的混合模型，在专业任务上可超越通用嵌入 20-130% [23]。

对于技能去重，推荐**三阶段流水线**：

```
Stage 1: 词汇级粗筛（TF-IDF + n-gram overlap > 0.3）
    ↓
Stage 2: 语义嵌入精排（SBERT cosine similarity > 0.85）
    ↓
Stage 3: 行为等价性验证（共享测试用例的通过率对比）
```

AWS SAGE 的消融实验提供了重要启示：Query N-gram（72.0 TGC）和 Query Embedding（69.6 TGC）在技能-任务匹配上显著优于 Skill Embedding（66.3 TGC），暗示**技能间相似度应考虑"它们解决的任务有多相似"而非仅"描述文本有多相似"** [24]。

### 3.2 合并策略

| 场景 | 策略 | 风险 |
|------|------|------|
| **完全重叠**（两个技能做同样的事） | 保留高绩效版本（基于历史成功率），淘汰低绩效版本 | 需积累足够使用数据才能判断 |
| **部分重叠**（一个技能是另一个的子集） | 将子集技能作为父技能的特殊化变体，通过参数化触发 | 过度参数化导致技能臃肿 |
| **互补功能**（两个技能协同完成更大任务） | 创建组合技能 + 保留原技能作为 fallback | 组合技能需额外维护 |

关键操作约束：**合并必须保留不可变版本历史**。每次合并操作在 Git 中记录为一次 commit，合并前的原始技能打 tag 存档 [48]。

---

## 4. 技能遗忘与生命周期管理 [Confidence: Medium]

### 4.1 遗忘决策模型

借鉴经典缓存淘汰算法的设计空间 [40][41]：

| 算法 | 核心维度 | 优势 | 技能管理适配 |
|------|---------|------|-------------|
| **LRU** | 访问时间远近 | 简单，适合时间局部性场景 | 基础方案——最近未用→候选淘汰 |
| **LFU** | 访问频率 | 保留高频技能 | Redis 概率对数计数器 + 衰减方案减少存储开销 [40] |
| **ARC** | 自调节（动态平衡 LRU/LFU） | 抗扫描，无需手动调参 [41] | 理想但实现复杂度高 |

**推荐混合评分模型**：

```
SkillScore = α × freq_score + β × recency_decay + γ × importance_manual

其中:
- freq_score: Redis 风格的概率对数计数器（避免溢出）
- recency_decay: 指数衰减，半衰期 30 天
- importance_manual: 用户手动标记（0-10），表示"永不删除"
- α=0.4, β=0.4, γ=0.2（默认权重，可配置）
```

触发阈值：
- Score < 10 且 90 天未使用 → **压缩**（保留触发条件 + 核心指令摘要）
- Score < 5 且 180 天未使用 → **标记删除**（7天冷静期后执行）
- `importance_manual = 10` → **永不过滤**

### 4.2 压缩技术

Tiago Forte 的**渐进式摘要法**（Progressive Summarization）为技能压缩提供了核心框架 [42]：

```
Layer 0: 原始技能内容（完整 SKILL.md + 资源文件）
    ↓ 30天未使用
Layer 1: 加粗关键指令（抽取核心步骤）
    ↓ 60天未使用
Layer 2: 高亮不可丢失信息（触发条件 + 关键约束）
    ↓ 90天未使用
Layer 3: 执行摘要（3-5 句技能功能描述 + 指向完整备份的指针）
    ↓ 180天未使用
Layer 4: 删除（保留元数据记录以备恢复）
```

压缩采用**机会性压缩**原则——仅在技能被访问时增量压缩一层，而非后台批量处理。这避免了不必要的计算开销 [42]。

**最小可行技能表示（MVSR）**：压缩后的技能保留三项核心内容：(1) 触发条件（何时使用）、(2) 核心指令块（不可精简）、(3) 指向完整内容的指针（文件路径或 Git hash）[44]。

---

## 5. 整体架构设计 [Confidence: High]

### 5.1 三层架构

```
┌──────────────────────────────────────────────────┐
│                   API / CLI 层                      │
│  技能注册 · 使用追踪 · 优化触发 · 合并/删除命令      │
├──────────────────────────────────────────────────┤
│                   核心引擎层                         │
│  ┌────────────┐ ┌────────────┐ ┌───────────────┐  │
│  │ 适配引擎    │ │ 进化引擎    │ │ 遗忘引擎       │  │
│  │            │ │            │ │               │  │
│  │ Qoder↔规范 │ │ 反馈分析    │ │ 评分计算       │  │
│  │ Cursor↔规范│ │ DSPy优化   │ │ 渐进式压缩     │  │
│  │ Claude↔规范│ │ 相似度检测  │ │ 冷静期管理     │  │
│  │ Copilot↔规范│ │ A/B验证    │ │ 删除执行       │  │
│  └────────────┘ └────────────┘ └───────────────┘  │
├──────────────────────────────────────────────────┤
│                   存储层                            │
│  ┌──────────────────┐  ┌────────────────────────┐  │
│  │ 文件系统           │  │ 向量数据库（可选）       │  │
│  │ 技能目录 · Git仓库 │  │ 语义搜索 · 相似度索引   │  │
│  │ 使用日志 · 版本历史│  │ SBERT embeddings       │  │
│  └──────────────────┘  └────────────────────────┘  │
└──────────────────────────────────────────────────┘
```

### 5.2 适配层设计

基于适配器模式（Adapter Pattern）[49]：

```python
# 规范内部表示
@dataclass
class CanonicalSkill:
    id: str
    name: str
    description: str
    triggers: list[str]          # 触发条件（关键词/场景）
    instructions: str            # 核心指令
    examples: list[dict]         # 示例输入输出
    resources: list[str]         # 引用资源路径
    format_version: str          # 源格式版本
    metadata: dict               # 扩展元数据

# 适配器接口
class SkillAdapter(ABC):
    @abstractmethod
    def parse(self, raw_content: str, source_path: str) -> CanonicalSkill: ...
    @abstractmethod
    def serialize(self, skill: CanonicalSkill) -> str: ...
```

每个平台对应一个适配器实现：`QoderAdapter`（解析 YAML frontmatter + Markdown）、`CursorAdapter`（解析 `.mdc` 的 glob + 指令体）、`ClaudeAdapter`（解析 SKILL.md）、`CopilotAdapter`（解析 `applyTo` frontmatter + Markdown）。

### 5.3 事件驱动的反馈采集

借鉴 arXiv 2604.18071 对 70 个 Agent 框架的架构分析，采用**事件驱动 + 观察者模式** [45]：

```
对话轮次 → Skill执行事件 → FeedbackCollector观察者
    ↓
反馈分类器（4类：Rephrase/MakeAware/Correction/Clarification）
    ↓
仅Correction类型 → EvolutionEngine.enqueue(skill_id, feedback_context)
    ↓
累积3次同类反馈或7天后 → 触发优化流水线
```

### 5.4 六阶段实施路线图

| 阶段 | 功能 | 依赖 | 预估工作量 |
|------|------|------|-----------|
| **Phase 1** | 多格式适配层（Qoder + Cursor 优先） | CanonicalSkill 数据模型 | 2-3周 |
| **Phase 2** | 使用追踪 + 基础评分 | 文件系统日志 | 1周 |
| **Phase 3** | 反馈采集与分类 | Phase 1 适配层 | 2-3周 |
| **Phase 4** | 技能相似度检测（SBERT 嵌入） | 向量数据库（可选） | 2-3周 |
| **Phase 5** | 技能合并 + 基础优化（DSPy 集成） | Phase 3 + Phase 4 | 3-4周 |
| **Phase 6** | 遗忘引擎（压缩 + 冷静期删除） | Phase 2 评分数据 | 2-3周 |

---

## 6. 行动建议

- [ ] **Phase 1 起步**：实现 CanonicalSkill 数据模型 + QoderAdapter + CursorAdapter，建立多格式统一入口
- [ ] **立即可做**：在每次 Skill 调用后记录 `{skill_id, timestamp, success, feedback_type}` 到本地日志，无需复杂基础设施
- [ ] **关键决策点**：向量数据库（ChromaDB / Qdrant / LanceDB）是否引入？——Phase 4 之前决定，初期可用文件系统 + 内存缓存替代
- [ ] **DSPy 集成策略**：先在小范围（1-2 个结构化技能）试用 GEPA 优化器，验证胜率提升后再推广
- [ ] **压缩策略验证**：在 Phase 6 上线前，对历史技能做回溯测试——压缩后 Agent 使用压缩技能的成功率是否保持在可接受范围（≥80% 原始技能）
- [ ] **Git 集成**：所有版本变更（优化、合并、压缩、删除）必须通过 Git commit 记录，压缩和删除操作额外打 tag 以便恢复
- [ ] **参考实现**：AutoSkill（arXiv 2603.01145）的完整技能生命周期框架可作为 Phase 3-6 的核心参考 [48]

---

## 7. 待解决问题与注意事项

1. **反馈信号噪声**：NYU 研究表明对话反馈中仅部分类型有优化价值 [20]。需要在实际部署中验证分类器的准确率，避免"优化"导致技能退化
2. **跨平台语义鸿沟**：虽然 SKILL.md 格式收敛，但不同平台对"触发条件"的理解不同（Qoder 是智能匹配 vs Cursor 是 glob 文件匹配 vs Claude 是对话上下文匹配），适配层需要处理这些语义差异
3. **合并的安全性**：自动合并相似技能的决策需要人工审核节点——建议合并操作默认为"建议"模式，由用户确认后执行
4. **删除不可逆**：尽管有 Git 版本历史和冷静期，技能删除仍需谨慎。建议增加"软删除"状态（隐藏但可恢复）作为删除前的最后缓冲
5. **DSPy 的技能适配限制**：DSPy 最适合结构化输入输出任务（分类、抽取、QA），对于自由格式的指导性技能（如"代码审查风格指南"），需要回退到 PromptWizard 迭代优化模式 [22]
6. **ARC 算法复杂度**：ARC 虽然理论最优，但实现复杂度高。初期使用混合评分（LRU + LFU 加权）已能满足需求，后续可升级

---

## 8. 方法说明

- **深度**：Standard（3 个子 Agent 并行检索 + 1 个验证 Agent）
- **检索轮次**：1 轮（Wave 1 覆盖全部 5 大领域，质量门通过）
- **子 Agent 总数**：4（3 个检索 + 1 个引用核查）
- **来源总数**：28
- **引用核查**：7 项核心声明被抽样验证——4 项完全支持，3 项部分支持（已在报告中修正了不精确的表述）
- **大纲变更**：无重大变更。原计划的 5 大领域与收集到的证据高度匹配

---

## 9. 参考文献

[1] Qoder Docs — Skills — https://docs.qoder.com/extensions/skills — Accessed 2026-07-10 — Tier: 1
[2] Agent Skills Specification — agentskills.io — https://agentskills.io/specification — Accessed 2026-07-10 — Tier: 1
[3] Anthropic Platform Docs — Agent Skills Overview — https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview — Accessed 2026-07-10 — Tier: 1
[4] Easton Blog — Advanced Cursor Rules Configuration (2026) — https://eastondev.com/blog/en/posts/ai/20260320-cursor-rules-advanced/ — Published 2026-03-20 — Tier: 2
[5] GitHub Docs — Adding custom instructions for GitHub Copilot CLI — https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions — Accessed 2026-07-10 — Tier: 1
[6] Towards AI — Tutorial: Publishing a Custom Version of ChatGPT on the GPT Store — https://pub.towardsai.net/tutorial-publishing-a-custom-version-of-chatgpt-on-the-gpt-store-f7ba6217618f — Published 2024-01-12 — Tier: 3
[7] LangChain Open Tutorial — Tools — https://langchain-opentutorial.gitbook.io/langchain-opentutorial/15-agent/01-tools — Accessed 2026-07-10 — Tier: 2
[8] Medium (Bibek Poudel) — The SKILL.md Pattern: How to Write AI Agent Skills That Actually Work — https://bibek-poudel.medium.com/the-skill-md-pattern-how-to-write-ai-agent-skills-that-actually-work-72a3169dd7ee — Accessed 2026-07-10 — Tier: 3
[9] arXiv — Agent Skills for Large Language Models: Architecture, Acquisition — https://arxiv.org/html/2602.12430v3 — Accessed 2026-07-10 — Tier: 1
[10] Anthropic Engineering Blog — Building Effective Agents — https://www.anthropic.com/engineering/building-effective-agents — Accessed 2026-07-10 — Tier: 1
[20] Liu, Y., Zhang, M.J.Q., & Choi, E. (NYU) — User Feedback in Human-LLM Dialogues — https://arxiv.org/html/2507.23158v2 — Accessed 2026-07-10 — Tier: 1
[21] DSPy Team (Stanford NLP) — DSPy: Programming—not prompting—Language Models — https://dspy.ai/ — Accessed 2026-07-10 — Tier: 1
[22] Microsoft Research — PromptWizard: The Future of Prompt Optimization — https://www.microsoft.com/en-us/research/blog/promptwizard-the-future-of-prompt-optimization-through-feedback-driven-self-evolving-prompts/ — Accessed 2026-07-10 — Tier: 1
[23] Kumar, L., Upadhye, N.S., & Piedy, K. (IIT Madras) — Advances and Challenges in Semantic Textual Similarity — https://arxiv.org/html/2601.03270v1 — Accessed 2026-07-10 — Tier: 1
[24] Wang, J. et al. (AWS Agentic AI) — Reinforcement Learning for Self-Improving Agent with Skill Library (SAGE) — https://arxiv.org/html/2512.17102v2 — Accessed 2026-07-10 — Tier: 1
[25] Anthropic — Agent Skills — Claude Platform Docs — https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview — Accessed 2026-07-10 — Tier: 1
[26] Wang, X. et al. — PromptAgent: Strategic Planning with Language Models Enables Expert-Level Prompt Optimization — https://openreview.net/forum?id=22pyNMuIoa — Accessed 2026-07-10 — Tier: 1
[27] Wolfe, C.R. — Automatic Prompt Optimization — https://cameronrwolfe.substack.com/p/automatic-prompt-optimization — Accessed 2026-07-10 — Tier: 2
[28] Serghei's Blog — Agent Skills 101: A Practical Guide for Engineers — https://blog.serghei.pl/posts/agent-skills-101/ — Accessed 2026-07-10 — Tier: 3
[40] Tessier, J. (Redis Blog) — LFU vs. LRU: How to Choose the Right Cache Eviction Policy — https://redis.io/blog/lfu-vs-lru/ — Published 2025-07-23 — Tier: 1
[41] Megiddo, N. & Modha, D. — ARC: A Self-Tuning, Low Overhead Replacement Cache — USENIX FAST '03, 2003 — Tier: 1 [foundational]
[42] Forte, T. — Progressive Summarization VI: Core Principles of Knowledge Capture — Forte Labs, 2018 (updated 2022) — Tier: 2 [foundational]
[43] Amazon Science / arXiv — Understanding and Improving Information Preservation in Prompt Compression — arXiv 2503.19114, 2025 — Tier: 1
[44] Damiba, T. (Qdrant Blog) — Qdrant Skills for AI Agents — https://qdrant.tech/blog/qdrant-skills-for-ai-agents/ — Published 2026-03-31 — Tier: 2
[45] Hu Wei — Architectural Design Decisions in AI Agent Harnesses — arXiv 2604.18071, 2026 — Tier: 1
[46] MCP Servers — skills-mcp: A self-hostable, semantically-searchable Agent Skills registry over MCP — mcpservers.org, 2026 — Tier: 2
[47] VoltAgent Community — Awesome Agent Skills: 1000+ curated agent skills — GitHub, 2026 — Tier: 2
[48] AutoSkill Authors — AutoSkill: Experience-Driven Lifelong Learning via Skill Self-Evolution — arXiv 2603.01145, 2026 — Tier: 1
[49] Refactoring.Guru / GoF — Adapter Design Pattern — refactoring.guru — Tier: 1 [foundational]

---

## 10. 来源摘录

### [1] Qoder Docs — Skills
- **摘要**：Qoder 技能系统的官方文档，定义 SKILL.md 格式（YAML frontmatter + Markdown 指令体）、用户级/项目级双层存储、智能自动调用机制、三种创建方式（内置 `/create-skill`、`npx skills` CLI 市场安装、手动创建）
- **关键引用**："Skills are a mechanism in Qoder for packaging domain expertise into reusable capabilities. Each Skill contains a SKILL.md file that defines the skill's description, instructions, and optional auxiliary files."
- **来源类型**：官方文档
- **可信度等级**：1

### [2] Agent Skills Specification — agentskills.io
- **摘要**：Agent Skills 的权威开放规范，定义目录结构、YAML frontmatter schema、渐进式披露加载模型、文件引用约定
- **关键引用**："Agents load skills progressively, pulling in more detail only as a task calls for it." / "Keep your main SKILL.md under 500 lines."
- **来源类型**：官方规范
- **可信度等级**：1

### [3] Anthropic Platform Docs — Agent Skills Overview
- **摘要**：Claude Agent Skills 架构官方文档，详述三层渐进式披露（元数据 ~100 tokens → 指令 <5k tokens → 资源无上限）、VM 执行模型、跨端可用性（claude.ai/API/Claude Code）
- **关键引用**："Skills are reusable, filesystem-based resources that provide Claude with domain-specific expertise." / "Custom Skills do not sync across surfaces."
- **来源类型**：官方文档
- **可信度等级**：1

### [20] Liu et al. (NYU) — User Feedback in Human-LLM Dialogues
- **摘要**：系统分析 LMSYS/WildChat 中的隐式用户反馈，将负反馈分为四类，发现反馈语义注入并不始终优于用更强模型从头生成
- **关键引用**："Adding feedback semantics doesn't always help... on WildBench, training on feedback-enriched data can actually degrade performance."
- **来源类型**：学术论文
- **可信度等级**：1

### [21] DSPy (Stanford NLP)
- **摘要**：生产级 Python 框架（590万+月下载），用声明式签名替代手写提示词，GEPA 优化器可自动调优。Shopify 元数据抽取实现约 550× 成本降低
- **关键引用**："Express your tasks as structured signatures, not prompts. Give DSPy examples and a scoring function. It tunes your prompts automatically."
- **来源类型**：学术项目/工业级框架
- **可信度等级**：1

### [24] Wang et al. (AWS) — SAGE
- **摘要**：基于 GRPO 强化学习的技能库自进化框架，Sequential Rollout + Skill-integrated Reward 双组件。与提示基线相比，SGC 提升 3× 同时 token 使用减半
- **关键引用**："Our method achieves more than 3x SGC score while requiring less than half of generated tokens... Agents trained with SAGE demonstrate more than 2x success rates when utilizing learned skills."
- **来源类型**：学术论文
- **可信度等级**：1

### [40] Tessier (Redis Blog) — LFU vs. LRU
- **摘要**：Redis 官方对 LRU/LFU 淘汰策略的全面比较。LFU 使用概率对数计数器 + 衰减方案减少开销，混合方案可动态融合两者优势
- **关键引用**："LFU favors data with high access frequency, and LRU focuses on recency of access. Hybrid approaches can dynamically blend LFU and LRU characteristics."
- **来源类型**：官方技术博客
- **可信度等级**：1

### [42] Forte — Progressive Summarization
- **摘要**：渐进式摘要法的 7 大核心原则，强调机会性压缩（每次访问增量压缩一层而非批量处理），直觉优先于分析
- **关键引用**："We need to add value to our notes every time we touch them, allowing these touches to accumulate over time into a highly compressed artifact."
- **来源类型**：方法论框架
- **可信度等级**：2 [foundational]

### [44] Damiba (Qdrant) — Qdrant Skills for AI Agents
- **摘要**：Qdrant 的技能设计理念——按症状而非功能组织，命令式触发条件，诊断准确率从 65% 提升至 96%
- **关键引用**："Documentation answers 'how?' Skills answer 'when?' and 'why?'" / "With skills: 144/150 assertions passed (96%). Without skills: 97/150 (65%)."
- **来源类型**：公司技术博客
- **可信度等级**：2

### [48] AutoSkill — Experience-Driven Lifelong Learning
- **摘要**：完整的技能生命周期框架——从对话/交互事件中识别候选技能、总结为可复用条目、持续演进
- **关键引用**："AutoSkill supports a full skill lifecycle. It identifies candidate skills from dialogue and interaction events, summarizes them into reusable skill entries, and supports continual evolution."
- **来源类型**：学术论文
- **可信度等级**：1
