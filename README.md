<h1 align="center"><img src="docs/images/logo.png" width="36" height="36" align="absmiddle" alt=""> Skill Manager</h1>

<p align="center">
  <strong>在 Windows 上管理 Codex、Claude Code、OpenCode 和 Qoder 的技能</strong><br>
  <a href="README.en.md">English guide</a> · Windows desktop app for managing AI agent skills (<code>SKILL.md</code>)
</p>

<p align="center">
  <a href="https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.0/SkillManager-2.2.0-UI-unified-windows-x64.zip"><strong>↓ 下载 Windows x64 便携版 · v2.2.0</strong></a><br>
  <a href="https://wickaninnish.github.io/skill-manager/">项目官网</a>
  &nbsp; · &nbsp; <a href="https://github.com/Wickaninnish/skill-manager/releases/tag/v2.2.0">更新说明</a>
  &nbsp; · &nbsp; <a href="docs/desktop.md">使用手册</a>
  &nbsp; · &nbsp; <a href="docs/team.md">团队部署</a>
</p>

Skill Manager 是一款可视化 AI 技能管理器。它把个人目录和项目里的同名技能放在一起，方便你[排查冲突、补齐缺失文件](docs/codex-skills.md)，也能帮你[查看 Codex 在某次任务中读过哪一份技能](docs/codex-skills.md#如何查看技能使用记录)。

![我的技能汇总两个目录中的 data-analysis，右侧列出缺失的引用文件和可供补齐的副本](docs/images/library.png)

<p align="center"><sub>Windows 版 2.2.0 实机截图，均使用演示数据。</sub></p>

## 下载与启动

1. 下载 [Windows x64 便携包](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.0/SkillManager-2.2.0-UI-unified-windows-x64.zip)，完整解压到新目录。无需安装 Python。升级前请从托盘退出旧版并[备份本地数据](docs/desktop.md#资料与恢复)。
2. 打开 `SkillManager` 文件夹，双击 **`SkillManager.exe`**。保留同级的 `_internal`、`SkillManagerHook` 和 `SkillManagerTeam` 文件夹。
3. 在「我的技能」查看自动识别的技能。若项目里的技能没有出现，点左下角「平台目录 → 扫描项目」选择项目文件夹。

<details>
<summary>核对下载文件的 SHA-256</summary>

在下载目录打开 PowerShell，运行下方命令，将结果与 [SHA-256 校验文件](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.0/SkillManager-2.2.0-UI-unified-windows-x64.zip.sha256) 中的摘要对照。

```powershell
Get-FileHash .\SkillManager-2.2.0-UI-unified-windows-x64.zip -Algorithm SHA256
```

</details>

## 如何统一管理多个平台的 AI 技能

Skill Manager 可以扫描、比较和同步四个平台的 `SKILL.md` 技能包，也支持[自定义技能目录](docs/desktop.md#平台目录)。项目启用状态、CLI 启动方案和任务复盘目前仅支持 Codex。

| 想做什么 | 从哪里开始 |
| --- | --- |
| 找到分散在不同目录的技能 | 在「我的技能」按 `Ctrl+K` 搜索，组合筛选平台、来源和状态。双击同名技能可对照版本、位置和内容指纹。 |
| 把 Codex 技能同步到 Claude Code | 选中 `~/.agents/skills` 下的可写技能，点「同步」，勾选 `~/.claude/skills`，预览后确认。同步会复制整个技能包，包括脚本和参考文件。[了解同步与冲突处理](docs/desktop.md#从原地使用到集中管理) |
| 安装、更新或分发 | 从文件夹、ZIP、公开 GitHub 仓库或 HTTPS Git 仓库预览内容，选定要同步的目录。也可以只存入本地仓库。 |
| 为不同项目选用不同副本 | 在「CLI 启动方案」按来源选择继承、启用或停用。设置只影响按方案启动的独立 Codex CLI，已有会话和全局配置保持不变。 |
| 验证或撤销变更 | 在「技能体检 → 变更验证」复查修复结果。在「操作历史」按名称或路径找回记录，核对影响范围后恢复。 |

## 如何排查同名技能冲突和缺失文件

**两份技能版本号相同，为什么还会冲突？** 图中的两份 `data-analysis` 都标为 `2.3.1`，其中一份缺少 `references/checklist.md`。Codex 的项目清单显示两份同时启用，技能体检因此提示「同名不同内容同时启用」。

点「比较来源」核对差异。要保留项目定制版，可点「只用这份」预览 Codex CLI 启动方案。若只是漏了文件，可在「可批量补齐」预览来源和目标，确认后再写入。[查看这个例子的检查和修复过程](docs/codex-skills.md)

![技能体检筛选已启用的技能，展示两个同名来源的冲突证据和比较入口](docs/images/health.png)

## 如何查看 Codex 技能使用记录

**「已启用」只说明当前项目可以使用这份技能。** 要查某次任务，选好项目，在「能力进化」点击「读取历史」，进入「技能表现」按路径查看读取指令或执行脚本的记录。仅在对话中提到技能名不会计入使用。图中有 4 轮演示任务读取了 `code-review`，其中 3 轮通过人工验收，1 轮需要返工。

点「核对任务」查看具体记录，或点「发起复盘」审阅改进建议。可以编辑草案、预览差异，再决定是否采用。之后在「改进历史」对照前后表现，必要时撤回。[查看项目学习与复盘说明](docs/desktop.md#能力进化)

![技能表现按来源汇总使用轮次和人工验收结果，右侧可以核对任务或发起复盘](docs/images/performance.png)

## 团队评测与版本发布

**先试一轮审批。** 打开「团队技能 → 体验示例团队」，无需账号即可切换四种角色。图中「代码交接」有一项检查未通过，「交付检查」还需要人工验收。演练在临时目录中进行，关闭后清除。

正式团队可以在局域网共享技能。发布者选择要提交的技能包，审批者核对文件差异与评测结果，成员按需安装或切换已批准的版本。提交人不能审批自己的版本。[组建团队与邀请成员](docs/team.md#在局域网组建团队)

![团队演练中的待审批列表，展示自动检查未通过与待人工验收两种状态](docs/images/team-review.png)

## 数据与权限

- **常规体检和项目核对**在本机运行，无需模型 API Key。后台学习和自动复盘默认关闭，按项目分别开启。
- **手动复盘**可先核对待发送内容。模型复盘需要已登录 ChatGPT 的本机 Codex CLI，可能消耗账户额度。
- **团队网络服务**默认关闭。加入团队不会自动上传个人技能库、项目经验或会话历史。提交版本前可预览包内文件。

## 从源码运行

在 Windows 的 Python 3.11–3.14 虚拟环境中，进入仓库根目录后运行以下命令。

```powershell
python -m pip install -e .
skill-manager
```

<details>
<summary>常用启动参数、测试与打包</summary>

| 命令 | 用途 |
| --- | --- |
| `skill-manager --team-demo` | 用临时数据体验团队协作 |
| `skill-manager --team` | 直接进入团队技能 |
| `skill-manager --project . --evolution` | 查看当前项目的改进建议 |
| `skill-manager --project . --skill-performance YYYY-MM-DD` | 按任务完成日期查看技能表现 |
| `skill-manager --help` | 查看全部启动选项 |

`skill-manager desktop`、`skill-manager-desktop`、`python -m skill_manager` 和 `python -m skill_manager.desktop` 均可启动桌面应用。

```powershell
python -m pip install -e . pytest ruff pyinstaller
python -m pytest -q
ruff check src tests scripts
skill-manager --self-check
skill-manager-team --self-check
python scripts/build_desktop.py
```

自检使用临时目录。构建脚本在 `dist/` 下生成 Windows 便携目录和 ZIP。

</details>

[产品定位](PRODUCT.md) · [代码结构与验证](docs/architecture.md) · [中断恢复](docs/desktop.md#中断后的检查) · [版本记录](https://github.com/Wickaninnish/skill-manager/releases)
