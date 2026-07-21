# Skill Manager

**Agent Skill Ops Layer** — 让技能库自己维护自己

[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://python.org)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

---

## 概述

Skill Manager 为 AI Agent 技能提供完整的生命周期管理。以 `SKILL.md` 开放规范为基础，统一管理 Qoder、Cursor、Claude、Copilot、Codex、ChatGPT 等主流平台的技能。

默认采用安全的**单平台接管模式**：程序一次只管理一个 Agent 平台的真实 skills 目录，扫描与建议自动运行，合并和遗忘默认需要确认。

### 默认单平台模式

    Agent 配置目录/
    ├── skills/                  # 平台实际读取；Skill Manager 直接管理
    └── skills_backup/           # 与 skills 同级；首次修改时自动创建
        └── 时间-操作/
            ├── manifest.json
            └── skills/          # 修改前的完整、已校验快照

- 接管目录时只读取并建立映射，不复制到 data/skills，也不创建备份。
- 合并、优化、重要性更新和遗忘恢复等修改，在操作前创建一次完整同级快照。
- 一次业务操作中的多文件变更会先在暂存目录完成并校验，再整体替换真实目录；失败时保留原目录。
- 单平台模式禁止跨平台合并。data/skills 仅保留为旧版文件导入兼容路径；统一多平台模式尚未启用。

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

| 能力 | 说明 | 运行方式 |
|------|------|:--:|
| 多格式适配 | 6 种平台格式互转，自动检测 | 手动 |
| 使用追踪 | 导入时自动记录使用，混合评分排名 | **自动** |
| 相似度检测 | 三阶段流水线 + LLM 终裁增强 | 自动 |
| 合并建议 | 检测重复并建议保留、特殊化或组合；默认人工确认 | 自动扫描 |
| 自动优化 | LLM + 纯规则双引擎，A/B 门控验证 | **自动** |
| 技能挖掘 | 从使用日志发现高频技能候选 | **自动** |
| 智能遗忘 | 长期未用技能四层渐进压缩；默认人工确认 | 自动分析 |

---

## 安装

### 前提条件

- Python 3.11+
- pip

### 基础安装

```bash
git clone <repo-url>
cd skill-manager
pip install -e .
```

### 增强精度（可选）

```bash
pip install -e ".[sbert]"         # 语义精排（提升相似度检测精度）
pip install -e ".[dspy]"          # LLM 驱动优化（需 OPENAI_API_KEY）
pip install -e ".[gui]"           # 图形界面（Streamlit 数据看板）
pip install -e ".[sbert,dspy]"    # 全部
pip install httpx                 # LLM 终裁 + A/B 门控（可选，零额外依赖）
```

---

## 快速开始

先接管一个 Agent 平台的真实目录：

    skill-manager manage-root ~/.codex/skills --platform codex
    skill-manager list

然后可启动后台扫描与维护：

```bash
# 启动守护进程（Ctrl+C 停止）
skill-manager daemon

# 后台运行
nohup skill-manager daemon > /dev/null 2>&1 &

# 自定义间隔（开发调试用）
skill-manager daemon --similarity-interval 60 --optimize-interval 30
```

守护进程自动执行的维护循环：

- **相似度扫描**（默认每 1 小时 + 导入后即时触发）：检测重复技能 → **LLM 终裁灰色地带** → 生成建议
- **渐进优化**（默认每 15 分钟）：反馈入队 → 逐技能优化 → **A/B 门控验证**
- **遗忘压缩**（默认每天一次）：分析长期未用技能 → 渐进压缩
- **技能挖掘**（默认每天一次）：扫描使用日志 → 发现高频技能候选

所有操作写入 `data/daemon.log`（10MB × 3 份自动轮转），支持 Ctrl+C 优雅退出。

### 自动写入开关

合并和遗忘的自动执行默认关闭。明确接受自动修改真实平台目录时才开启：

```bash
# 明确开启；每次实际修改仍会先创建同级完整备份
SKILL_DAEMON_AUTO_MERGE=true SKILL_DAEMON_AUTO_FORGET=true skill-manager daemon
```

---

## 图形界面 (GUI)

除 CLI 外，可启动一个基于 Streamlit 的数据看板，直观管理与监控技能库。

```bash
pip install -e ".[gui]"           # 安装 GUI 依赖

# 在项目根目录启动（数据目录为 ./data）
skill-manager gui                 # 默认 http://localhost:8501
skill-manager gui --port 8600     # 自定义端口

# 备用启动方式
python -m streamlit run src/skill_manager/gui/app.py
```

看板页面：

| 页面 | 能力 |
|------|------|
| 总览 | 库统计与按格式分布图、评分 Top 榜、守护进程状态与日志、一键触发扫描/优化 |
| 技能库 | 搜索/过滤、查看详情、评分明细、设置重要性、记录反馈、导出下载 |
| 添加技能 | 自动扫描标准目录或输入本机路径；先预览，再接管一个真实平台目录 |
| 相似度与合并 | 全量扫描相似对、查看合并建议并一键执行、两两多维度对比 |
| 优化与遗忘 | 优化队列、预览/运行指令优化、遗忘候选分析、压缩/恢复、审计日志 |

> GUI 与 CLI 共享同一套引擎与接管配置。目录扫描和接管不会修改技能；后续写操作先备份，再直接发布到 Agent 平台目录。侧栏“解除目录接管”只停止管理，不删除任何平台文件或备份。

---

## 日常使用

导入技能后使用已自动记录，无需手动 `record-usage`。只需在 Agent 纠正输出时标记反馈即可。

```bash
# 默认：接管一个平台目录
skill-manager manage-root ~/.codex/skills --platform codex

# 解除接管（不删除任何技能）
skill-manager unmanage-root

# 兼容旧版：导入独立文件
skill-manager import-file ./my-skill/SKILL.md

# 查看技能库
skill-manager list
skill-manager list --verbose

# 标记纠正反馈（仅此需要手动——Agent 判断输出有误时）
skill-manager record-usage codex:vercel-deploy --feedback correction

# 查看评分
skill-manager rank
skill-manager score codex:vercel-deploy
```

---

## 后台自动运行的机制

### 合并去重

当相似度检测发现两个技能完全重叠时，系统建议保留高分版本。确认执行后，低分技能包会从平台活动目录移除，但完整内容已存在操作前的同级快照和版本历史中，可恢复。**LLM 终裁层**对模糊边界（相似度 0.65-0.75）进行语义判断，减少误判。

```bash
# 查看自动合并结果
skill-manager merge-preview
skill-manager merge-pair codex:a codex:b --llm  # LLM 增强合并
skill-manager version-history codex:vercel-deploy
skill-manager version-rollback codex:vercel-deploy 1
```

### 自动指令优化

积累足够的"纠正"反馈后自动优化指令。每次只改一个维度（触发条件 / 指令内容 / 描述 / 示例）。

**双引擎 + A/B 门控**：优先使用 LLM 进行语义级优化 (⚠️ **实验性能力：当前 DSPy 模块正在修复中，可能会回退到规则引擎**)，优化后经 A/B 门控验证（10 轮 LLM 评估，优化版胜率 > 50% 才接受）。门控失败自动回退到纯规则优化。LLM 不可用时静默回退，保证离线场景 100% 可用。

```bash
# 查看优化队列
skill-manager optimize-queue

# 手动触发优化
skill-manager optimize-run --from-queue
skill-manager optimize-run --skill-id codex:test --llm  # 强制 LLM 增强
```

### 智能遗忘压缩

长期未用的技能自动渐进压缩，而非突然删除：

| 层级 | 触发条件 | 效果 |
|------|---------|------|
| 完整 | 活跃使用中 | 保持原始内容 |
| 紧凑 | ~30天未用 | 关键指令加粗标记 |
| 摘要 | ~60天未用 | 保留核心段落，约束词高亮 |
| MVSR | ~90天未用 | 最小可行表示（触发条件 + 备份指针） |

重要性设为 10 的技能**永不过滤**。压缩前自动归档，随时可一键恢复。

```bash
# 查看压缩状态
skill-manager forget-analyze
skill-manager forget-restore codex:vercel-deploy
skill-manager forget-log
```

---

## 全部 CLI 命令参考

### 守护进程

| 命令 | 说明 |
|------|------|
| `daemon [--similarity-interval s] [--optimize-interval s] [--forget-interval s] [--skill-miner-interval s]` | 启动后台扫描与维护（自动合并/遗忘默认关闭） |

### 技能管理

| 命令 | 说明 |
|------|------|
| `manage-root <path> --platform <format>` | 接管一个 Agent 平台真实目录（默认模式） |
| `unmanage-root` | 解除接管，不删除平台文件或备份 |
| `backup-list` | 列出当前接管目录的完整快照 |
| `backup-restore <snapshot> [--yes]` | 恢复快照；恢复前再次备份当前目录 |
| `import-file <path> [-f format]` | 导入单个技能文件，自动检测格式 |
| `import-dir <path> [--no-recursive]` | 批量导入目录下所有技能 |
| `list [--format fmt] [--verbose]` | 列出技能库 |
| `export <id> <format> [-o path]` | 导出为指定平台格式 |
| `stats` | 技能库统计 |
| `formats` | 列出支持的格式（codex/qoder/cursor/claude/copilot/chatgpt） |

### 使用追踪与评分

| 命令 | 说明 |
|------|------|
| `record-usage <id> [--success/--failure] [--feedback type]` | 记录技能调用（导入已自动记录，此命令用于标记反馈） |
| `score <id>` | 技能评分明细（频率 / 衰减 / 重要性） |
| `rank [--limit n] [--format fmt]` | 评分排名 |

### 技能挖掘

| 命令 | 说明 |
|------|------|
| `skill-miner [--days d] [--min-freq n] [--dry-run]` | 从使用日志发现高频技能候选 |

### 反馈分析

| 命令 | 说明 |
|------|------|
| `feedback-stats [id] [--min-signal n]` | 反馈类型分布统计 |
| `feedback-detail <id> [--limit n]` | 最近反馈条目详情 |

### 相似度与合并

| 命令 | 说明 |
|------|------|
| `similarity-scan [id] [--threshold t] [--top n]` | 全量扫描或单技能查询 |
| `similarity-compare <a> <b>` | 两技能多维度详细对比 |
| `similarity-duplicates [--threshold t]` | 检测完全重复对 |
| `merge-preview [--threshold t]` | 预览合并建议（守护进程自动执行） |
| `merge-pair <a> <b> [--dry-run] [--llm]` | 手动合并两个技能，可选 LLM 增强 |

### 版本管理

| 命令 | 说明 |
|------|------|
| `version-history <id>` | 查看版本历史 |
| `version-rollback <id> <version>` | 回滚到指定版本 |

### 优化与遗忘

| 命令 | 说明 |
|------|------|
| `optimize-queue [--check]` | 查看优化队列（守护进程自动消费） |
| `optimize-run [--from-queue] [--skill-id id] [--llm]` | 手动触发优化，可选 LLM 增强 |
| `forget-analyze [--score s] [--days d]` | 查看压缩候选（守护进程自动执行） |
| `forget-preview <id> <layer>` | 预览压缩效果 |
| `forget-restore <id>` | 恢复被压缩技能 |
| `forget-log [id] [--limit n]` | 遗忘审计日志 |

---

## 架构

### 模块结构

```
src/skill_manager/
├── __main__.py               # CLI 入口（40+ 命令）
├── scheduler.py              # 后台守护进程（事件驱动 + 定时）
├── domain/canonical.py       # CanonicalSkill 数据模型
├── adapters/                 # 6 平台适配器（自动格式检测）
├── skill/
│   ├── registry.py           # 技能注册表
│   ├── loader.py             # 文件加载器
│   └── persistence.py        # 技能序列化落盘助手（CLI/GUI 共享）
├── gui/                      # Streamlit 图形界面（服务层 + 多页看板）
├── usage/                    # 使用追踪 · 评分 · 反馈 · 技能挖掘
├── similarity/               # 三阶段相似度 · LLM 终裁层
├── merge_optimize/           # 合并 · 优化 · 版本 · AB门控
└── forgetting/               # 渐进压缩 · 审计日志
```

### 数据目录

```
data/
├── skills/                   # 技能源文件 + 候选技能
│   └── _candidates/          # 技能挖掘候选输出
├── usage/                    # 使用日志 + 优化队列
├── similarity/               # 语义嵌入缓存 + LLM终裁缓存
├── versions/                 # 不可变版本快照
├── merge_optimize/           # AB门控缓存与审计日志
├── forgetting/               # 遗忘审计日志
└── daemon.log                # 守护进程运行日志
```

### 设计约定

- **JSONL 持久化**：所有日志追加写入，损坏行自动跳过
- **模块级单例**：`get_xxx()` 全局实例，线程安全
- **环境变量配置**：所有阈值可通过 `.env` 覆盖
- **Lazy Import**：CLI 命令内延迟导入，启动快速
- **零新依赖**：守护进程 100% stdlib 实现

---

## 配置

复制 `.env.example` 为 `.env`，按需调整：

```ini
# 基础
SKILLS_DIR=data/skills

# 评分权重
SKILL_SCORE_ALPHA=0.4
SKILL_SCORE_BETA=0.4
SKILL_SCORE_GAMMA=0.2
SKILL_SCORE_HALF_LIFE=30

# 进化队列
SKILL_EVOLUTION_SIGNAL_THRESHOLD=3
SKILL_EVOLUTION_DAYS_THRESHOLD=7

# 遗忘阈值（越低越激进）
SKILL_FORGET_COMPACT_SCORE=40
SKILL_FORGET_COMPACT_DAYS=30
SKILL_FORGET_SUMMARY_SCORE=25
SKILL_FORGET_SUMMARY_DAYS=60
SKILL_FORGET_MVSR_SCORE=10
SKILL_FORGET_MVSR_DAYS=90
SKILL_FORGET_COOLDOWN_DAYS=30

# 守护进程
SKILL_DAEMON_SIMILARITY_INTERVAL=3600
SKILL_DAEMON_OPTIMIZE_INTERVAL=900
SKILL_DAEMON_FORGET_INTERVAL=86400
SKILL_DAEMON_SKILL_MINER_INTERVAL=86400
SKILL_DAEMON_LOOP_SLEEP=60
SKILL_DAEMON_AUTO_MERGE=false
SKILL_DAEMON_AUTO_FORGET=false
SKILL_DAEMON_LOG_FILE=data/daemon.log

# SBERT 语义后端（需 pip install skill-manager[sbert]）
SKILL_SBERT_MODEL_PATH=all-MiniLM-L6-v2

# LLM 增强（需 httpx + API key）
# SKILL_LLM_ADJUDICATION_ENABLED=true    # 相似度 LLM 终裁
# SKILL_LLM_API_KEY=sk-...
# SKILL_LLM_API_URL=https://api.openai.com/v1
# SKILL_LLM_MODEL=gpt-4o-mini

# DSPy LLM 优化（需 pip install -e ".[dspy]"）
SKILL_DSPY_MODEL=gpt-4o-mini
# OPENAI_API_KEY=sk-...

# A/B 门控（DSPy 优化结果验证）
# SKILL_AB_GATE_ENABLED=true
# SKILL_AB_GATE_ROUNDS=10
```

---

## 更多文档

| 文档 | 说明 |
|------|------|
| [docs/architecture.md](docs/architecture.md) | 系统架构、模块职责、数据流、设计约定 |
| [docs/threshold-cookbook.md](docs/threshold-cookbook.md) | 参数调优矩阵 + 三种规模场景预设 |
| [docs/INDEX.md](docs/INDEX.md) | 文档导航索引 |
| [docs/deep-research/](docs/deep-research/) | 深度调研报告（设计背景与决策依据） |

---

## 开发

```bash
# 全部测试（175 个）
python -m pytest tests/unit/ -v

# 代码检查
ruff check src/
mypy src/
```

- Python 3.11+ · 严格类型注解 · Ruff + MyPy · 行宽 100 · 中文 CLI 输出
