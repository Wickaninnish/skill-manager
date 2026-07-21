# Skill Manager 系统架构

> 面向开发者和贡献者的架构深度文档

## 概述

Skill Manager 采用**三层架构**（CLI 层 → 核心引擎层 → 存储层），为 AI Agent 技能提供完整的生命周期管理。设计哲学：**文件系统原生 + JSONL 审计日志**，牺牲部分学习效率换取完全的透明性和可审计性。

---

## 一、整体架构

```
┌──────────────────────────────────────────────────────────┐
│                      CLI 层 (Typer + Rich)                │
│  import · list · score · merge · optimize · skill-miner  │
├──────────────────────────────────────────────────────────┤
│                      核心引擎层                           │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────────┐│
│  │ 适配引擎  │ │ 评分引擎  │ │ 进化引擎  │ │  遗忘引擎     ││
│  │ 6格式互转 │ │ 混合评分  │ │ 自动合并  │ │  渐进压缩     ││
│  │ 相似检测  │ │ 技能挖掘  │ │ AB门控    │ │  LLM终裁      ││
│  └──────────┘ └──────────┘ └──────────┘ └──────────────┘│
├──────────────────────────────────────────────────────────┤
│                    存储层 (JSONL)                         │
│  usage_log · versions · forgetting_log · ab_gate_log    │
└──────────────────────────────────────────────────────────┘
```

---

## 二、模块详解

### 2.1 模块目录结构

```
src/skill_manager/
├── __main__.py               # CLI 入口（40+ 命令）
├── scheduler.py              # 后台守护进程（事件驱动 + 定时）
├── domain/
│   └── canonical.py          # CanonicalSkill 统一数据模型
├── adapters/                 # 6 平台适配器（自动格式检测）
│   ├── base.py               # SkillAdapter 抽象基类
│   ├── registry.py           # 适配器注册与检测优先级
│   ├── platforms.py          # Platform Profile 定义
│   ├── codex.py / qoder.py / claude.py / cursor.py / copilot.py / chatgpt_adapter.py
│   └── yaml_adapter.py       # 通用 YAML 适配器
├── skill/
│   ├── schema.py             # 技能数据结构定义
│   ├── registry.py           # 技能注册表（单例）
│   └── loader.py             # 文件系统加载器
├── usage/                    # 使用追踪 · 评分 · 反馈 · 技能挖掘
│   ├── tracker.py            # 使用事件记录器
│   ├── scorer.py             # 混合评分引擎（α·频率 + β·衰减 + γ·重要性）
│   ├── collector.py          # 反馈采集
│   ├── classifier.py         # 反馈分类器（4 类）
│   ├── engine.py             # 进化引擎（反馈入队 → 触发优化）
│   ├── skill_miner.py        # 技能挖掘（从日志发现高频候选）
│   └── models.py             # 数据模型
├── similarity/               # 三阶段相似度 · LLM 终裁
│   ├── detector.py           # 三阶段流水线编排
│   ├── tfidf.py              # Stage 1: TF-IDF 字符 n-gram 粗筛
│   ├── semantic.py           # Stage 2: SBERT 语义嵌入精排
│   ├── behavioral.py         # Stage 3: 行为等价交叉验证
│   ├── llm_adjudicator.py    # LLM 终裁层（灰色地带仲裁）
│   ├── text_processor.py     # 文本预处理
│   ├── models.py             # 数据模型
│   └── _sbert_backend.py     # SBERT 后端封装
├── merge_optimize/           # 合并 · 优化 · 版本 · AB 门控
│   ├── merger.py             # 技能合并引擎
│   ├── optimizer.py          # 双引擎优化器（DSPy + 规则回退）
│   ├── ab_gate.py            # A/B 门控验证
│   ├── versioner.py          # 不可变版本快照
│   ├── models.py             # 数据模型
│   └── _dspy_backend.py      # DSPy LLM 优化后端
└── forgetting/               # 渐进压缩 · 审计日志
    ├── engine.py             # 遗忘决策引擎
    ├── compressor.py         # 渐进压缩器（四层）
    └── models.py             # 数据模型（CompressionLayer 枚举）
```

### 2.2 核心模块职责

#### CanonicalSkill — 统一数据模型 ([domain/canonical.py](../src/skill_manager/domain/canonical.py))

所有 6 种平台格式的中间表示：

```python
@dataclass
class CanonicalSkill:
    id: str                    # 唯一标识，如 "codex:vercel-deploy"
    name: str                  # 技能名称
    description: str           # 功能描述
    triggers: list[str]        # 触发条件
    instructions: str          # 核心指令
    examples: list[dict]       # 输入输出示例
    resources: list[str]       # 引用资源路径
    source_format: str         # 源格式（codex/qoder/cursor/claude/copilot/chatgpt）
    metadata: dict             # 扩展元数据
    _sm_version: int           # 内部版本号
```

#### 适配引擎 — 6 种格式自动检测与互转 ([adapters/](../src/skill_manager/adapters/))

- 采用**适配器模式**（Adapter Pattern），每个平台一个适配器
- 自动格式检测基于文件扩展名 + 内容特征，优先级顺序可配置
- `registry.py` 管理 `_DETECT_PRIORITY` 列表，按顺序尝试解析
- 支持双向转换：`parse(raw → CanonicalSkill)` 和 `serialize(CanonicalSkill → platform_format)`

#### 混合评分引擎 ([usage/scorer.py](../src/skill_manager/usage/scorer.py))

```
total = α · freq + β · recency + γ · importance

freq       = log₂(1 + count) · 10          # 对数频率，1次→10, 31次≈50
recency    = 100 · e^(-ln2 / half_life · days)  # 指数衰减，半衰期默认30天
importance = metadata["importance"] · 10    # 0-10 → 0-100

默认权重: α=0.4, β=0.4, γ=0.2
```

#### 三阶段相似度检测 ([similarity/detector.py](../src/skill_manager/similarity/detector.py))

```
Stage 1  TF-IDF 字符 2/3/4-gram, cos ≥ 0.3   → 粗筛（廉价、高召回）
Stage 2  语义: SBERT 或 native Jaccard        → 精排（贵、高精度）
Stage 3  行为: triggers/examples/resources    → 交叉验证
最终     w₁·tfidf + w₂·semantic + w₃·behavioral → 综合判定
LLM 终裁  final ∈ [0.65, 0.75] → gpt-4o-mini 灰色地带仲裁
```

#### 进化引擎 — 反馈驱动优化 ([merge_optimize/](../src/skill_manager/merge_optimize/))

```
correction 反馈 → EvolutionEngine 累积（count≥3 或 days≥7）→ 入队
    → SkillOptimizer 消费队列
    → 选维度（triggers/instructions/description/examples）
    → 尝试 DSPy LLM 优化 → 失败回退到纯规则
    → A/B 门控验证（10 轮 LLM 评估，win_rate > 0.5 才接受）
    → 归档版本快照
```

关键设计：
- **双引擎**：LLM (DSPy) 优先，纯规则兜底，保证离线可用
- **A/B 门控**：优化后必须通过统计学验证，防止退化
- **一次一维**：单次优化只改一个维度，避免不可控
- **不可变版本**：每次优化生成新版本快照，支持一键回滚

#### 渐进遗忘引擎 ([forgetting/](../src/skill_manager/forgetting/))

| 层级 | 触发条件 | 效果 |
|------|---------|------|
| FULL | 活跃使用中 | 保持原始内容 |
| COMPACT | score < 40 且 days ≥ 30 | 关键指令加粗标记 |
| SUMMARY | score < 25 且 days ≥ 60 | 保留核心段落，约束词高亮 |
| MVSR | score < 10 且 days ≥ 90 | 最小可行表示（触发条件 + 备份指针） |

- importance=10 的技能**永不过滤**
- 压缩前强制归档到 versions.jsonl，完全可逆
- 冷却期 30 天，防止同一技能被反复压缩

---

## 三、守护进程调度模型

`SkillDaemon` ([scheduler.py](../src/skill_manager/scheduler.py)) 采用**定时轮询 + 事件驱动**混合模型：

| 任务 | 默认间隔 | 触发方式 | 防重叠 |
|------|:--:|------|:--:|
| 相似度扫描 | 3600s | 定时 + 导入后即时触发（文件触发器） | `_running` 标志位 |
| 渐进优化 | 900s | 定时轮询 | 同上 |
| 遗忘压缩 | 86400s | 每天一次 | 同上 |
| 技能挖掘 | 86400s | 每天一次 | 同上 |

- 主循环 `Event.wait(timeout=60s)`，每 60 秒 tick 一次
- 事件驱动：CLI `import-file/dir` 后写入 `data/.trigger_similarity`，daemon 检测到立即触发
- `RotatingFileHandler(10MB, 3 份)` 日志自动轮转
- SIGINT/SIGTERM 优雅退出（Windows 兼容）

---

## 四、数据目录结构

```
data/
├── skills/                   # 技能源文件 + _candidates/（技能挖掘候选）
├── usage/                    # usage_log.jsonl + evolution_queue.jsonl
├── similarity/               # embeddings.json（SBERT 缓存）
├── versions/                 # 不可变版本快照
├── merge_optimize/           # A/B 门控缓存与审计日志
├── forgetting/               # 遗忘审计日志
└── daemon.log                # 守护进程运行日志（10MB × 3 轮转）
```

---

## 五、设计约定

| 约定 | 说明 |
|------|------|
| **JSONL 持久化** | 所有日志追加写入，损坏行自动跳过，兼容手动编辑 |
| **模块级单例** | `get_xxx()` 全局实例，线程安全，懒初始化 |
| **环境变量配置** | 所有阈值可通过 `.env` 覆盖，代码内提供合理默认值 |
| **Lazy Import** | CLI 命令内延迟导入重型模块，启动时间 < 200ms |
| **零新依赖** | 守护进程 100% stdlib，不依赖 Celery/APScheduler/asyncio |
| **严格类型注解** | Python 3.11+，Ruff + MyPy 检查，行宽 100 |
| **中文 CLI 输出** | 面向中文用户的命令行交互 |

---

## 六、关键数据流

### 默认单平台接管与写回流程

    manage-root <真实 skills 目录> --platform <平台>
      → 只读发现、显式平台解析、重复 ID 校验
      → ManagedRootStore 记录唯一活动目录
      → SkillRegistry 直接从真实目录加载
      → 扫描/建议（不写文件）
      → 用户确认合并、优化或遗忘
      → 在 skills 同级的 skills_backup 创建完整快照并校验哈希
      → 从快照建立暂存目录并写入一次业务操作的全部变更
      → 重新解析并校验技能 ID；确认真实目录未被并发修改
      → 同父目录原子切换暂存目录与真实目录
      → 失败则恢复原目录；成功后保留快照

单平台模式不读取 data/skills 管理副本，也不允许跨平台合并。平台格式无法表达的
内部元数据存放于按接管目录隔离的 sidecar 状态中。

### 反馈驱动优化流程

```
用户手动: skill-manager record-usage <id> --feedback correction
  → FeedbackClassifier.classify()
  → 仅 "correction" 类型 → EvolutionEngine.ingest()
  → 累积 ≥ 3 次 或 ≥ 7 天 → 入队 evolution_queue.jsonl
  → SkillOptimizer.optimize_next()
  → 选维度 → DSPy / 规则优化 → A/B 门控 → 接受/回滚
  → Versioner.archive() # 归档快照
```

---

## 七、扩展点

| 扩展点 | 文件 | 说明 |
|------|------|------|
| 新平台适配器 | `adapters/` | 实现 `SkillAdapter` 接口，注册到 `registry.py` |
| 新评分维度 | `usage/scorer.py` | 在 `_compute_total_score()` 中添加新项 |
| 新相似度方法 | `similarity/` | 添加新 Stage，更新 `detector.py` 权重 |
| 新优化策略 | `merge_optimize/optimizer.py` | 在 `_optimize_*()` 系列方法中添加 |
| 新遗忘层级 | `forgetting/compressor.py` | 在 `CompressionLayer` 枚举添加新层级 |
| LLM 后端替换 | `_dspy_backend.py` / `llm_adjudicator.py` | 替换 LLM 调用，保持接口不变 |
