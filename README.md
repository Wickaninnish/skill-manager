<h1 align="center"><img src="docs/images/logo.png" width="36" height="36" align="absmiddle" alt=""> Skill Manager</h1>

<p align="center">
  <strong>AI 技能管理，从个人到团队</strong><br>
  <a href="README.en.md">English guide</a> · Codex · Claude Code · OpenCode · Qoder
</p>

<p align="center">
  <a href="https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.1/SkillManager-2.2.1-windows-x64.zip"><strong>↓ 下载 Windows x64 便携版 · v2.2.1</strong></a><br>
  <a href="https://wickaninnish.github.io/skill-manager/">项目官网</a>
  &nbsp; · &nbsp; <a href="https://github.com/Wickaninnish/skill-manager/releases/tag/v2.2.1">更新说明</a>
  &nbsp; · &nbsp; <a href="docs/desktop.md">使用手册</a>
  &nbsp; · &nbsp; <a href="docs/team.md">团队部署</a>
</p>

**Skill Manager** 是一款 Windows 桌面应用，帮你管理 Codex、Claude Code、OpenCode 和 Qoder 的 `SKILL.md` 技能包。你可以从整理自己的技能库开始，为不同项目选择合适的副本，再根据任务反馈改进技能，把验证过的版本交给团队复用。

| 核心功能 | 你可以用它做什么 |
| --- | --- |
| [个人管理](#个人管理) | 在一个技能库里搜索、安装和更新多个平台的技能，比较同名副本，连同脚本、模板和参考文件一起同步。 |
| [项目控制](#项目控制) | 查清当前 Codex 项目启用了哪些来源，排查冲突和缺失文件，按项目指定用哪一份，事后核对任务实际读过哪一份。 |
| [能力进化](#能力进化) | 从重复要求和返工中提炼项目经验、推荐已有技能，或新建和优化技能。审阅改动后再写入，用后续验收判断是否保留。 |
| [团队复用](#团队复用) | 把选定的版本提交给其他成员评测和审批。成员按需安装，管理员可切换当前版、下架和查看审计记录。 |

[跟着一个 Windows 交付技能走完四步](https://wickaninnish.github.io/skill-manager/guides/skill-workflow/) · [下载与启动](#下载与启动) · [数据与权限](#数据与权限)

## 个人管理

### 如何统一管理多个平台的 AI 技能

Skill Manager 可以扫描、比较和同步四个平台的 `SKILL.md` 技能包，也支持[自定义技能目录](docs/desktop.md#平台目录)。项目启用状态、CLI 启动方案和任务复盘目前仅支持 Codex。

| 想做什么 | 从哪里开始 |
| --- | --- |
| 找到分散在不同目录的技能 | 在「我的技能」按 `Ctrl+K` 搜索，组合筛选平台、来源和状态。双击同名技能可对照版本、位置和内容指纹。 |
| 把 Codex 技能同步到 Claude Code | 选中 `~/.agents/skills` 下的可写技能，点「同步」，勾选 `~/.claude/skills`，预览后确认。同步会复制整个技能包，包括脚本和参考文件。[了解同步与冲突处理](docs/desktop.md#从原地使用到集中管理) |
| 安装、更新或分发 | 从文件夹、ZIP、公开 GitHub 仓库或 HTTPS Git 仓库预览内容，选定要同步的目录。也可以只存入本地仓库。 |
| 验证或撤销变更 | 在「技能体检 → 变更验证」复查修复结果。在「操作历史」按名称或路径找回记录，核对影响范围后恢复。 |

![我的技能按名称归并不同目录中的副本，可以逐份核对来源、版本、启用状态和文件差异](docs/images/library.png)

## 项目控制

每次切换项目，先按 `F5` 刷新 Codex 清单。你可以保留项目定制版和个人通用版，在「CLI 启动方案」里对每个来源选择继承、启用或停用。核对并保存后，设置只影响按方案新开的 Codex CLI 窗口，已有会话和全局配置保持不变。

![演示项目的 Codex CLI 启动方案只启用 Windows 版 release，停用同名通用版，其余来源继承原设置。](docs/images/project.png)

### 如何排查同名技能冲突和缺失文件

**两份技能版本号相同，为什么还会冲突？** 图中的两份 `data-analysis` 都标为 `2.3.1`，其中一份缺少 `references/checklist.md`。Codex 的项目清单显示两份同时启用，技能体检因此提示「同名不同内容同时启用」。

点「比较来源」核对差异。要保留项目定制版，可点「只用这份」预览 Codex CLI 启动方案。若只是漏了文件，可在「可批量补齐」预览来源和目标，确认后再写入。[查看这个例子的检查和修复过程](docs/codex-skills.md)

![技能体检筛选已启用的技能，展示两个同名来源的冲突证据和比较入口](docs/images/health.png)

### 如何查看 Codex 技能使用记录

**「已启用」只说明当前项目可以使用这份技能。** 要查某次任务，选好项目，在「能力进化」点击「读取历史」，进入「技能表现」按路径查看读取指令或执行脚本的记录。仅在对话中提到技能名不会计入使用。图中有 4 轮演示任务读取了 `code-review`，其中 3 轮通过人工验收，1 轮需要返工。

点「核对任务」查看具体记录，或点「发起复盘」审阅改进建议。可以编辑草案、预览差异，再决定是否采用。之后在「改进历史」对照前后表现，必要时撤回。[查看项目学习与复盘说明](docs/desktop.md#能力进化)

![技能表现按来源汇总使用轮次和人工验收结果，右侧可以核对任务或发起复盘](docs/images/performance.png)

## 能力进化

### 从任务中提炼经验

在「改进建议」里，你可以按用途选择四种处理方式。

| 观察到的现象 | 采用后会得到什么 |
| --- | --- |
| 经常提醒“改配置前先预览” | **项目经验**。保存当前项目的做法，可以输入新任务试匹配。 |
| 某类任务多次验收通过，使用的都是同一个来源 | **技能推荐**。匹配到类似任务时，提示优先参考已核实的技能。 |
| 多次做相似的周报，没有找到合适的技能 | **新建技能**。编辑步骤，生成 `SKILL.md`，先存入本地仓库或选择一个位置分发。 |
| 已有技能多次漏掉同一步 | **优化技能**。对选中的来源追加指令或替换一段正文，保留修改依据和恢复入口。 |

本地分析可以独立使用。保存项目经验和技能推荐后，可先「试匹配」并复制。另行[接入并信任项目 Hook](docs/desktop.md#让后续-codex-任务收到提示)后，匹配的后续任务能收到提示。是否调用技能由 Codex 决定。

### 从一次返工到一次技能改进

例如，交付 Windows 便携包时，测试和构建都通过了，解压后打开却仍是旧版本。两次返工都提到了启动核验，而 `release` 技能只写了“运行测试，构建 Windows 便携包”。

1. **找到依据。** 选中项目，打开「能力进化 → 读取历史」。在「技能表现」按路径找到 `release`，核对使用记录，给任务标记「验收通过」或「需返工」，留下原因。
2. **审阅改动。** 可直接编辑草案，也可请 Codex 对照任务复盘。示例建议补上“解压到新目录，启动程序并核对版本号。版本不符时暂停交付”。点「引用任务」查证，再预览文件差异和受影响的副本。确认后才写入。
3. **验证和撤回。** 下次交付后，重新读取历史并登记实际结果。在「改进历史 → 验证效果」核对改前改后的同类任务。按版本和来源筛选，前后各有至少 3 轮可比的人工验收记录才显示趋势。必要时可以撤回改进。

![Codex 复盘演示，左侧列出四类建议，右侧对照技能原文、建议替换段落、验收用例和返工任务](docs/images/review.png)

截图使用 Windows 版 2.2.0 和演示数据。复盘内容为预设示例。[查看完整演练和前后验证画面](https://wickaninnish.github.io/skill-manager/guides/skill-workflow/#improve)

## 团队复用

### 团队评测与版本发布

**先试一轮审批。** 打开「团队技能 → 体验示例团队」，无需账号即可切换四种角色。图中「代码交接」有一项检查未通过，「交付检查」还需要人工验收。演练在临时目录中进行，关闭后清除。

正式团队可以在本机试用、局域网共享或部署独立服务。发布者选择要提交的技能包。团队检查文件、内容和触发条件，指定人工用例时由其他成员核对结果。提交人不能自行验收或批准。审批通过后成员预览并选择安装位置，管理员可切换当前版、下架和查看审计记录。切换团队当前版不会改写成员电脑上的技能。[组建团队与邀请成员](docs/team.md#在局域网组建团队)

![团队演练中的待审批列表，展示自动检查未通过与待人工验收两种状态](docs/images/team-review.png)

## 下载与启动

1. 下载 [Windows x64 便携包](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.1/SkillManager-2.2.1-windows-x64.zip)，完整解压到新目录。无需安装 Python。升级前请从托盘退出旧版并[备份本地数据](docs/desktop.md#资料与恢复)。
2. 打开 `SkillManager` 文件夹，双击 **`SkillManager.exe`**。保留同级的 `_internal`、`SkillManagerHook` 和 `SkillManagerTeam` 文件夹。
3. 在「我的技能」查看自动识别的技能，或点「平台目录 → 扫描项目」。要体验复盘，选择已有 Codex 工作记录的项目，在「能力进化」点击「读取历史」。要体验团队流程，可直接进入「团队技能 → 体验示例团队」。

**从旧版升级。** 如果已接入 Codex 项目提示，更换路径前请用旧版移除由本工具创建的接入。保留原项目和学习库，用新版重新接入并在 Codex 里逐项审阅。团队用户请先备份并配套升级桌面端和服务端。[查看 2.2.1 更新与迁移说明](docs/release-2.2.1.md)

<details>
<summary>核对下载文件的 SHA-256</summary>

在下载目录打开 PowerShell，运行下方命令，将结果与 [SHA-256 校验文件](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.1/SkillManager-2.2.1-windows-x64.zip.sha256) 中的摘要对照。

```powershell
Get-FileHash .\SkillManager-2.2.1-windows-x64.zip -Algorithm SHA256
```

</details>

## 数据与权限

- **常规体检和项目核对**在本机运行，无需模型 API Key。后台学习和自动复盘默认关闭，按项目分别开启。
- **本地学习**读取已结束的任务，按本机规则提建议。**模型复盘**需要已登录 ChatGPT 的本机 Codex CLI，可能消耗账户额度。手动发送前可以预览材料。另行开启自动复盘后，符合条件的任务材料和技能正文节选可在空闲时发送，生成的草案仍需审阅和确认。[复盘设置与发送范围](docs/desktop.md#让-codex-分析一项改进)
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
