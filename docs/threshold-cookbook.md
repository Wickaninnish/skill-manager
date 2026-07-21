# Skill Manager: 参数与阈值调优手册

Skill Manager 设计了高度可定制的阈值与参数系统，允许不同规模的用户针对自身场景定制行为。本文档提炼了各个核心参数的意义、行业基线对齐以及不同场景下的最佳预设。

---

## 一、核心参数调优矩阵

### 1.1 评分系统

| 参数 | 默认值 | 建议区间 | 说明 |
|------|:--:|:--:|------|
| `SKILL_SCORE_ALPHA` | 0.4 | [0.3, 0.5] | 频率权重——用户使用行为不均衡（长尾明显）时降低 |
| `SKILL_SCORE_BETA` | 0.4 | [0.3, 0.5] | 衰减权重——技能演进慢的团队可降低 |
| `SKILL_SCORE_GAMMA` | 0.2 | [0.1, 0.3] | 重要性权重——手动标注多的场景提高 |
| `SKILL_SCORE_HALF_LIFE` | 30 天 | [14, 90] 天 | 半衰期——高频迭代团队降到 14 天；长周期知识库升到 60-90 天 |

**评分公式**：`total = 0.4·log₂(1+N)·10 + 0.4·100·e^(-ln2/30·d) + 0.2·importance·10`

> **参考基线**：Reddit hot 排序半衰期约 12.5 小时，Hacker News 约数小时，Confluence 陈旧检测建议 30-90 天。本项目定位于"知识管理"档位（而非社交内容），30 天适合大多数技能库场景。

### 1.2 进化引擎

| 参数 | 默认值 | 建议区间 | 说明 |
|------|:--:|:--:|------|
| `SKILL_EVOLUTION_SIGNAL_THRESHOLD` | 3 次 | [2, 5] 次 | correction 反馈累积多少次触发优化——想要快速响应降到 2 |
| `SKILL_EVOLUTION_DAYS_THRESHOLD` | 7 天 | [3, 14] 天 | 反馈达天数阈值也触发——结合团队 sprint 长度调整 |

### 1.3 遗忘压缩

| 参数 | 默认值 | 建议区间 | 说明 |
|------|:--:|:--:|------|
| `SKILL_FORGET_COMPACT_SCORE` | 40 | 30-50 | score < 此值 + days ≥ COMPACT_DAYS → 压缩到 COMPACT 层 |
| `SKILL_FORGET_COMPACT_DAYS` | 30 天 | 21-60 | 首次压缩的天数条件 |
| `SKILL_FORGET_SUMMARY_SCORE` | 25 | 15-30 | 触发 SUMMARY 压缩的得分阈值 |
| `SKILL_FORGET_SUMMARY_DAYS` | 60 天 | 45-90 | SUMMARY 层天数条件 |
| `SKILL_FORGET_MVSR_SCORE` | 10 | 5-15 | 触发 MVSR 最小压缩的得分阈值——保守场景降低以延缓压缩 |
| `SKILL_FORGET_MVSR_DAYS` | 90 天 | 60-180 | MVSR 层天数条件——保守场景延长到 180 天 |
| `SKILL_FORGET_COOLDOWN_DAYS` | 30 天 | [14, 60] | 两次压缩间的冷却期——快速迭代场景降到 14 |
| `SKILL_FORGET_PROTECT_IMPORTANCE` | 10 | 8-10 | importance ≥ 此值的技能**永不过滤** |

**遗忘层级示意**：
```
FULL (活跃) → COMPACT (~30天) → SUMMARY (~60天) → MVSR (~90天)
                                                      ↓
                                               备份指针 → 可恢复
```

### 1.4 相似度检测

| 参数 | 默认值 | 建议区间 | 说明 |
|------|:--:|:--:|------|
| `SKILL_SIM_W_TFIDF` | 0.35 | [0.25, 0.40] | TF-IDF 词汇相似度权重 |
| `SKILL_SIM_W_SEMANTIC` | 0.40 | [0.30, 0.50] | 语义嵌入权重——中文占比高或同义词多时提高 |
| `SKILL_SIM_W_BEHAVIORAL` | 0.25 | [0.15, 0.30] | 行为等价权重 |
| `SKILL_SIM_TFIDF_THRESHOLD` | 0.3 | [0.2, 0.4] | Stage 1 粗筛阈值——文档短噪声多时降至 0.2 |
| `SKILL_SIM_GRAY_LOW` | 0.65 | [0.60, 0.70] | LLM 终裁灰色地带下界 |
| `SKILL_SIM_GRAY_HIGH` | 0.75 | [0.70, 0.80] | LLM 终裁灰色地带上界 |
| `SKILL_SBERT_MODEL_PATH` | all-MiniLM-L6-v2 | — | 中文场景建议 `paraphrase-multilingual-MiniLM-L12-v2` |

### 1.5 A/B 门控

| 参数 | 默认值 | 建议区间 | 说明 |
|------|:--:|:--:|------|
| `SKILL_AB_GATE_ENABLED` | true | — | 是否启用 A/B 门控验证（DSPy 优化结果） |
| `SKILL_AB_GATE_ROUNDS` | 10 | [20, 50] | 评估轮数——10 轮统计功效不足，建议至少 20（追求严谨用 30+） |
| `SKILL_AB_GATE_THRESHOLD` | 0.5 | [0.5, 0.65] | 优化版胜率阈值——保守场景提高到 0.6-0.65 |

> ⚠️ **统计学提醒**：10 轮伯努利试验的 95% 置信区间宽度约 ±0.30，win_rate=6/10 无法在统计上显著区分于随机（0.5）。建议企业级部署使用 `SKILL_AB_GATE_ROUNDS=30`。

### 1.6 守护进程

| 参数 | 默认值 | 说明 |
|------|:--:|------|
| `SKILL_DAEMON_SIMILARITY_INTERVAL` | 3600s | 相似度扫描间隔（导入后也即时触发） |
| `SKILL_DAEMON_OPTIMIZE_INTERVAL` | 900s | 优化任务轮询间隔 |
| `SKILL_DAEMON_FORGET_INTERVAL` | 86400s | 遗忘扫描间隔（每天一次） |
| `SKILL_DAEMON_SKILL_MINER_INTERVAL` | 86400s | 技能挖掘间隔 |
| `SKILL_DAEMON_LOOP_SLEEP` | 60s | 主循环 tick 间隔 |
| `SKILL_DAEMON_AUTO_MERGE` | false | 是否自动执行合并（默认仅扫描报告） |
| `SKILL_DAEMON_AUTO_FORGET` | false | 是否自动执行遗忘（默认仅分析报告） |

---

## 二、场景预设

按团队规模选择对应预设，复制到 `.env` 文件即可。

### 场景一：个人开发者 (Solo Developer)

**特点**：自己清楚所有技能的作用，容忍度高，希望系统快速反馈和频繁自我优化。

```env
# 评分：更快衰减（14天半衰期）
SKILL_SCORE_HALF_LIFE=14

# 进化：低门槛快速响应
SKILL_EVOLUTION_SIGNAL_THRESHOLD=2
SKILL_EVOLUTION_DAYS_THRESHOLD=3

# 遗忘：较宽容，不急于压缩
SKILL_FORGET_COMPACT_SCORE=50
SKILL_FORGET_COMPACT_DAYS=45
SKILL_FORGET_SUMMARY_SCORE=30
SKILL_FORGET_SUMMARY_DAYS=90
SKILL_FORGET_MVSR_SCORE=15
SKILL_FORGET_MVSR_DAYS=120
SKILL_FORGET_COOLDOWN_DAYS=14

# A/B：接受低统计效力
SKILL_AB_GATE_ROUNDS=10
SKILL_AB_GATE_THRESHOLD=0.5

# 守护进程：快速模式
SKILL_DAEMON_SIMILARITY_INTERVAL=1800
SKILL_DAEMON_OPTIMIZE_INTERVAL=300
```

### 场景二：敏捷小团队 (Agile Small Team)

**特点**：技能库更新较快，团队成员共建，需要在稳定性和快速反馈之间取得平衡。默认配置已基本适用，仅需微调。

```env
# 评分：默认 30 天半衰期
SKILL_SCORE_HALF_LIFE=30

# 进化：默认阈值
SKILL_EVOLUTION_SIGNAL_THRESHOLD=3
SKILL_EVOLUTION_DAYS_THRESHOLD=7

# 遗忘：默认层级
SKILL_FORGET_COMPACT_DAYS=30
SKILL_FORGET_SUMMARY_DAYS=60
SKILL_FORGET_MVSR_DAYS=90

# A/B：适度提高统计效力
SKILL_AB_GATE_ROUNDS=20
SKILL_AB_GATE_THRESHOLD=0.5

# 相似度：中文团队适度提高语义权重
SKILL_SIM_W_SEMANTIC=0.45
```

### 场景三：企业级长周期知识库 (Enterprise Long-Term Repo)

**特点**：技能极其重要，宁可不优化也不要改错；某些低频技能可能一季度只用一次，但绝对不能被遗忘。

```env
# 评分：长半衰期，高重要性权重
SKILL_SCORE_HALF_LIFE=90
SKILL_SCORE_ALPHA=0.3
SKILL_SCORE_BETA=0.4
SKILL_SCORE_GAMMA=0.3

# 进化：高门槛，保守
SKILL_EVOLUTION_SIGNAL_THRESHOLD=5
SKILL_EVOLUTION_DAYS_THRESHOLD=14

# 遗忘：极力延缓压缩
SKILL_FORGET_COMPACT_SCORE=20
SKILL_FORGET_COMPACT_DAYS=90
SKILL_FORGET_SUMMARY_SCORE=10
SKILL_FORGET_SUMMARY_DAYS=180
SKILL_FORGET_MVSR_SCORE=5
SKILL_FORGET_MVSR_DAYS=365
SKILL_FORGET_COOLDOWN_DAYS=60
SKILL_FORGET_PROTECT_IMPORTANCE=8

# A/B：严格统计验证
SKILL_AB_GATE_ROUNDS=30
SKILL_AB_GATE_THRESHOLD=0.60

# 安全：仅扫描不自动执行
SKILL_DAEMON_AUTO_MERGE=false
SKILL_DAEMON_AUTO_FORGET=false
```

---

## 三、参数修改后的验证

修改任何阈值后，建议执行以下验证步骤：

```bash
# 1. 验证评分变化
skill-manager rank --limit 10

# 2. 验证遗忘决策变化
skill-manager forget-analyze

# 3. 验证相似度阈值变化
skill-manager similarity-scan --threshold <new_value>

# 4. 查看守护进程日志确认运行正常
tail -f data/daemon.log
```

> 💡 **渐进调优原则**：每次只改 1-2 个参数，运行至少一个完整周期（相似度扫描 + 遗忘分析）后再评估效果。避免一次性大幅调整导致不可预期的行为。
