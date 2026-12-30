<h1 align="center"><img src="docs/images/logo.png" width="36" height="36" align="absmiddle" alt=""> Skill Manager</h1>

<p align="center">
  <strong>Manage AI skills from your own library to a shared team release</strong><br>
  Codex · Claude Code · OpenCode · Qoder
</p>

<p align="center">
  <a href="https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.1/SkillManager-2.2.1-windows-x64.zip"><strong>↓ Download for Windows x64 · v2.2.1</strong></a><br>
  <a href="README.md">中文说明</a> · <a href="https://wickaninnish.github.io/skill-manager/en/">Website</a> · <a href="https://github.com/Wickaninnish/skill-manager/releases/tag/v2.2.1">Release notes</a> · <a href="docs/desktop.md">User manual (中文)</a>
</p>

**Skill Manager** is a Windows desktop app for people who use `SKILL.md` packages across Codex, Claude Code, OpenCode and Qoder. Keep your skills together, choose the right copy for each project, learn from task feedback and share reviewed versions with your team.

| Core feature | What you can do |
| --- | --- |
| [Personal library](#personal-library) | Find, install and update skills across tools. Compare copies and sync the entire package, including scripts, templates and references. |
| [Project controls](#project-controls) | Check which sources a Codex project enables, fix conflicts, choose a launch profile and verify which copy a past task actually read. |
| [Skill improvement](#skill-improvement) | Turn repeated instructions and rework into project tips, recommendations or skill drafts. Preview changes and compare later outcomes before deciding whether to keep an edit. |
| [Team sharing](#team-sharing) | Submit a version for independent testing and approval. Members choose what to install. Admins can switch or withdraw releases and inspect the audit log. |

[Follow a Windows release skill through all four steps](https://wickaninnish.github.io/skill-manager/en/guides/skill-workflow/) · [Download and run](#run-the-portable-windows-app) · [Data and privacy](#what-leaves-my-computer)

The desktop interface is in Chinese. The examples below use demo data.

## Personal library

### Which skill directories can I manage?

Skill Manager scans these folders when they exist. Here `~` means your Windows user folder. Project paths are relative to the project you scan.

| Tool | User folders | Project folder |
| --- | --- | --- |
| Codex | `~/.agents/skills`, `~/.codex/skills` | `.agents/skills` |
| Claude Code | `~/.claude/skills` | `.claude/skills` |
| OpenCode | `~/.config/opencode/skills` | `.opencode/skills` |
| Qoder | `~/.qoder/skills` | `.qoder/skills` |

You can add custom folders, inspect local skills in place, or import from a folder, ZIP, public GitHub repository or HTTPS Git URL. Preview the files and select the destinations before syncing. Project enablement checks, CLI launch profiles and task history are specific to Codex.

![Two copies of data-analysis share a version number. The details panel shows a missing checklist and a copy that can supply it.](docs/images/library.png)

### Can I sync a Codex skill to Claude Code?

Yes. Select a writable skill in `~/.agents/skills`, click **同步** (Sync), and choose `~/.claude/skills` as the destination. Preview the files and confirm. Each sync copies the entire package, including scripts and references. If an unmanaged skill with the same name already exists at the destination, the app stops so you can compare the two copies.

## Project controls

Select a project and press `F5` to refresh the Codex inventory. Choose whether to inherit, enable or disable each source in a CLI launch profile. Only a new Codex CLI window launched with that profile uses these settings. Running sessions and global settings stay unchanged.

![The demo Codex CLI profile enables the Windows release skill, disables the general copy and inherits other settings.](docs/images/project.png)

### How do I resolve duplicate skills in Codex?

Two copies of `data-analysis` can both report version `2.3.1` and have identical `SKILL.md` files. In the example below, one copy is missing `references/checklist.md`. The packages differ, and the selected project has both enabled.

![The health check lists the missing file and the two enabled copies as separate findings.](docs/images/health.png)

In **技能体检** (Health check), select **比较来源** (Compare sources) and check both paths.

- **Keep a project variant.** In **我的技能**, choose **只用这份** (Use only this copy) to draft a launch profile. Review it in **CLI 启动方案**, select **核对并保存** (Verify and save), then **按方案启动 CLI** (Launch with profile). The profile applies only to the Codex CLI window started this way. Other copies stay on disk.
- **Restore a missing reference.** In **可批量补齐** (Batch repair), preview the source, destination and file. This requires a unique matching source with the same skill name and byte-identical `SKILL.md`. Confirm the repair, check **变更验证** (Verify changes), or use **操作历史** (Operation history) to undo it.

### How can I tell which skills Codex used?

The local Codex `skills/list` response shows what is enabled for the selected project. To investigate a past task, open **能力进化 → 读取历史** (Read history), then **技能表现** (Skill performance). Select the skill by its path and choose **核对任务** (Review tasks).

Look for a recorded instruction read or script execution. A mention in chat alone does not count. Gaps in the history can leave usage unknown.

![The demo shows four tasks that read code-review from one path, with three accepted and one marked for rework.](docs/images/performance.png)

## Skill improvement

### Four ways to reuse experience

| Pattern in the work | Proposal you can review |
| --- | --- |
| You keep asking to preview changes first. | **Project tip.** Save a project-specific instruction and try matching a new request. |
| Several accepted tasks used the same skill. | **Skill recommendation.** Suggest that enabled copy for similar tasks. |
| You write a weekly report repeatedly and find no suitable skill. | **New skill.** Edit the proposed steps, save a new `SKILL.md` locally or distribute it. |
| A skill keeps missing a step. | **Skill revision.** Append instructions or review a proposed paragraph replacement. |

Local analysis works without a model call. You can test and copy a saved tip or recommendation. An optional, trusted project hook can supply matching hints to later Codex tasks. Codex decides whether to use a skill.

### From rework to a skill change

A Windows build passes its tests, yet the extracted app still shows the old version. Two tasks came back for rework. The `release` skill only said to run tests and build the portable ZIP.

1. **Check the evidence.** Select the project and open 能力进化 → 读取历史 (Read history). Under 技能表现 (Skill performance), find the exact skill path. Mark the relevant tasks as accepted or needing rework and record why.
2. **Review a change.** Edit a draft locally or ask Codex to review the tasks. In the example, the proposed change adds a check to extract the ZIP into a fresh folder, run the app and stop delivery if the version is wrong. Inspect the cited tasks, the diff and the affected copies before you confirm.
3. **Check later results.** Read history again after the next delivery. Under 改进历史 → 验证效果 (Verify results), compare tasks against the old and new packages. The app needs at least three comparable, manually rated turns on each side to show a trend. You can roll back the edit.

![A demo review of the release skill shows the original paragraph, replacement, test cases and tasks behind the change.](docs/images/review.png)

The review uses a prepared example. [Walk through the example and see the comparison](https://wickaninnish.github.io/skill-manager/en/guides/skill-workflow/#improve).

## Team sharing

### Try a team review

Open **团队技能 → 体验示例团队** to try a local demo with temporary data. You can inspect a proposed change, check test results and switch roles to review a release. For a real team, the [LAN deployment guide (中文)](docs/team.md) covers invitations, approvals and installation.

Submit only the skill package you choose. Reviewers check differences, file and trigger rules, and any required manual tests. Submitters cannot sign off on their own version. Members preview and install an approved release. Administrators can switch the current version, withdraw a release or inspect audit records without overwriting members’ local copies.

![Reviewers can see failed checks and outstanding manual tests in the team demo.](docs/images/team-review.png)

## Run the portable Windows app

1. Download the [Windows x64 ZIP](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.1/SkillManager-2.2.1-windows-x64.zip) and extract it into a new folder. The portable app includes its own Python runtime. Before upgrading, exit the running app from the system tray and back up `%LOCALAPPDATA%\Skill Manager\library` if you use the default data folder.
2. Open the `SkillManager` folder and run **`SkillManager.exe`**. Keep `_internal`, `SkillManagerHook` and `SkillManagerTeam` alongside it.
3. Open **我的技能** (My skills) and press `Ctrl+K` to search. To include a project folder, choose **平台目录 → 扫描项目** (Platform directories → Scan project).

**Upgrading from a previous version.** If you enabled Codex project tips, remove the integration created by Skill Manager from the old installation before moving. Keep the project and learning data, reconnect in the new version and review each hook in Codex. Back up team data and update the desktop app and service together. [Read the upgrade notes](https://github.com/Wickaninnish/skill-manager/releases/tag/v2.2.1).

<details>
<summary>Verify the download in PowerShell</summary>

Run this command in the download folder and compare the output with the [published SHA-256 checksum](https://github.com/Wickaninnish/skill-manager/releases/download/v2.2.1/SkillManager-2.2.1-windows-x64.zip.sha256).

```powershell
Get-FileHash .\SkillManager-2.2.1-windows-x64.zip -Algorithm SHA256
```

</details>

## What leaves my computer?

Routine file checks and Codex project checks run locally without a model API key. Online imports and update checks contact the source repository. Background learning, automatic reviews and team hosting are off by default.

For a manual model review, inspect the proposed prompt before sending it. Reviews use a local Codex CLI signed in with ChatGPT and can consume account quota. If you separately enable automatic reviews, eligible task details and skill excerpts may be sent while idle. Applying edits still requires confirmation. Joining a team does not automatically upload your skill library or conversation history.

## Run from source

From a Python 3.11–3.14 virtual environment on Windows, run these commands in the repository root.

```powershell
python -m pip install -e .
skill-manager
```

Use `skill-manager --team-demo` to try the team workflow or `skill-manager --help` to see other startup options.
