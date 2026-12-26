# 桌面端代码结构与验证

[返回项目首页](../README.md) · [桌面使用说明](desktop.md)

## 入口与模块

| 模块 | 职责 |
| --- | --- |
| [desktop/app.py](../src/skill_manager/desktop/app.py) | 统一解析启动参数，创建 Qt 应用，选择数据目录，运行隔离自检 |
| [desktop/window.py](../src/skill_manager/desktop/window.py)、[dialogs.py](../src/skill_manager/desktop/dialogs.py) | 展示技能清单和多来源详情，收集用户的目标选择与确认 |
| [desktop/codex.py](../src/skill_manager/desktop/codex.py) | 通过短时本地进程查询所选项目的 Codex 技能清单 |
| [library/availability.py](../src/skill_manager/library/availability.py) | 按实际路径匹配启用状态，区分缓存，生成同名分组与来源信息 |
| [library/manager.py](../src/skill_manager/library/manager.py) | 发现与登记平台目录，维护分类与标签，编排安装、同步、更新、卸载和恢复 |
| [library/sources.py](../src/skill_manager/library/sources.py)、[packages.py](../src/skill_manager/library/packages.py) | 读取来源，校验技能包和 ZIP，解析元数据，计算整包摘要与差异 |
| [library/storage.py](../src/skill_manager/library/storage.py) | 保存 SQLite 状态、历史记录和按内容寻址的文件快照，检查并执行写入 |

## 关键约束

1. 已存在的技能按目录与相对路径识别。新安装的包按来源与子路径识别。名称仅用于分组，写入操作始终保留独立的来源标识。
2. 扫描保留已有目录。受保护的系统、插件或链接目录只供查看。分类、标签和收藏保存在本地索引。
3. Codex 可用性来自临时的 `skills/list` 快照。查询失败时清除本次无法核实的状态。程序不读取历史对话，也不发起模型请求。
4. 更新或卸载前校验快照及目标内容。写入时先准备临时目录，检查数据库修订号，依次替换目标并记录历史。遇到异常会尝试回退，外部改动阻止回退时保留文件供检查。
5. 开发测试使用临时目录与 Qt 离屏模式。手工验证可传入 `--data-dir <临时目录> --no-discovery --no-tray`，并只添加测试用目录。

## 验证范围

- [技能库测试](../tests/unit/test_library.py)覆盖安装、同步、更新、冲突保护、恢复及写入中断。
- [可用性测试](../tests/unit/test_availability.py)覆盖项目与路径匹配、插件缓存、同名分组和只读预览。
- [桌面测试](../tests/unit/test_desktop.py)覆盖启动参数、列表筛选、多来源选择和桌面管理流程。
- [打包脚本](../scripts/build_desktop.py)运行生成的可执行文件进行离屏自检。自检通过后生成便携压缩包。
