# Skill Manager 2.2.1 · 多平台核对与稳定性修复

[下载 Windows x64 便携包](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.1/SkillManager-2.2.1-windows-x64.zip) · [SHA-256 校验文件](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.1/SkillManager-2.2.1-windows-x64.zip.sha256) · [官网](https://wickaninnish.github.io/skill-manager/) · [使用手册](https://github.com/Wickaninnish/skill-manager/blob/v2.2.1/docs/desktop.md)

如果同一份技能在不同客户端显示不一致，现在可以从「平台目录 → 核对客户端」排查来源。选择 Claude Code、OpenCode 或 Qoder，指定项目和技能名，即可查看对应入口和同名冲突。Codex 仍在「当前项目」核对。

## 本次修复

- **多平台识别。** 客户端核对使用独立临时目录和合成内容。隔离 OpenCode 1 和 2 的数据，等待清单就绪，修正无 Git 时误读上级目录及 Qoder 平铺 ZIP 入口名不一致时的来源识别。遇到超时和文件占用时保留原始错误，必要时提示临时目录位置。
- **Codex 项目提示。** 修复 Windows 安装路径含空格时可能漏提示的问题。新接入的等待上限从 2 秒调整为 8 秒，正常完成后立即继续。超时后仍可能收不到建议。
- **项目复盘。** 修复分批读取任务历史时遗漏版本依据的问题。遇到中途变更或证据不足的情况，相关任务仍不计入版本效果比较。
- **团队与文件。** 批准时的评测和人工验收说明与后来的切版重评分开保存。修复 Windows 长路径下的预览、安装、撤销与清理问题。团队分发和 Unix ZIP 导入保留脚本声明的执行权限。
- **桌面操作。** 修复在宽窗口打开详情、缩窄窗口后按回车丢失选择的问题。随包手册中的图片和本地章节链接也已修正。

## 如何升级

1. 备份本地资料。已接入 Codex 项目提示的用户，请在更换安装位置前用旧版移除由 Skill Manager 创建的接入。混合配置请先保留原件并逐项核对。退出旧版，包括系统托盘中的程序。
2. 将 ZIP 完整解压到新目录，保留全部子目录，运行 `SkillManager/SkillManager.exe`。使用原项目和学习库重新接入提示，按需重新勾选用量计数，再到 Codex 审阅并信任相关 Hook。
3. 使用团队服务时，请先备份团队数据，配套升级服务端和桌面端。旧版已覆盖的审批依据无法自动还原。旧包丢失的脚本执行权限请按可信原件逐份核对，必要时重新提交并审批。[团队部署说明](https://github.com/Wickaninnish/skill-manager/blob/v2.2.1/docs/team.md)

## 使用提示

清单可见只能说明客户端识别到了入口。OpenCode 1 遇到缺失技能时可能只给出通用错误，同名不同内容的副本也可能被交替选中。建议先核对来源，保留所需副本或使用不同名称。OpenCode 2 独立运行时可能已输出回复却未退出，有此情况可使用本机服务模式。

本次提供 Windows x64 便携包。文件 `SkillManager-2.2.1-windows-x64.zip` 的 SHA-256 为

```text
7055cc9222e78a4988dbab5b6812a2891410f4ddc1322acc7920b89d74bf0a30
```

## English

Version 2.2.1 adds client discovery checks for Claude Code, OpenCode and Qoder. It fixes Codex project tips on Windows paths with spaces, history verification across batches, approval records after switching versions, long paths, script permissions and keyboard selection. The Windows desktop UI is in Chinese.

Back up your data and extract the entire ZIP into a new directory. If you use project tips, remove the integration created by Skill Manager from the old installation before moving, then reconnect and review the hooks in Codex. Upgrade the team service and desktop app together. Check older approvals and script permissions against your original records. Use distinct names for different OpenCode skills.
