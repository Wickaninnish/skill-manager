# Skill Manager

在一个 Windows 桌面窗口里管理多个 Agent 的 `SKILL.md` 技能。支持 Codex、Claude Code、OpenCode、Qoder 和自定义目录。技能库与操作历史保存在本机，无需模型 API Key。

## 启动

**Windows 便携版**　完整解压后双击 `SkillManager.exe`，保留同级 `_internal` 目录。需要自行构建时见下文。

**从源码运行**　在 Python 3.11–3.14 的虚拟环境中，进入项目根目录执行以下命令。

```powershell
python -m pip install -e .
skill-manager
```

`skill-manager desktop`、`skill-manager-desktop`、`python -m skill_manager` 和 `python -m skill_manager.desktop` 均可启动同一桌面应用。运行 `skill-manager --help` 查看选项。

## 使用

- **我的技能**默认展示个人目录与本地仓库。首次扫描保留原文件，可按分类、标签、星标或来源筛选。
- **同名多份**按名称合并展示。双击一行，对照各份来源、版本、内容指纹和文件位置。涉及同步或卸载时先选定具体来源。
- **已启用**按所选项目的 Codex 本地清单核对。插件缓存单独展示，无法确认的来源标为“未核实”。启用状态只说明当前可用性。
- **安装与更新**支持文件夹、ZIP、公开 GitHub 或 HTTPS Git 仓库。可先预览差异，再手动同步至目标目录。操作历史支持撤销与恢复。

具体操作、数据位置与备份方法见[桌面使用说明](docs/desktop.md)。开发者可参考[代码结构与验证](docs/architecture.md)。

## 测试与打包

在已安装项目的虚拟环境中运行以下命令。自检使用临时目录，不接触个人技能库。

```powershell
python -m pip install pytest ruff pyinstaller
python -m pytest -q
ruff check src tests scripts
skill-manager --self-check
python scripts/build_desktop.py
```

构建脚本在 Windows 下生成 `dist/SkillManager-<版本>/SkillManager/` 和对应的 ZIP。Git 仓库只保存源码、测试、文档及打包脚本。
