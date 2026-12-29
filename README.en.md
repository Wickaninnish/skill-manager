<h1 align="center"><img src="docs/images/logo.png" width="36" height="36" align="absmiddle" alt=""> Skill Manager</h1>

<p align="center">
  <strong>A Windows desktop app for managing AI agent skills (<code>SKILL.md</code>)</strong><br>
  Codex · Claude Code · OpenCode · Qoder
</p>

<p align="center">
  <a href="https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.0/SkillManager-2.2.0-UI-unified-windows-x64.zip"><strong>↓ Download for Windows x64 · v2.2.0</strong></a><br>
  <a href="README.md">中文说明</a> · <a href="https://wickaninnish.github.io/skill-manager/en/">Website</a> · <a href="https://github.com/Wickaninnish/skill-manager/releases/tag/v2.2.0">Release notes</a> · <a href="docs/desktop.md">User manual (中文)</a>
</p>

Skill Manager groups skills by name across your personal and project folders. Compare copies, find missing files and sync the ones you choose. For Codex, you can also check which copy a project enables and look for evidence that a task read its instructions or ran a script.

![Two copies of data-analysis share a version number. The details panel shows a missing checklist and a copy that can supply it.](docs/images/library.png)

The desktop interface is in Chinese. This guide includes the labels to look for. Screenshots use demo data.

## Run the portable Windows app

1. Download the [Windows x64 ZIP](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.0/SkillManager-2.2.0-UI-unified-windows-x64.zip) and extract it into a new folder. The portable app includes its own Python runtime. Before upgrading, exit the running app from the system tray and back up `%LOCALAPPDATA%\Skill Manager\library` if you use the default data folder.
2. Open the `SkillManager` folder and run **`SkillManager.exe`**. Keep `_internal`, `SkillManagerHook` and `SkillManagerTeam` alongside it.
3. Open **我的技能** (My skills) and press `Ctrl+K` to search. To include a project folder, choose **平台目录 → 扫描项目** (Platform directories → Scan project).

<details>
<summary>Verify the download in PowerShell</summary>

Run this command in the download folder and compare the output with the [published SHA-256 checksum](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.0/SkillManager-2.2.0-UI-unified-windows-x64.zip.sha256).

```powershell
Get-FileHash .\SkillManager-2.2.0-UI-unified-windows-x64.zip -Algorithm SHA256
```

</details>

## Which skill directories can I manage?

Skill Manager scans these folders when they exist. Here `~` means your Windows user folder. Project paths are relative to the project you scan.

| Tool | User folders | Project folder |
| --- | --- | --- |
| Codex | `~/.agents/skills`, `~/.codex/skills` | `.agents/skills` |
| Claude Code | `~/.claude/skills` | `.claude/skills` |
| OpenCode | `~/.config/opencode/skills` | `.opencode/skills` |
| Qoder | `~/.qoder/skills` | `.qoder/skills` |

You can add custom folders, inspect local skills in place, or import from a folder, ZIP, public GitHub repository or HTTPS Git URL. Preview the files and select the destinations before syncing. Project enablement checks, CLI launch profiles and task history are specific to Codex.

## Can I sync a Codex skill to Claude Code?

Yes. Select a writable skill in `~/.agents/skills`, click **同步** (Sync), and choose `~/.claude/skills` as the destination. Preview the files and confirm. Each sync copies the entire package, including scripts and references. If an unmanaged skill with the same name already exists at the destination, the app stops so you can compare the two copies.

## How do I resolve duplicate skills in Codex?

Two copies of `data-analysis` can both report version `2.3.1` and have identical `SKILL.md` files. In the example below, one copy is missing `references/checklist.md`. The packages differ, and the selected project has both enabled.

![The health check lists the missing file and the two enabled copies as separate findings.](docs/images/health.png)

In **技能体检** (Health check), select **比较来源** (Compare sources) and check both paths.

- **Keep a project variant.** In **我的技能**, choose **只用这份** (Use only this copy) to draft a launch profile. Review it in **CLI 启动方案**, select **核对并保存** (Verify and save), then **按方案启动 CLI** (Launch with profile). The profile applies only to the Codex CLI window started this way. Other copies stay on disk.
- **Restore a missing reference.** In **可批量补齐** (Batch repair), preview the source, destination and file. This requires a unique matching source with the same skill name and byte-identical `SKILL.md`. Confirm the repair, check **变更验证** (Verify changes), or use **操作历史** (Operation history) to undo it.

## How can I tell which skills Codex used?

The local Codex `skills/list` response shows what is enabled for the selected project. To investigate a past task, open **能力进化 → 读取历史** (Read history), then **技能表现** (Skill performance). Select the skill by its path and choose **核对任务** (Review tasks).

Look for a recorded instruction read or script execution. A mention in chat alone does not count. Gaps in the history can leave usage unknown.

![The demo shows four tasks that read code-review from one path, with three accepted and one marked for rework.](docs/images/performance.png)

## Try a team review

Open **团队技能 → 体验示例团队** to try a local demo with temporary data. You can inspect a proposed change, check test results and switch roles to review a release. For a real team, the [LAN deployment guide (中文)](docs/team.md) covers invitations, approvals and installation.

## What leaves my computer?

Routine file checks and Codex project checks run locally without a model API key. Online imports and update checks contact the source repository. Background learning, automatic reviews and team hosting are off by default.

For a manual model review, inspect the proposed prompt before sending it. Reviews use a local Codex CLI signed in with ChatGPT and can consume account quota. Joining a team does not automatically upload your skill library or conversation history.

## Run from source

From a Python 3.11–3.14 virtual environment on Windows, run these commands in the repository root.

```powershell
python -m pip install -e .
skill-manager
```

Use `skill-manager --team-demo` to try the team workflow or `skill-manager --help` to see other startup options.
