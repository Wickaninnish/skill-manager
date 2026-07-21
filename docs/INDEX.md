# Skill Manager 文档导航

> 按角色和需求快速定位所需文档

## 快速入口

| 我想... | 阅读 |
|---------|------|
| 快速了解这个项目是什么 | [README.md](../README.md) |
| 部署并开始使用 | [README.md § 安装/快速开始](../README.md#安装) |
| 了解全部 CLI 命令 | [README.md § 全部 CLI 命令参考](../README.md#全部-cli-命令参考) |
| 理解系统架构设计 | [architecture.md](architecture.md) |
| 理解默认单平台接管、备份和写回 | [single-platform-mode.md](single-platform-mode.md) |
| 调优参数适配我的场景 | [threshold-cookbook.md](threshold-cookbook.md) |
| 了解设计决策的背景依据 | [deep-research/](deep-research/) 系列 |

---

## 文档目录

### 入门级

| 文档 | 说明 | 目标读者 |
|------|------|---------|
| [../README.md](../README.md) | 项目概述、安装、快速开始、CLI 参考、配置 | 所有用户 |

### 理解级

| 文档 | 说明 | 目标读者 |
|------|------|---------|
| [architecture.md](architecture.md) | 系统架构、模块职责、数据流、设计约定 | 开发者 / 贡献者 |
| [single-platform-mode.md](single-platform-mode.md) | 单平台边界、目录接管、事务写回、备份恢复 | 用户 / 开发者 |
| [threshold-cookbook.md](threshold-cookbook.md) | 参数调优矩阵 + 三种场景预设 | 运维 / 高级用户 |

### 研究级（深度调研报告）

按时间顺序排列，后一篇建立在前一篇的基础之上：

| # | 文档 | 日期 | 核心主题 |
|---|------|------|---------|
| 1 | [deep-research/skills-management-module.md](deep-research/skills-management-module.md) | 2026-07-10 | 技能管理模块整体架构设计、六阶段路线图、28 来源 |
| 2 | [deep-research/rules-vs-llm-optimization.md](deep-research/rules-vs-llm-optimization.md) | 2026-07-11 | 纯规则 vs LLM 优化策略评估、DSPy/PromptWizard 技术选型、26 来源 |
| 3 | [deep-research/project-audit.md](deep-research/project-audit.md) | 2026-07-14 | 项目全面审计：Critical Bug、安全风险、统计学问题、Action Plan、38 外部 + 23 内部来源 |

> **建议阅读路径**：新贡献者 → 先读 architecture.md 了解模块关系，再按需查阅 deep-research 系列了解设计背景。普通用户 → 只需 README + threshold-cookbook。

---

## 文档维护约定

- `README.md` 是项目唯一入口文档，随功能变更同步更新
- `architecture.md` 在模块新增/重构时更新
- `threshold-cookbook.md` 在参数默认值变更时同步更新
- `deep-research/` 下的报告为历史快照，**不更新**（保留为设计决策的永久记录）
