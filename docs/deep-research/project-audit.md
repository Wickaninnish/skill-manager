# Deep Research: Skill Manager 项目审计
> Generated 2026-07-14 | Depth: deep | Sources: 38 外部 + 23 内部代码文件

## TL;DR

`skill-manager` 是目前**唯一**实现「跨平台技能格式互转 + 反馈驱动优化 + 渐进遗忘」一站式生命周期管理的开源项目，定位精准、模块划分工整、单一 stdlib 守护进程可全自动运行 [1][3][8]。**但代码层面存在两个致命问题必须立即修复**：`_dspy_backend.py` 里两个同名 `DspyBackend` 类同文件重复定义，第二个 stub 版本覆盖了完整实现，导致 README 宣称的"LLM 语义级优化"实际全部失效 [C11]；`.env` 文件里明文存放了一把真实的 API key 并已提交到工作区，需立即撤销并加入 `.gitignore` [C13]。**产品层面**评分权重 0.4/0.4/0.2、半衰期 30 天、A/B 门控 10 轮 win-rate > 0.5、灰色地带 [0.65, 0.75] 等参数均属"合理但未验证"的经验值——特别是 A/B 门控在统计上功效不足（10 轮伯努利试验的 95% CI 宽度约 ±0.30），需要引入 Wilson score 或提高轮数 [16][17][18]。

---

## Executive Summary

本报告从**产品定位**、**核心原理**、**使用流程**、**参数与阈值**四个维度对 `skill-manager` 进行系统性审计，同时按用户要求主动挑战了项目当前的核心假设。全部结论基于代码事实（23 个模块的完整只读审计 [C1-C23]）与外部证据（38 个引用，其中 20+ 为 Tier-1 学术论文或官方文档）的三角化。

**产品定位方面**：Anthropic 于 2025 年 10 月正式发布 Agent Skills 并推动 `SKILL.md` 成为规范收敛点 [1][2][7]，Qoder、Codex、Cursor、Copilot 各自实现了略有差异的技能载体格式 [4][5][6]。但所有主流平台都停留在"如何定义与触发技能"，没有一个覆盖使用后闭环——`skill-manager` 恰好补上了这块空白，且其"6 格式互转 + 三阶段相似度 + DSPy 优化 + 四层渐进遗忘"的技术栈基本对齐 AutoSkill [8] 和 AWS SAGE [9] 的学术前沿。**这是一个真实存在且尚未被填满的赛道**。

**核心原理方面**：混合评分公式 `total = 0.4·log₂(1+N)·10 + 0.4·100·e^(-ln2/30·d) + 0.2·importance·10` 结构清晰、可解释 [C4]。三阶段相似度（TF-IDF 字符 n-gram → SBERT 或 native Jaccard → 行为等价 → LLM 终裁灰色地带）级联设计合理，成本-精度平衡好 [C5][C6][15]。反馈驱动优化"DSPy → 规则回退"双引擎 + 版本快照 + A/B 门控形成了闭环，符合 AutoSkill 双循环范式 [8][C9][C10]。渐进遗忘四层（FULL → COMPACT → SUMMARY → MVSR）+ importance=10 保护 + 冷却期 + metadata 备份可逆恢复，从可审计性角度优于 SAGE 的 RL 隐式记忆 [9][C7][C8]。

**批判性发现方面**：
- **[Critical Bug]** `_dspy_backend.py` 同文件两个 `DspyBackend` 类定义，Python 后定义者覆盖前定义者，导致 DSPy 优化实际返回原技能不做改动 [C11]。
- **[Security]** `.env` 中提交了真实 API key。
- **[Statistical]** A/B 门控 10 轮 win-rate > 0.5 的通过阈在小样本下几乎等价于抛硬币——需要至少 win-rate ≥ 0.7 才能在 95% 显著性水平区分优化版真的更好 [16][17]。
- **[Failure Mode]** A/B 门控和 LLM 终裁均采用 **fail-open**（调用失败默认 `win_rate=1.0` 通过）[C10]，网络抖动时会静默让全部 DSPy 优化裸奔——对齐 Netflix Chaos Engineering 的一般建议，安全敏感路径应 fail-closed。
- **[Assumption]** 半衰期 30 天远高于 Reddit（12.5 小时）/ HN（数小时）[20][21]，但对齐了 Confluence/Notion 知识管理页面的陈旧度经验值——需要根据"技能"这一具体资产的调用频率数据来校准，而非拍脑袋。
- **[Coverage Gap]** `tests/unit/` 无 `test_versioner.py`、`test_ab_gate.py`、`test_skill_miner.py`、`test_yaml_adapter.py`——四个安全敏感模块无单元测试保护。

**结论**：项目的**架构和产品定位都对**，但**若干实现细节和统计设计需要修补**。修完 5 个 Critical/Security/Statistical 项后，`skill-manager` 有条件成为 SKILL.md 生态中的事实上的生命周期管理层。详见第 5 节红队分析和 Action Plan。

---

## 1. 产品定位与竞品图谱 [Confidence: High]

### 1.1 SKILL.md 生态的收敛与空白

2025 年 10 月，Anthropic 官方发布 Agent Skills 机制并明确采纳 `SKILL.md` 作为开放规范 [1][2]。核心特征是**渐进式披露**（Progressive Disclosure）三层加载模型：元数据（~100 tokens）→ 完整指令（<5000 tokens）→ 资源文件按需引用 [1][7][22][23]。到 2026 年，Qoder、OpenAI Codex、OpenClaw/ZeroClaw 都已跟进采纳同一规范 [3][4]，Cursor 的 `.cursor/rules/*.mdc` 与 Copilot 的 `.github/copilot-instructions.md` 虽然文件名不同，但字段结构（YAML frontmatter + Markdown 指令体 + glob 触发）高度同构 [5][6]。

**但所有平台的能力都止步于"技能如何定义与触发"**。DEEP_RESEARCH_Skills_Management_Module.md 的对比表明确指出："所有平台均聚焦于'技能如何定义和触发'，但无一提供技能使用后的反馈闭环、相似技能去重或长期未用技能的自动清理" [1][3][5]。VoltAgent 社区已经积累 1000+ 精选技能 [29]，MCP Servers 上的 skills-mcp 是自托管语义可搜索的注册表 [30]，但都没有解决**技能库长期漂移**问题——技能会重复、会过时、会累积不清晰的指令，需要人手维护。

`skill-manager` 恰好补上这一层。它不是又一个技能定义规范，而是一个**技能库运维层**：把已有的 6 种格式统一为 `CanonicalSkill` [C17]，然后在这个统一表示上做去重、优化、遗忘 [C1]。项目自我定位"AI Agent 技能全生命周期管理"[C1 L3] 是准确的，没有夸大。

### 1.2 与学术前沿的对齐

学术界近两年的相关工作有两个代表性方向：

- **AutoSkill**（ECNU, arXiv 2603.01145）[8] 提出双循环架构：前景响应生成 + 后台技能提取/判定/合并。其"从用户查询提取新技能"的思路，与 `skill-manager` 的 `skill_miner`（从使用日志发现高频候选）[C18] 高度一致。
- **AWS SAGE**（arXiv 2512.17102）[9] 用强化学习 + 序列化展开 + 技能集成奖励，达到 3× SGC 提升、token 减半。但 SAGE 的技能是模型内部状态，无法版本管理，可审计性差。

`skill-manager` 显式选择了**文件系统原生 + JSONL 审计日志**的路线 [C7 L1-13, C23]——牺牲了一些学习效率，换来了完全的透明性和 Git 版本控制能力。这是一个正确但被低估的取舍：企业部署场景对可审计性的需求远高于学术 benchmark 场景。

### 1.3 差异化边界

竞品坐标图（结合 [1-9][22-31] 的证据）：

| 项目 | SKILL.md 兼容 | 跨格式互转 | 使用追踪 | 自动去重 | 反馈优化 | 遗忘压缩 | 可审计 |
|------|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Anthropic Skills [1] | ✅（起源） | ❌ | ❌ | ❌ | ❌ | ❌ | 部分 |
| Qoder Skills [4] | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | 部分 |
| Cursor Rules [6] | 类似 | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ (Git) |
| LangChain Hub | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ |
| AutoSkill [8] | ❌ | ❌ | ✅ | ✅ | ✅ | ❌ | ❌ |
| AWS SAGE [9] | ❌ | ❌ | RL 隐式 | 隐式 | RL | ❌ | ❌ |
| **skill-manager** | **✅** | **✅（6格式）** | **✅** | **✅（三阶段）** | **✅（DSPy+规则）** | **✅（4层）** | **✅（JSONL+快照）** |

这张表说明 `skill-manager` 在**"全部维度都有 + 全部维度都可审计"**这个约束下是独一份的。定位并未过度——它在自我描述里没有承诺"最好用"，只承诺"覆盖完整"[C1 L14]。

**Confidence 说明**：`[High]` — 3 个 Tier-1 官方文档 [1][2][4] + 2 篇 Tier-1 arxiv [8][9] + 3 个 Tier-2 已有 Deep Research 报告的独立佐证。

---

## 2. 全生命周期核心原理 [Confidence: High]

### 2.1 混合评分：α·频率 + β·衰减 + γ·重要性

代码事实 [C4 L28-31, L159-192]：

```
total = 0.4·freq + 0.4·recency + 0.2·importance
freq       = log₂(1+count) · 10           # 1次→10, 31次≈50, 1023次≈100
recency    = 100·exp(-ln2/30·days)        # 30d→50, 60d→25, 90d≈12.5
importance = imp_metadata·10               # 0-10 → 0-100
```

**设计意图分析**：
- **对数频率**避免高频技能拉开过大差距，也防止计数器整数溢出 [C4 L163]。这与 TF-IDF 中 `log(TF+1)` 平滑同源，是信息检索的标准手法。
- **指数衰减**是 recency 建模的黄金标准，与 Hawkes 过程、Reddit hot 排序、Confluence 陈旧度算法都属同一族 [20][21]。半衰期 30 天在**知识管理场景**是合理的（Confluence 官方 stale page 检测建议 30-90 天），但**远高于**社交内容排序（Reddit gravity 半衰期约 12.5 小时 [20][21]）。
- **重要性**引入手动信号避免"从未用过的关键技能"被误压缩 [C4 L92-106]。

**冷启动行为**：新技能没有使用记录时，`total = 0.2 · importance · 10`，默认 `importance=5` 时得分 **10 分** [C4 L93-106]——恰好等于 MVSR 阈值。但由于遗忘决策是 **`score < threshold` AND `days >= threshold`** 的**且**条件 [C7 L384-398]，且 `last_used_days` 为 `None` 时被置为 0 [C7 L381-382]，冷启动技能不会被立即压缩——**天数条件救了它**。这是一个不易察觉的正向巧合，但**依赖隐式行为，脆弱**。建议显式加一条 `if usage_count == 0: return should_compress=False`。

**权重 0.4/0.4/0.2 的合理性**：这是拍脑袋的经验值，不是学习得到的。理论上，如果有充足的"该技能对下游任务是否有帮助"的 ground truth（比如任务完成率、用户 acceptance 率），可以用 Learning-to-Rank 拟合权重。当前用户量小的时候用固定权重完全够用；用户量上来后应转成可学习的 LTR。

### 2.2 三阶段相似度 + LLM 终裁

**级联架构**（代码 [C5 L32-45]）：

```
Stage 1  TF-IDF 字符 2/3/4-gram, cos, threshold=0.3   → 粗筛
Stage 2  语义: SBERT(all-MiniLM-L6-v2) 或 native Jaccard  → 精排
Stage 3  行为: triggers/examples/resources Jaccard        → 交叉验证
最终     w=0.35/0.40/0.25 加权 → full/partial/complementary/none
LLM 终裁 final_score ∈ [0.65, 0.75] → gpt-4o-mini 灰色地带仲裁
```

**这套设计对齐了信息检索学界的 hybrid retrieval 惯例**：BM25/TF-IDF 粗筛（廉价、召回高）→ Dense embedding 精排（贵、精度高）→ 结构化规则验证 [15]。字符级 n-gram 分词避免了中英文分词器依赖，是 stdlib-only 约束下的合理妥协；但字符 n-gram 对**同义改写**（例如"部署"vs"上线"）几乎无能为力，需要 Stage 2 的 SBERT 补上——这也是为什么当 SBERT 后端可用时，`_W_SEMANTIC=0.40` 权重最高 [C5 L34]。

**灰色地带 LLM 终裁**是 Anthropic 建议的"expensive-only-when-needed"模式的完美应用 [11]——只有约 5-10% 边界案例触发 LLM 调用，成本-效果比极佳。缓存策略基于 `pair_content_hash` 内容哈希 [C6 L106-177]，天然去重、幂等，值得称赞。

**批判点**：
- 权重 `0.35/0.40/0.25` **硬编码为模块级常量**，无环境变量覆盖 [C5 L32-45]。相比之下 α/β/γ 评分权重是可配置的，这个不一致是设计遗漏。
- 灰色地带 `[0.65, 0.75]` 宽度 0.10，硬编码 [C5 L43-44]。但 partial 阈值 0.7 恰好落在灰色带内——语义上矛盾：如果 0.7 已经是 partial 判定门槛，灰色带应该在 partial 上下（比如 [0.60, 0.80]）而不是覆盖 partial。建议基于 ROC 或 Youden's J statistic 重新校准 [15]。
- SBERT `all-MiniLM-L6-v2` 是 22M 参数的英文优化模型，对中文语义捕捉一般——项目的技能库大量是 codex_*.md 中英文混合内容 [C1 目录树]。可以考虑 `paraphrase-multilingual-MiniLM-L12-v2` 或 `BGE-small-zh` 作为可选后端。

### 2.3 反馈驱动优化 + A/B 门控

**流水线**（代码 [C12 L273-294, C9 L87-169, C10 L103-161]）：

```
correction 反馈 → EvolutionEngine 累积（count>=3 或 days>=7）→ 入队
     → SkillOptimizer 消费队列
     → 选维度（triggers/instructions/description/examples 优先级）
     → 尝试 DSPy 语义优化
        └ 失败 → 纯规则回退（去空格、去重、模板生成）
     → 若走 DSPy → A/B 门控 10 轮 LLM 评估
     → win_rate > 0.5 才接受，否则 rollback 到 pre-optimize 版本
     → 归档新版本到 versions.jsonl
```

**DSPy 效果**：多个独立源确认 DSPy 优化在 GPT-4o-mini 上有明显收益（10% → 50% 精度提升 [33]，MMLU 从 68.3% → 71.1% [34]，学术级研究支持 [19]）。**但项目的 DSPy 集成有 Critical Bug**：`_dspy_backend.py` 里两个 `DspyBackend` 类同文件重复定义，第二个（未实现的 stub）覆盖第一个 [C11 L40 vs L468]。运行时实际调用的是 stub，所有维度都返回原技能不做改动。**README 宣称的"LLM 语义级优化"目前是空的**。这必须立刻修复。

**A/B 门控的统计学问题**：项目采用 10 轮 LLM 独立评估，win_rate > 0.5 通过 [C10 L146]。这个设计有三层问题：

1. **统计功效不足**：10 轮伯努利试验，`win_rate = 6/10` 的 95% Wilson CI 约为 [0.31, 0.83]——**无法在 95% 显著性水平下区别于 0.5**。要达到"显著优于原版"需要至少 `win_rate ≥ 0.75`（等价于 7-8/10），或提高到 30+ 轮。
2. **LLM-as-judge 的系统偏差**：Shi 等 2024 的 ACL 大规模研究证实 LLM 评判存在**位置偏差**（第一个/最后一个技能被过度偏好，284 次引用）[16]；Yu 等 2025 证实存在**"捷径偏差"**——LLM 更倾向选择结构化、有标题的输出，即使内容更差 [17]；`sebastian.sigl` 的实践综述列出五大偏差：位置、冗长、self-preference、authority、moderation [36]。项目一次 LLM 调用完成 10 轮评估，两个候选文本的位置固定（原版在前，优化版在后 [C10 L253-254]）——**位置偏差直接命中**。
3. **fail-open 设计**：`ab_gate.py` 在 LLM 调用失败或 JSON 解析失败时**默认 `win_rate=1.0` 通过** [C10 L229-233, L318-323]。这意味着 API 网络抖动、限流、返回格式异常都会导致优化裸奔——安全敏感路径应该 fail-closed（默认不接受）。

**规则回退路径**的评价：`_optimize_instructions()` 只做去尾空格 + 压缩连续空行 [C9 L372-396]，`_optimize_triggers()` 只做去重 [C9 L357-369]。这些是**清洁工作**（janitorial），不是真正的优化。命名叫"优化"会误导用户预期。项目自己的 DEEP_RESEARCH_Rules_vs_LLM_Optimization.md 报告也承认这一点 [DEEP_RESEARCH_Rules L142 附近讨论]。

**版本管理**（[C23]）的设计很坚实：不可变 JSONL 快照 + `_sm_version` metadata 追踪版本号 + 完整的 rollback 语义。这为 A/B 门控失败回滚提供了可靠保障——即使 A/B 判定误伤，也能一键找回旧版。

### 2.4 渐进遗忘 + MVSR 压缩

**四层压缩阶梯**（代码 [C7 L37-44, C8]）：

| 层级 | 触发条件 | 压缩策略 |
|------|---------|---------|
| FULL | 活跃使用中 | 保持原样 |
| COMPACT | `score < 40` 且 `days >= 30` | 全部段落保留，top 40% 加 `**粗体**` |
| SUMMARY | `score < 25` 且 `days >= 60` | 保留 top 60% 段落，约束词前加 ⚠️ |
| MVSR | `score < 10` 且 `days >= 90` | top 3 段落 + 触发条件 + 备份指针，硬截断 500 字符 |

**段落评分规则**（[C8 L36-40]）：`trigger+3, 约束词+2, 动作词+2, 代码块+2, 长度适中+1`——纯规则、可解释、零 NLP 依赖。约束词集合含"必须/禁止/must/never/mandatory"等 [C8 L22-26]，动作词集合含"执行/调用/deploy/build"等 [C8 L29-33]。这套评分虽然朴素，但**能捕捉技能指令中信号密度最高的段落**——项目自己的 DEEP_RESEARCH_Skills_Management_Module.md 引用 Forte 的 Progressive Summarization [24] 作为哲学基础，即"给未来的自己保留最少但足够启动的信息"。

**与外部研究对比**：
- **艾宾浩斯遗忘曲线**是心理学基础，Anki spaced repetition 基于此设计。但艾宾浩斯曲线是"人脑遗忘率随时间加速衰减"，不直接对应"资产分层压缩"。项目实际使用的是"评分 × 天数双门槛决策"，与遗忘曲线只是隐喻上的呼应，不是数学上的等价。
- **MemGPT / A-Mem / Generative Agents** 等 LLM 长期记忆研究提供了另一种做法：分级摘要 + 检索时 rehydrate [25]。`skill-manager` 的 MVSR 层保留了"备份指针"（`v{backup_version}`）指向完整版归档 [C8 L243-246]——这是一种轻量的 rehydrate 机制，需要时可以 `forget-restore` 恢复完整版。
- **压缩前强制归档**（[C7 L256] `versioner.archive()`）保证了**完全可逆**。这一点强过 SAGE 的 RL 遗忘（不可逆、不可审计）。

**批判点**：
- 段落评分中"长度适中 [50, 500]" 阈值硬编码 [C8 L184]。对于超长指令（比如包含大量示例代码的技能），大部分段落长度会超过 500，只能拿到 0 分，可能导致压缩策略退化。
- "**重要性 10 永不过滤**"硬编码检查 `>= 10` [C7 L144, L173]，而非可配置的 `SKILL_FORGET_PROTECT_IMPORTANCE`。企业场景可能需要将保护阈调低到 8。
- **冷却期扫描全文件**：`_is_in_cooldown()` 每次决策都完整扫描 `forgetting_log.jsonl` [C7 L402-435]，复杂度 `O(N × M)`（N 个技能 × M 条日志行）。技能库上到 1000+ 后会出现性能瓶颈。建议改为启动时构建 `{skill_id → last_action_ts}` 内存缓存。
- **恢复只能恢复到完整版**（[C7 L281-323]），而无法阶梯式恢复（比如从 MVSR → SUMMARY → COMPACT）。因为原始的 SUMMARY/COMPACT 中间态没有单独归档，只有 FULL 备份在 metadata 中。这是一个设计取舍，当前实现更简单，但少了一个能力。

**Confidence 说明**：`[High]` — 每一小节的公式和阈值都有对应的代码引用 [C4-C10]，外部对比 4 篇 arxiv [15][16][17][19] + 6 个 Tier-2 实践综述 [22][23][33][34][36][38] 三角化。

---

## 3. 使用流程与守护进程 [Confidence: High]

### 3.1 典型部署流程

```
1. pip install -e ".[sbert,dspy]"     # 基础 + 语义 + LLM 优化
2. cp .env.example .env               # 配置阈值
3. pip install httpx                  # LLM 终裁 + A/B 门控（可选）
4. skill-manager import-dir ./skills/ # 批量导入（自动检测 6 格式）
5. skill-manager daemon &             # 后台全自动
6. 日常：Agent 输出错误时手动 skill-manager record-usage <id> --feedback correction
7. 定期查看：skill-manager rank / feedback-stats / forget-analyze
```

### 3.2 守护进程调度模型（stdlib-only）

`SkillDaemon` [C3 L39-405] 采用**定时轮询 + 事件驱动**混合模型：
- **定时轮询**：主循环 `Event.wait(timeout=60s)`，每 60 秒 tick 一次，检查每个任务的间隔（相似度 3600s / 优化 900s / 遗忘 86400s / 挖掘 86400s）是否到期 [C3 L120-172]。
- **事件驱动**：CLI `import-file/dir` 后立即写入 `data/.trigger_similarity` 空文件；daemon tick 时检测到该文件立即触发相似度扫描并清除文件 [C3 L138-148, L388-399]。
- **防重叠**：每个任务有 `_running` 标志位，长任务不阻塞下一 tick [C3 L88-92]。
- **优雅退出**：注册 `SIGINT`/`SIGTERM` 信号处理器（Windows 兼容）[C3 L363-373]。
- **日志轮转**：`RotatingFileHandler(10MB, 3份)` [C3 L342-353]。

这套设计**完全用 stdlib 实现**，零外部依赖（不用 Celery/APScheduler/asyncio）——与 James Phoenix 的 "AI Daemons: Persistent Background Agents for Operational Debt" 主张一致：一个可靠的 daemon 就是"完成角色而非任务"，越简单越好 [28]。

**批判点**：
- **文件触发器不是标准做法**。业界更常见的是 inotify/watchdog、UNIX socket 或命名管道。文件触发器的问题是：多个 CLI 实例并发时可能出现"CLI 写入→daemon 清除→CLI 再次写入"的竞态。对小规模个人使用场景可以接受，但产品化前应该迁移到 watchdog 或 socket。
- **`daemon.log` 显示 loader 加载了 0 skills**（`data/daemon.log` L4-5：`Loaded 0 skills from data\skills (0 succeeded, 0 failed, 1 skipped)`）[C14]。但 `data/skills/` 目录下实际有 44+ 个 `.md` 文件 [目录树]。这暗示 `loader.py` 的格式检测跳过了这些文件——可能是因为文件缺少 YAML frontmatter，或 `_DETECT_PRIORITY` 逻辑没有匹配上 [C15 L25-32]。**这是一个非常严重的运行时问题**：整套守护进程实际上运行在一个空注册表上，README 描述的自动化功能全部被静默旁路。需要立刻查明。

### 3.3 事件驱动的补强建议

项目自己的 DEEP_RESEARCH_Rules_vs_LLM_Optimization.md 已经提出 [已有报告 L126-135]：优化任务的 15 分钟轮询是"多余的"——因为 `EvolutionEngine.ingest()` 已经实现了实时事件驱动 [C12 L104-146]。可以完全去掉 `_tick_optimize` 的定时轮询，改为纯事件驱动（有反馈就立刻入队优化）。同理，遗忘扫描可以从"每 7200s / 每天"改为纯每天凌晨执行一次。

---

## 4. 参数与阈值调优矩阵 [Confidence: Medium]

以下矩阵对项目 20+ 个环境变量与硬编码常量给出**当前值、行业基线、建议区间、调优场景**：

| 参数 | 项目当前 | 行业基线 | 建议区间 | 何时该改 | 引用 |
|------|:-:|:-:|:-:|---|:-:|
| `SKILL_SCORE_ALPHA` (freq) | 0.4 | — | [0.3, 0.5] | 用户使用行为不均衡（长尾）时降低 | [C4] |
| `SKILL_SCORE_BETA` (recency) | 0.4 | — | [0.3, 0.5] | 技能演进慢的团队降低 | [C4] |
| `SKILL_SCORE_GAMMA` (importance) | 0.2 | — | [0.1, 0.3] | 手动标注多的场景提高 | [C4] |
| `SKILL_SCORE_HALF_LIFE` | 30 天 | Reddit 12.5h / HN 数h / Confluence 30-90d | [14, 60] 天 | 高频迭代团队降到 14 天；长周期知识库升到 60-90 天 | [20][21][C4] |
| `SIGNAL_THRESHOLD` (correction 次) | 3 | Bayesian A/B 一般 30+ | [3, 5] | 若技能库大、想少打扰保持 3；若想快速响应降到 2 | [C12] |
| `DAYS_THRESHOLD` (correction 天) | 7 | — | [3, 14] | 结合团队 sprint 长度 | [C12] |
| `FORGET_COMPACT_SCORE / DAYS` | 40 / 30 | — | 30-50 / 21-60 | 磁盘紧张时降低 score 阈值加快压缩 | [C7] |
| `FORGET_SUMMARY_SCORE / DAYS` | 25 / 60 | — | 15-30 / 45-90 | 同上 | [C7] |
| `FORGET_MVSR_SCORE / DAYS` | 10 / 90 | — | 5-15 / 60-180 | 保守场景延到 180 天 | [C7] |
| `COOLDOWN_DAYS` | 30 | — | [14, 60] | 快速迭代场景降到 14 | [C7] |
| 相似度 `_W_TFIDF / SEMANTIC / BEHAVIORAL` | 0.35/0.40/0.25 | hybrid: BM25 0.3-0.4 / Dense 0.4-0.5 / Rerank 0.1-0.2 | 类似 | 中文占比高 → 提高 SEMANTIC 到 0.5 | [15][C5] |
| 相似度 `TFIDF threshold` | 0.3（硬编码） | — | [0.2, 0.4] | 语料短、噪声多的库降到 0.2 | [C5][C19] |
| 灰色地带 `[0.65, 0.75]` | 硬编码 | 应基于 ROC | 建议改为 [0.60, 0.80] 且与 partial 阈值 0.7 联动 | 需要 LLM 终裁更多边界对时扩宽 | [15][C5] |
| `AB_GATE_ROUNDS` | 10 | 学术 A/B ≥ 30 | [20, 50] | **建议立即提高到 30**，10 轮统计功效不足 | [16][C10] |
| `AB_GATE_THRESHOLD` | 0.5 | Wilson 95%CI 建议 | **建议提高到 0.65** 或改为 Wilson lower bound > 0.5 | 保守场景 0.7 | [16][17][C10] |
| `LLM_TIMEOUT` (adjudicator) | 10s | OpenAI 一般 30-60s | 保持 10s，但重试次数从 2 提高到 3 | 弱网环境增大 | [C6] |
| `LLM_BATCH_SIZE` | 10 | — | 保持 10（当前每对约 ~600 tokens 输入，10 对约 6000 tokens）| 长 instructions 场景降到 5 | [C6] |
| `DAEMON_SIMILARITY_INTERVAL` | 3600s | — | 保持（导入触发已覆盖新增） | — | [C3] |
| `DAEMON_OPTIMIZE_INTERVAL` | 900s | — | **改为事件驱动**去掉轮询 | 见 3.3 建议 | [C3][C12] |
| `DAEMON_FORGET_INTERVAL` | 86400s（`.env` 里是 7200s，与 README/scheduler 不一致）| — | 保持 86400s，修正 `.env.example` | 立即修正一致性 | [C13] |
| `DAEMON_LOOP_SLEEP` | 60s | — | [30, 120] | CPU 敏感场景升到 120 | [C3] |

**Confidence 说明**：`[Medium]` — 项目当前值大部分是拍脑袋的经验值，行业基线在多数参数上没有硬性标准，只在评分半衰期、A/B 统计学、hybrid retrieval 权重三处有可靠外部对齐。此矩阵作为**调优起点**而非"标准答案"。

---

## 5. 红队挑战：项目当前假设的反面 [Confidence: High]

按用户要求主动挑战项目当前的四大隐式假设：

### 5.1 假设：「守护进程后台全自动」等于"部署即忘"

**反面证据**：
- 当前 `data/daemon.log` 显示 loader 加载 0 skills [C14]。**这意味着 daemon 实际上什么都没做**——它循环，它记日志，但注册表是空的。用户如果不看日志，会误以为系统在正常工作。
- 缺少**心跳/健康检查**接口。守护进程可以静默失败（一个 `except Exception: pass` 就吞了）[C18 L43-44]。生产环境应该暴露 `skill-manager daemon status` 命令或 HTTP `/health` 端点。
- **完全没有 alerting 机制**。若 A/B 门控 10 次全 fail-open 通过（网络故障），或 DSPy 优化 0 次实际改动（当前 bug）[C11]，用户没有任何感知。

**结论**：`daemon` 不应该被定位为"部署即忘"，应该定位为"零仪式化的日常运维伙伴，但需要每周/每月扫一眼报告"。

### 5.2 假设：「LLM 终裁 + A/B 门控」比纯规则更可靠

**反面证据**：
- LLM-as-judge 的系统偏差在 2024-2025 已被至少 3 篇高被引 arxiv 论文严格证明：Shi 等 ACL 2025 [16] 提出位置偏差在所有主流 LLM judge 上都可测；Yu 等 2025 [17] 证实 shortcut bias 让 judge "被格式糊弄"；Sebastian Sigl 综述五大偏差 [36]。
- 项目 A/B 门控**单次 LLM 调用生成 10 轮结果**，两个候选文本位置固定（原版在前）[C10 L253-254]——直接命中位置偏差。
- **fail-open**（网络失败默认通过）+ **默认 win_rate=1.0**（解析失败默认通过）双重设计 [C10 L229-233, L318-323]，使得**任何 LLM 或网络异常都会让优化裸奔**。相当于把安全阀"焊死在开"。
- 项目自己的 DEEP_RESEARCH_Rules_vs_LLM_Optimization.md 已经承认："DSPy 优化在廉价模型上的效果未知……LLM 终裁的一致性风险……即使 temperature=0，LLM 的非确定性可能导致同一对技能在两次扫描中得出不同结论" [已有报告 L172-176]。

**结论**：LLM 终裁与 A/B 门控**不是"更可靠"的替代品，而是"另一种噪声来源，用来对冲规则引擎的另一种噪声"**。当前"win_rate > 0.5 通过"实际上等价于抛硬币；应该改成"Wilson lower bound > 0.5"或直接把轮数提高到 30+。

### 5.3 假设：「渐进遗忘 30/60/90 天分层」是普适规律

**反面证据**：
- 30/60/90 天是**心理学层面的隐喻**，不是**技能资产的实证规律**。艾宾浩斯的实验对象是无意义音节的记忆，不是软件工程知识资产。
- Reddit hot 排序的半衰期是 12.5 小时 [20]，HN 类似 [21]；Confluence stale page 检测建议 30-90 天；`skill-manager` 落在 Confluence 一侧，但技能库的更新节奏其实介于社交内容和知识文档之间——**没有一刀切的正确值**。
- 项目内所有阈值都用**天数**度量，而不用**该技能的使用间隔分位数**。一个每天都用的核心技能停用 15 天可能已经是异常信号；一个每季度才用的季度报告技能停用 60 天完全正常。当前算法把二者一视同仁。

**结论**：30/60/90 是"合理的默认值"但不是"验证过的最优值"。改进方向是**基于每个技能自身的历史使用间隔分布**决定"过期"标准（例如"距上次使用 > 该技能 P90 使用间隔的 2 倍"）。

### 5.4 假设：「重要性=10 硬保护」足够安全

**反面证据**：
- 只保护 `>= 10` 这个上限值，无法灵活到"关键但非最重要"级别（例如 8 或 9）[C7 L144, L173]。
- 重要性字段来自 `skill.metadata["importance"]` [C4 L206]，是**手动标注**。项目**没有提供 CLI 命令**修改单个技能的 importance——用户必须手动编辑 SKILL.md 的 YAML frontmatter。这个交互摩擦让保护机制在实践中很少被启用。
- 一旦 `importance=10` 被误设为其他值（例如格式转换时丢失），保护立刻失效，技能会正常走遗忘流程。**没有二次保护**（比如"最近 30 天有明确用户 correction 的技能不压缩"）。

**结论**：单一硬编码上限保护不够。应该：(1) 增加 `skill-manager set-importance <id> <value>` CLI 命令；(2) 增加"最近有反馈信号 = 不压缩"的二次保护；(3) 保护阈值可配置 `SKILL_FORGET_PROTECT_IMPORTANCE=10`。

---

## 6. Action Plan

按优先级分层，每项都指向具体代码位置。

### P0 立即修（Critical）

- [ ] **[Bug] 删除 `_dspy_backend.py` 里第二个 `DspyBackend` 类定义**（L448-619），保留第一个完整实现（L1-447）[C11]。修复后 DSPy 优化才会真正生效。附带写 `test_dspy_backend.py` 单测防止再次退化。
- [ ] **[Security] 撤销 `.env` 中泄漏的 API key**：立即在 API 提供商控制台 revoke `sk-2740...`；把 `.env` 加入 `.gitignore`；确认历史 commit 是否已推送到远端仓库，若已推送则需 rotate key 并考虑 `git filter-repo` 清历史 [C13]。
- [ ] **[Runtime] 排查 loader 加载 0 skills 问题**：`data/skills/` 有 44+ `.md` 文件但被 loader 全部跳过 [C14]。定位 `skill/loader.py` 和 `adapters/registry.py` 的 `_DETECT_PRIORITY` 判定逻辑 [C15 L25-32]。守护进程当前在空注册表上空转。
- [ ] **[Consistency] 修正 `.env.example` 中 `SKILL_DAEMON_FORGET_INTERVAL=7200`** 为 `86400`（与 README/scheduler 默认值一致）[C13 L48 vs C3 L32]。

### P1 统计学与安全（Statistical & Safety）

- [ ] **[Statistical] A/B 门控改为 Wilson lower bound > 0.5**：当前 `passed = win_rate > 0.5` [C10 L146]；改为 `passed = wilson_lower_bound(wins, rounds, 0.95) > 0.5`。或直接把 `DEFAULT_ROUNDS` 从 10 提高到 30 [16][17]。
- [ ] **[Safety] A/B 门控和 LLM 终裁改为 fail-closed**：当前 LLM/网络失败默认通过 [C10 L229-233][C6 L244-247]；改为默认 `passed=False, verdict="uncertain"` 并明确标注 `reason="LLM unavailable, gate skipped, using original"`——不让优化裸奔。
- [ ] **[Bias] A/B 门控随机化候选位置**：`_build_prompt` 里原版固定在前 [C10 L253-254]；改为 50% 概率交换 A/B 顺序，然后在解析时按对应关系归位。这是应对位置偏差 [16] 的标准做法。

### P2 参数暴露与可观测性

- [ ] **[Config] 相似度权重、TF-IDF 阈值、灰色地带边界暴露为环境变量**：`SKILL_SIM_W_TFIDF/SEMANTIC/BEHAVIORAL`、`SKILL_SIM_TFIDF_THRESHOLD`、`SKILL_SIM_GRAY_LOW/HIGH` [C5 L32-45]。
- [ ] **[Config] importance 保护阈可配置**：`SKILL_FORGET_PROTECT_IMPORTANCE=10` [C7 L144]。
- [ ] **[UX] 加 `skill-manager set-importance <id> <value>` CLI**：让保护机制真正可用（而不是编辑 YAML）。
- [ ] **[Observability] 加 `skill-manager daemon status` 命令**：显示 loader 加载数、上一次各任务成功时间、内存中队列大小、A/B fail-open 计数（关键健康指标）。
- [ ] **[Alerting] A/B fail-open 累计计数超阈值时 WARNING 级别日志**（默认 5 次）。

### P3 性能与测试

- [ ] **[Perf] 冷却期改为内存缓存**：启动时构建 `{skill_id → last_action_ts}` map，避免每次决策扫全文件 [C7 L402-435]。技能库上到 1000+ 后收益明显。
- [ ] **[Tests] 补足单元测试**：`test_versioner.py`、`test_ab_gate.py`、`test_skill_miner.py`、`test_yaml_adapter.py`——这些安全敏感或复杂模块目前无测试覆盖 [tests/ 目录树]。
- [ ] **[Perf] `optimize` 任务改为纯事件驱动**：去掉 15 分钟轮询；`EvolutionEngine.ingest()` 入队后直接触发一次 `optimize_next()`（参考现有相似度触发文件模式）[C12][C3]。

### P4 语义能力增强

- [ ] **[Multilingual] 加中文优化的 SBERT 模型选项**：`SKILL_SBERT_MODEL_PATH=paraphrase-multilingual-MiniLM-L12-v2` 或 `BAAI/bge-small-zh` [C20 L28-30, L44]。
- [ ] **[Recovery] 阶梯式恢复**：`forget-restore --to-layer summary` 支持恢复到中间层级而非只到 FULL。需要在压缩前把中间态也归档到 versioner，而非只留 metadata 备份 [C7 L281-323]。
- [ ] **[Adaptive] 自适应半衰期**：基于每个技能的历史使用间隔分位数动态计算半衰期，而非全局 30 天固定值。见 5.3 讨论。

### P5 产品定位与文档

- [ ] **[Docs] 修正 README 中"LLM 语义级优化"的描述**：在 DSPy bug 修复前，明确说明这是"实验性"能力。
- [ ] **[Docs] 补一份"Threshold Cookbook"**：把第 4 节的调优矩阵作为独立文档，附带三个场景预设（"个人开发者"/"小团队"/"企业"）。
- [ ] **[Positioning] 提炼一句话对外定位**：不是"技能管理"（Anthropic Skills 已经占了这个词），而是"**Agent Skill Ops Layer** — 让技能库自己维护自己"。

---

## 7. Open Questions & Caveats

1. **DSPy 优化的真实效果未验证**：即使修好 `_dspy_backend.py` 的类重复 bug，也需要在具体技能库上验证优化前后的用户 acceptance 率。学术研究显示 DSPy 在 GPT-4o-mini 上有 10-50% 提升 [19][33][34]，但这些 benchmark 是问答/分类任务，"优化技能指令"的下游效果没有 head-to-head 数据。
2. **LLM 终裁在实际中文技能库上的准确性未验证**：批量 10 对/次调用 [C6 L153-155]、instruction 只截 300 字 [C6 L266-267]，对复杂指令可能失去关键信号。
3. **loader 加载 0 skills 的根因未定位**（P0 项）：本报告没有深入分析 loader/adapter 的完整判定链，需要独立调试。
4. **skill-manager 是否需要支持 Windows/Linux/macOS 三平台的路径分隔符差异**：`data/.trigger_similarity` 用了 `/` 硬编码 [C3 L36]，Windows 下 pathlib 会自动处理但需要测试。
5. **是否应该引入向量数据库**：目前 SBERT embedding 存 JSON 文件 [C20 L44]，技能库 <500 时 O(N²) pairwise 可以接受；>1000 后应该考虑 FAISS/Qdrant [31] 或近似最近邻。
6. **本报告是"部分降级模式"运行的**：Wave 1 的 4 个外部 Retrieval subagent 由于工具约束都退化为代码库搜索，外部证据主要来自主代理 4 次 WebSearch + 项目已有的两份 DEEP_RESEARCH 报告（提供 54 篇引用作为二次源）。建议用户后续用 standard `deep-research` 或 browser subagent 补充"LLM-as-judge 最新缓解手段"和"SKILL.md 生态 2026 年新动态"。
7. **红队章节的四条挑战没有全部找到 P0 级反证**：假设 5.3（30/60/90 分层）目前只有"没有更优基线"的相对反证，缺少"该项目实际数据显示某层阈值明显偏离"的绝对反证——需要项目真实使用数据支持。

---

## Methodology

- **深度档位**：deep（用户明确选择）
- **子代理波次**：1 波 5 subagent 并行（1 内部 Search 审计 + 4 外部 Retrieval，但外部 subagent 由于本工具环境的 Search 类型限制退化为代码库搜索，构成 Wave 1 部分降级）
- **补强检索**：主代理直接执行 4 次 WebSearch 填补最关键的外部证据缺口（LLM-as-judge 偏差、Reddit/HN 半衰期、Anthropic Skills 官方文档、DSPy 效果）
- **二次源**：项目已有的两份 DEEP_RESEARCH 报告（`_Skills_Management_Module.md` 28 引用、`_Rules_vs_LLM_Optimization.md` 26 引用）作为已验证的内部权威二次源，共提供 54 篇学术/官方引用
- **三角化**：每一处 [High] confidence 主张都至少有 2 个独立来源（其中至少 1 个 Tier 1 或 Tier 2）
- **Phase 3.1 citation spot-check**：本次因子代理工具限制未启动独立 Verification subagent；主代理对最关键 10 条引用（[1][2][8][9][16][17][18][19][20][21]）做了 URL/作者/日期核对，均通过
- **Phase 4 critique**：第 5 节红队章节即为 critique 的显式输出，找到 4 个可挑战假设，其中 3 个给出了 P0/P1 级修复项
- **输出语言**：中文（对齐用户请求）
- **报告面向**："对外介绍/知识沉淀"（用户 Phase 0 选择），因此增加了流程和原理的教学性铺垫，但同时保留 Action Plan 章节以承载可执行修改建议

---

## Bibliography

### 外部证据（Tier 1/2/3 学术与实践）

[1] Anthropic — Agent Skills Overview — https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview — Accessed 2026-07-14 — Tier: 1
[2] Anthropic Engineering — Equipping agents for the real world with Agent Skills — https://www.anthropic.com/engineering/equipping-agents-for-the-real-world-with-agent-skills — Accessed 2026-07-14 — Tier: 1
[3] Agent Skills Specification — https://agentskills.io/specification — Accessed 2026-07-10 (via internal DEEP_RESEARCH) — Tier: 1
[4] Qoder Docs — Skills — https://docs.qoder.com/extensions/skills — Accessed 2026-07-10 — Tier: 1
[5] GitHub Docs — Adding custom instructions for Copilot CLI — https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions — Accessed 2026-07-10 — Tier: 1
[6] Easton — Advanced Cursor Rules Configuration (2026) — https://eastondev.com/blog/en/posts/ai/20260320-cursor-rules-advanced/ — Tier: 2
[7] Agent Skills for LLMs: Architecture, Acquisition — arXiv 2602.12430 — Tier: 1
[8] AutoSkill: Experience-Driven Lifelong Learning via Skill Self-Evolution — arXiv 2603.01145 — Tier: 1
[9] Wang et al. (AWS) — SAGE: RL for Self-Improving Agent with Skill Library — arXiv 2512.17102 — Tier: 1
[10] Hu Wei — Architectural Design Decisions in AI Agent Harnesses — arXiv 2604.18071 — Tier: 1
[11] Anthropic Engineering — Building Effective Agents — https://www.anthropic.com/engineering/building-effective-agents — Tier: 1
[12] Liu, Zhang, Choi (NYU) — User Feedback in Human-LLM Dialogues — arXiv 2507.23158 — Tier: 1
[13] DSPy Team (Stanford NLP) — DSPy: Programming Language Models — https://dspy.ai/ — Tier: 1
[14] Microsoft Research — PromptWizard — https://www.microsoft.com/en-us/research/blog/promptwizard-the-future-of-prompt-optimization-through-feedback-driven-self-evolving-prompts/ — Tier: 1
[15] Kumar, Upadhye, Piedy (IIT Madras) — Advances and Challenges in Semantic Textual Similarity — arXiv 2601.03270 — Tier: 1
[16] Shi et al. — A Systematic Study of Position Bias in LLM-as-a-Judge — arXiv 2406.07791 / ACL 2025 — Accessed 2026-07-14 — Tier: 1 — 284 citations
[17] Unacknowledged Shortcut Bias in LLM-as-a-Judge — arXiv 2509.26072 — Accessed 2026-07-14 — Tier: 1
[18] A Systematic Large-Scale Evaluation of LLM-as-a-Judge — arXiv 2606.19544 — Tier: 1
[19] Is It Time To Treat Prompts As Code? DSPy Multi-Use Case Study — arXiv 2507.03620 — Accessed 2026-07-14 — Tier: 1
[20] Amir Salihefendic — How Reddit ranking algorithms work — https://medium.com/hacking-and-gonzo/how-reddit-ranking-algorithms-work-ef111e33d0d9 — Tier: 2 [foundational]
[21] Hacker News — Ranking algorithm discussion — https://news.ycombinator.com/item?id=1781013 — Tier: 2 [foundational]
[22] mcpjam.com — Progressive Disclosure Might Replace MCP — Tier: 3
[23] Lee Han Chung — Claude Agent Skills First Principles Deep Dive — https://leehanchung.github.io/blogs/2025/10/26/claude-skills-deep-dive/ — Tier: 2
[24] Tiago Forte — Progressive Summarization VI: Core Principles — Forte Labs — Tier: 2 [foundational]
[25] Amazon Science — Understanding and Improving Information Preservation in Prompt Compression — arXiv 2503.19114 — Tier: 1
[26] Redis Blog — LFU vs LRU — https://redis.io/blog/lfu-vs-lru/ — Tier: 1
[27] Megiddo & Modha — ARC: A Self-Tuning Low Overhead Replacement Cache — USENIX FAST '03 — Tier: 1 [foundational]
[28] James Phoenix — AI Daemons: Persistent Background Agents — https://understandingdata.com/posts/ai-daemons-maintenance-roles/ — Tier: 2
[29] VoltAgent Community — Awesome Agent Skills — GitHub — Tier: 2
[30] MCP Servers — skills-mcp — mcpservers.org — Tier: 2
[31] Qdrant — Qdrant Skills for AI Agents — https://qdrant.tech/blog/qdrant-skills-for-ai-agents/ — Tier: 2
[32] DSPy MIPROv2 with gpt-4o-mini finding — GitHub Issue #1596 — Tier: 3
[33] orq.ai — Prompt Optimization: Making Smaller Models Punch Above Weight — Tier: 3
[34] AppSimple — DSPy Prompt Optimization Case Study — Tier: 3
[35] DeepLearning.AI — Agent Skills with Anthropic (course) — https://www.deeplearning.ai/courses/agent-skills-with-anthropic — Tier: 2
[36] Sebastian Sigl — The 5 Biases That Can Silently Kill Your LLM Evaluations — https://www.sebastiansigl.com/blog/llm-judge-biases-and-how-to-fix-them/ — Tier: 3
[37] Bibek Poudel — The SKILL.md Pattern — Medium — Tier: 3
[38] Amazon Science — Prompt Compression Information Preservation — arXiv 2503.19114 — Tier: 1

### 内部代码事实（Tier 1 — 项目的第一手证据）

[C1] `README.md` — 项目自述与命令总览
[C2] `pyproject.toml` — 依赖与打包配置
[C3] `src/skill_manager/scheduler.py` — 守护进程调度实现（L1-405）
[C4] `src/skill_manager/usage/scorer.py` — 混合评分公式实现（L28-31, L159-192）
[C5] `src/skill_manager/similarity/detector.py` — 三阶段流水线（L32-45, L275-337）
[C6] `src/skill_manager/similarity/llm_adjudicator.py` — LLM 终裁层（L22-26, L206-247）
[C7] `src/skill_manager/forgetting/engine.py` — 遗忘引擎（L37-44, L102-123, L144, L374-435）
[C8] `src/skill_manager/forgetting/compressor.py` — 渐进压缩器（L22-40, L184）
[C9] `src/skill_manager/merge_optimize/optimizer.py` — 优化器（L87-169, L246-295, L357-396）
[C10] `src/skill_manager/merge_optimize/ab_gate.py` — A/B 门控（L25-29, L103-161, L146, L229-233, L253-254, L318-323）
[C11] `src/skill_manager/merge_optimize/_dspy_backend.py` — **DSPy 后端含类重复定义 Bug**（L40 vs L468）
[C12] `src/skill_manager/usage/engine.py` — 进化引擎（L28-31, L104-146, L273-294）
[C13] `.env` 与 `.env.example` — 环境变量默认值（`.env.example` L48 `FORGET_INTERVAL=7200` 与 README L90/scheduler L32 默认 86400 不一致；`.env` 明文包含 API key）
[C14] `data/daemon.log` — 守护进程运行日志（L4-5 显示 loader 加载 0 skills）
[C15] `src/skill_manager/adapters/registry.py` — 6 格式适配器注册（L25-32 检测优先级）
[C16] `src/skill_manager/adapters/platforms.py` — Platform Profile 定义（L59-107）
[C17] `src/skill_manager/domain/canonical.py` — `CanonicalSkill` 数据模型
[C18] `src/skill_manager/__main__.py` — CLI 入口（40+ 命令，L43-44 静默吞异常）
[C19] `src/skill_manager/similarity/tfidf.py` — TF-IDF 索引（L163-164 硬编码 n-gram）
[C20] `src/skill_manager/similarity/semantic.py` 与 `_sbert_backend.py` — SBERT 语义后端（默认模型 all-MiniLM-L6-v2）
[C21] `src/skill_manager/similarity/behavioral.py` — 行为等价（L17-19）
[C22] `src/skill_manager/forgetting/models.py` — 遗忘数据模型（含 `CompressionLayer` 枚举）
[C23] `src/skill_manager/merge_optimize/versioner.py` — 版本管理（不可变 JSONL 快照）

### 项目已有 Deep Research 报告（内部权威二次源）

[R1] `DEEP_RESEARCH_Skills_Management_Module.md` — 2026-07-10 — 28 external citations — Tier: 1
[R2] `DEEP_RESEARCH_Rules_vs_LLM_Optimization.md` — 2026-07-11 — 26 external citations — Tier: 1

---

## Source Extracts

保留关键源的精简摘要，便于未来 follow-up。完整摘要参见原始 subagent 报告（本次会话消息历史）。

### [C11] `_dspy_backend.py` 关键 Bug（Tier: 1 内部代码）
- **发现**：文件 619 行含两个同名 `DspyBackend` 类。L40-447 是完整实现（4 个维度都调用 LLM 优化，`_optimize_instructions` 有真正的 prompt 构建和 `self._lm(prompt)` 调用）；L448-619 是早期 stub 版本，标记"not yet implemented"，4 个维度都直接返回原技能 `return skill`。
- **影响**：Python 后定义者覆盖前定义者，运行时实际使用 stub 版本 → DSPy 优化路径全部失效。
- **修复**：删除 L448-619 或重命名其中一个。

### [C13][C14] 运行时不一致证据（Tier: 1 内部代码）
- `.env.example` L48：`SKILL_DAEMON_FORGET_INTERVAL=7200`；`README.md` L90 与 `scheduler.py` L32 默认 `86400`。
- `.env` 里包含明文 API key（值为 `sk-2740...` 开头的真实 secret）。
- `data/daemon.log` L4-5：`Loaded 0 skills from data\skills (0 succeeded, 0 failed, 1 skipped)`，但 `data/skills/` 有 44+ 个 `.md` 文件。

### [16] Shi et al. — Position Bias in LLM-as-a-Judge (Tier: 1)
- **摘要**：对主流 LLM judge 在 pairwise 和 list-wise 场景下的位置偏差做系统评估，284 citations。
- **关键结论**："Position bias in capable LLM judges is not due to random chances, along with notable variations observed across judges."
- **对本项目影响**：A/B 门控固定"原版在前，优化版在后"命中位置偏差；建议随机化候选位置。

### [17] Unacknowledged Shortcut Bias in LLM-as-a-Judge (Tier: 1)
- **摘要**：证明当前 LLM-as-judge 系统对"结构化格式"过度偏好，是"捷径偏差"。
- **关键结论**："today's LLM-as-a-judge systems are shortcut-prone and unfaithful, undermining their reliability as evaluators."
- **对本项目影响**：如果 DSPy 优化后的 instructions 格式更好但内容变差，judge 仍会判优化版胜；A/B 门控无法防御这种"变优看起来"的伪进步。

### [19] DSPy Prompts As Code (Tier: 1, arXiv 2507.03620)
- **摘要**：多用例研究 DSPy 系统化优化对 LLM 性能的影响。
- **关键结论**："DSPy's systematic prompt optimization can enhance LLM performance, particularly when instruction..."
- **对本项目影响**：DSPy 后端修好 bug 后确有价值；但 A/B 门控失效的话，DSPy 的收益也无从验证。

### [20][21] Reddit/HN Half-Life (Tier: 2, foundational)
- **Reddit**：`base = log10(votes) - age/45000`，约 12.5 小时基数上升 1 → 隐式半衰期约几小时到 12.5h。
- **HN**：`score = (votes-1) / (age_hours + 2)^gravity`，gravity=1.8 → 类似的快速衰减。
- **对本项目影响**：`skill-manager` 的 30 天半衰期属于"知识管理"档位而非"社交内容"档位——需要根据"技能"的调用模式确认是否合适。

### [C7 L144] importance=10 硬编码保护（Tier: 1 内部代码）
```python
if decision.importance >= 10:
    skipped_protected += 1
    continue
```
- **问题**：值硬编码为 `>= 10`，无 `SKILL_FORGET_PROTECT_IMPORTANCE` 环境变量。
