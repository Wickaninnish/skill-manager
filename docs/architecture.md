# 桌面端代码结构与验证

[返回项目首页](../README.md) · [桌面使用说明](desktop.md)

## 入口与模块

| 模块 | 职责 |
| --- | --- |
| [desktop/app.py](../src/skill_manager/desktop/app.py) | 统一解析启动参数，创建 Qt 应用，选择数据目录，运行隔离自检 |
| [desktop/window.py](../src/skill_manager/desktop/window.py)、[dialogs.py](../src/skill_manager/desktop/dialogs.py) | 展示技能清单和多来源详情，收集用户的目标选择与确认 |
| [desktop/insights.py](../src/skill_manager/desktop/insights.py) | 异步检查当前清单，按技能汇总最高优先级，提供单项证据、补齐文件和项目方案草稿入口 |
| [desktop/codex.py](../src/skill_manager/desktop/codex.py) | 通过短时本地进程查询所选项目的 Codex 技能清单 |
| [desktop/profiles.py](../src/skill_manager/desktop/profiles.py)、[library/projects.py](../src/skill_manager/library/projects.py) | 项目规则、两次清单比对、独立 CLI 启动及本地诊断记录 |
| [desktop/diagnosis.py](../src/skill_manager/desktop/diagnosis.py)、[library/diagnostics.py](../src/skill_manager/library/diagnostics.py) | 按物理来源生成文件、重复及冲突证据，模拟触发，进行报告对比 |
| [library/health.py](../src/skill_manager/library/health.py) | 统一首页与体检排序，按名称与证据类型归并待处理事项，解释影响与补齐条件 |
| [library/validation.py](../src/skill_manager/library/validation.py) | 复用原有安装、更新与恢复流程进行预览，预测影响、补齐缺失引用并验证实际结果 |
| [desktop/review.py](../src/skill_manager/desktop/review.py) | 用户审阅并确认后以临时只读模式调用 Codex 查看建议 |
| [desktop/evolution.py](../src/skill_manager/desktop/evolution.py)、[desktop/learner.py](../src/skill_manager/desktop/learner.py) | 任务验收、技能表现、建议审阅、改进历史及可取消的后台读取 |
| [desktop/retrospective.py](../src/skill_manager/desktop/retrospective.py)、[library/retrospective.py](../src/skill_manager/library/retrospective.py) | 选择可核实的任务、正文段落和反馈。显示实际发送范围，严格解析结构化结果，保留原段落以外的字节 |
| [library/codex_review.py](../src/skill_manager/library/codex_review.py)、[review_queue.py](../src/skill_manager/library/review_queue.py) | CLI 登录核查、空闲探测、只读运行、取消和按项目控制的自动复盘。SQLite 事务登记次数与当日材料指纹 |
| [library/codex_history.py](../src/skill_manager/library/codex_history.py)、[library/rollout.py](../src/skill_manager/library/rollout.py) | 通过本机 Codex 限定项目和会话范围，补充同一轮的使用证据 |
| [library/skill_commands.py](../src/skill_manager/library/skill_commands.py) | 解析本机终端命令的参数和转义文本，提取明确的读取与执行路径，排除短文件头检查 |
| [library/experience.py](../src/skill_manager/library/experience.py)、[library/learning.py](../src/skill_manager/library/learning.py) | 对任务摘要分组、生成建议、比较人工验收结果，在本机按项目保存学习记录 |
| [library/improvements.py](../src/skill_manager/library/improvements.py)、[context_hook.py](../src/skill_manager/context_hook.py) | 创建技能变更草案、检查项目 Hook 配置。独立提示程序仅依赖标准库 |
| [library/availability.py](../src/skill_manager/library/availability.py) | 按实际路径匹配启用状态，区分缓存，生成同名分组与来源信息 |
| [library/manager.py](../src/skill_manager/library/manager.py) | 发现与登记平台目录，维护分类与标签，编排安装、同步、更新、卸载和恢复 |
| [library/sources.py](../src/skill_manager/library/sources.py)、[packages.py](../src/skill_manager/library/packages.py) | 读取来源，校验技能包和 ZIP，解析元数据，计算整包摘要与差异 |
| [library/storage.py](../src/skill_manager/library/storage.py) | 保存 SQLite 状态、历史记录和按内容寻址的文件快照，检查并执行写入 |
| [desktop/team_setup.py](../src/skill_manager/desktop/team_setup.py)、[team_demo.py](../src/skill_manager/desktop/team_demo.py) | 本机创建、远程连接、首次令牌交接和独立临时演练 |
| [desktop/team_panel.py](../src/skill_manager/desktop/team_panel.py)、[team_admin.py](../src/skill_manager/desktop/team_admin.py)、[team_dialogs.py](../src/skill_manager/desktop/team_dialogs.py) | 根据服务返回的权限显示技能库、待审批、提交记录、成员及审计。维护评测用例和验收记录 |
| [desktop/team_transfer.py](../src/skill_manager/desktop/team_transfer.py)、[team_jobs.py](../src/skill_manager/desktop/team_jobs.py) | 后台读取已授权的包、只读展示差异、确认提交、安装前再次核对服务状态 |
| [desktop/team_lan.py](../src/skill_manager/desktop/team_lan.py)、[team/lan.py](../src/skill_manager/team/lan.py)、[team/lan_tls.py](../src/skill_manager/team/lan_tls.py) | 主机选择、显式启停、临时会话和本机备份。个人邀请携带端点、身份、凭据和证书，客户端在发送凭据前核对同一连接的证书 |
| [team/client.py](../src/skill_manager/team/client.py)、[protocol.py](../src/skill_manager/team/protocol.py)、[responses.py](../src/skill_manager/team/responses.py) | 仅在内存中持有登录令牌，统一验证本机和远程身份、操作和响应结构 |
| [team/server.py](../src/skill_manager/team/server.py)、[maintenance.py](../src/skill_manager/team/maintenance.py) | 独立 ASGI 服务、受限的版本化接口、仅本机可用的初始化、找回、备份和恢复 |
| [team/registry.py](../src/skill_manager/team/registry.py) | 团队成员及令牌摘要、不可覆盖的技能包、发布状态、评测记录、版本指针和操作审计 |
| [team/bundle.py](../src/skill_manager/team/bundle.py)、[integration.py](../src/skill_manager/team/integration.py) | 打包和独立解包、文件与内容边界、自动用例、人工验收项，团队发布版本接入个人库的变更预览与事务 |

## 关键约束

1. 已存在的技能按目录与相对路径识别。新安装的包按来源与子路径识别。名称仅用于分组，写入操作始终保留独立的来源标识。
2. 扫描保留已有目录。受保护的系统、插件或链接目录只供查看。分类、标签和收藏保存在本地索引。
3. Codex 可用性来自临时的 `skills/list` 快照。查询失败时清除本次无法核实的状态。仅在用户确认单次读取或开启所选项目的后台学习后读取历史。查询、规则诊断、模拟、变更验证和本地学习均不发起模型请求。使用模型需确认单次发送或显式开启项目自动复盘。
4. 更新或卸载前校验快照及目标内容。写入时先准备临时目录，检查数据库修订号，依次替换目标并记录历史。遇到异常会尝试回退，外部改动阻止回退时保留文件供检查。
5. 项目规则使用规范化项目路径作为键，调用时传入 `-c skills.config=[...]`，每项指向绝对的 SKILL.md 路径。保存和启动前对照两次清单，任一来源缺失、额外出现或实际启用状态与预期不符即停止。普通清单和方案清单分别保存历史，项目配置与信任文件不参与写入。
6. 诊断用来源路径或仓库标识跟踪同一份文件。问题标识绑定规则、来源和具体问题，忽略签名另包含内容指纹、启用状态与证据。变更对比按问题标识计算，避免一次文字修改让所有提示都变成新增。诊断存储保留摘要及证据片段。
7. `Draft` 复用技能库的变更规划逻辑，捕获待提交的状态和目录操作。确认前只创建本地对象快照。确认后使用原有事务提交，再与预览结果对比。Codex 异步读回前先记下文件核验结果，读回后更新同一条记录。
8. 开发测试使用临时目录与 Qt 离屏模式。手工验证可传入 `--data-dir <临时目录> --no-discovery --no-tray`，并只添加测试用目录。
9. 本机团队和独立服务复用同一注册库。服务只允许 17 种 POST 操作，不能通过网络创建团队、恢复管理员或操作备份。首个快照绑定团队与成员，后续按令牌重新鉴权。较重的压缩包处理在写事务外进行，提交事务内再次检查成员、基线、修订和规则。写入审计失败会回滚本次变更。
10. 团队版本号在每个技能内唯一，内容以完整目录指纹关联。当前版切换、评测规则和审批记录各有独立状态。重评不复用更早的人工结果，切换当前版本时须满足最新规则。服务不执行上传脚本或调用模型。
11. 安装来源按 `team://团队标识` 和技能目录标识区分。确认前核对文件、权限和远端版本，写入复用 `Draft`、本地备份与变更验证。远程发布与个人设备是两个事务，团队下架不会强制删除已分发的文件。

## 验证范围

### 2.2.0 个人复盘与验收

- `library/data_path.py` 仅在系统默认目录、当前 Windows 包、物理位置和文件身份相符时认可单个学习数据库的映射。不会整体重定向其他库。
- `library/codex_review.py` 在临时进程启动前核对登录与普通额度。手动并行仅免去本次空闲检查。自动授权、预算和取消仍由 `review_queue.py` 管理。常规收集通道没有额度查询权限。
- `library/review_log.py` 与队列在同一事务里保存结构化返回、材料指纹、来源和样本键。兼容旧版自动缓存，不持久化完整提示。读取时由当前项目和在册来源重新构造材料。打开草案和最终确认后重新核对，依据失效会阻止写入。
- `desktop/review_inbox.py` 展示复盘、引用和改动，按决策保存人工用例结果。`desktop/outcomes.py` 与 `library/experience.py` 共享同一组对照任务和未计入原因。真实任务评分、用例状态、文件操作分开保存。
- `Learning.anchor_change` 只记录本次已回读的安装位置，首次读取时还需同名同指纹，且没有后续写入或撤销。之后由历史扫描接手。撤回使用既有文件操作和验证流程。详见[本版验收](release-2.2.0.md)。

### 2.1.0 复盘与局域网协作

- [执行器](../tests/unit/test_codex_review.py)在临时进程中模拟 CLI，通过管道验证登录、取消、忙碌、超时和输出上限。[复盘与修订](../tests/unit/test_retrospective.py)检查材料、预算、证据变化、结构校验和恢复。
- [局域网服务](../tests/unit/test_lan_service.py)和[图形界面](../tests/unit/test_lan_gui.py)使用临时主机与真实回环 HTTPS。桌面自检还在解压环境中验证证书生成、邀请和登录。
- [本版验收](release-2.1.0.md)区分模拟回放和实际未覆盖的环境。

### 2.0.0 团队协作

- [版本与成员](../tests/unit/test_team_registry.py)、[响应校验](../tests/unit/test_team_responses.py)覆盖不同权限、并发操作、规则失效、人工验收与审计回滚。
- [网络与命令行](../tests/unit/test_team_transport.py)、[备份恢复](../tests/unit/test_team_maintenance.py)覆盖真实回环服务、交接故障、撤权和一致性副本。
- [技能包](../tests/unit/test_team_bundle.py)、[安装](../tests/unit/test_team_integration.py)覆盖文件与目录边界、个人改进、多个来源的保护及恢复。
- [团队面板](../tests/unit/test_team_panel.py)、[桌面传输](../tests/unit/test_team_transfer.py)覆盖角色界面、分页、登录和预览。模拟最终确认时下架、撤权、断连、取消和本机变化。
- [第四阶段验收](release-2.0.0.md)记录交付版本的独立复验。[部署说明](team.md)列明权限、运行方式和限制。

### 1.1.0 三阶段联动

- 库事务保存读取版本，核实预览对象、安装目标和同一目录的后续历史。普通异常回退完成前不释放写锁。交换前持久化待核对清单，强制退出后阻止覆盖涉及的位置，保留原件供核对。见[异常恢复用例](../tests/unit/test_library_recovery.py)。
- 项目清单在查询、预览、确认和回读时逐段核对项目归属。预览保存清单内容，防止同一对象被原地修改。核对卸载后的本地文件时不使用旧清单补回刚删除的来源，后续真实回读仍可发现异常。见[作用域回归](../tests/unit/test_governance_scope.py)。
- 历史重读用 `v3:` 独立进度，`retry-v3:` 记录上次未完成检查的顺序。不能完整读取的会话轮流补查，不以缺失证据覆盖已有完整记录。保留原任务 JSON 结构，用 `task_details` 绑定任务内容指纹和缓存用量。全库版本对照只保存路径和内容的摘要值。已用技能的来源路径仍可见。
- 同类任务的技能推荐仍依赖不同会话的人工反馈。长会话另行识别反复出现的明确约束与三类检查命令，使用固定的本机草案。任务按时间邻接，在读取反馈后重新连接纠正信号。对已排除任务，统计、建议和复盘材料均不再引用其纠正文本。
- 通过来源进入表现时，使用名称和物理路径集合筛选。建议、历史和表现可追溯至对应任务。新建技能的跟踪按当前已分发的仓库项定位，只有相应来源的使用证据才计入调整后样本。试匹配和独立提示程序共用匹配逻辑，后者不导入 Qt。
- [学习边界](../tests/unit/test_learning_boundaries.py)覆盖升级、补查、脱敏、排除和换源。[进化流程](../tests/unit/test_evolution_flows.py)覆盖窗口刷新、建议、分发、撤回和故障恢复。[证据质量](../tests/unit/test_experience_quality.py)覆盖命令、重复流程和评估口径。[整体验收](release-1.1.0.md)记录实机结果。

### 1.0.1 真实 Codex 桌面会话

- 只读连接有时把正在执行的轮次标成 `interrupted`，同时缺少结束时间。手动读取逐轮检查结束状态和时间。仍有活动或缺失结束记录时，不推进整段会话的读取进度。后台学习继续让行。
- 新版读取进度以 `v2:` 前缀保存，使旧版读过的会话也可以重新解析。任务身份保持不变，按会话和轮次更新识别结果，保留人工反馈与已有版本证据。
- 本机记录中的 `item_completed` 可提供 `CommandExecution` 的参数数组。按命令编号与接口记录合并，失败的宿主记录优先。没有补充日志时，直接解析接口返回的 PowerShell 命令。路径只用于比对，不执行其中的字符串。
- [真实验收](release-1.0.1.md)按轮次核对技能、实际来源与脚本证据。[回归测试](../tests/unit/test_evolution.py)使用合成数据重现长短会话组合，不需要个人历史。

### 1.0 能力进化

- `Learner` 只为当前项目调度读取，切换项目时取消。每个任务以独立标准输入输出连接本机 `codex app-server` 子进程。除握手外只允许 `thread/list`、`thread/turns/list` 和 `hooks/list`。读取失败保留已入库结果。全局超时和取消只作用于本次子进程。
- 会话清单限定当前账号和工作目录。部分客户端返回的历史轮次没有完整工具信息，允许从清单给出的日志路径补查同一项目、会话和轮次。对话中的路径只作为证据比对，不执行历史命令。具体上限见[使用说明](desktop.md#数据范围)。
- `learning.db` 将任务、观察记录和决策绑定到项目。读取进度和任务在同一事务中保存，通过修订号拒绝覆盖期间发生的停用或清除。用户反馈与摘要分开存放。技能使用指向物理来源，历史版本需经前后指纹核实。
- 本地规则从不同会话中归纳相似任务。草案由固定检查项、验证线索和人工选择构成。技能文件变更走既有预览和历史流程。已审阅的项目经验与技能推荐可供独立 Hook 匹配，移除配置时逐字节比较，保留手工更改。
- [第三阶段测试](../tests/unit/test_evolution.py)覆盖读取、项目隔离、证据、建议、验收、提示、清除和撤销。[交付验收](release-1.0.0.md)另记本机协议及打包程序的验证范围。

### 0.5 技能体检与修复验证

- 成对证据按来源标识固定顺序。体检视图将同名且同时启用的多组成对差异归入同一项，保留每条证据的标识、忽略签名和原始级别。相同目标的不同链接写法只检查一次。操作选中范围限于当前可见事项。
- `repair_many` 在最新扫描中核对原始缺失引用、目标指纹、候选来源和文件类型。同一目标目录的多个文件共用一个预览快照，所有目录共用一次提交和一次历史恢复。预览后再次核对来源与数量，写入时还会校验目标及快照。
- `verify_files` 只从最新清单中定位目标，比较文件 SHA-256、整包指纹和原问题标识。项目清单回读后重新读取磁盘并完成同一条记录。历史复验会保留原有结果，另记本次与所选记录的差异。
- [体检测试](../tests/unit/test_health.py)覆盖归并、排序、按范围批量处理、取消、预览后变化、第二个目录写入失败、离线验证、历史复验与导出。离屏自检还会在临时目录中补齐两份文件并恢复。

### 0.4 项目来源和启动方案

- `Snapshot` 保存宿主返回的目录、名称和启用状态。缺少名称时只接受可读的明确文件头名称，无法确认的名称会阻止唯一启用核验。`unregistered` 只生成只读的临时行，切换项目后丢弃，不写入目录注册表。项目内可检查的包和只具备清单信息的来源使用不同诊断依据。
- `Journal.plan()` 同时读取逐路径规则与唯一启用要求。后者按版本 ID 保存在 `exclusive_rules`，旧版规则行保持不变。保存时在同一事务中检查两者，并发修改会阻止提交。载入上一版会同时还原这两部分。
- `verify` 同时检查路径集合、规则与继承状态、要求唯一启用的同名路径集合和最终启用路径。保存、启动和方案诊断共用校验。普通清单与核实后的方案清单独立显示，刷新时丢弃旧方案结果。
- `Row.needs_sync` 只识别已选目标中出现的缺失、修改和检查异常。额外可写目录只用于可选分发筛选。

- [技能库测试](../tests/unit/test_library.py)覆盖安装、同步、更新、冲突保护、恢复及写入中断。
- [可用性测试](../tests/unit/test_availability.py)覆盖项目与路径匹配、插件缓存、同名分组和只读预览。
- [诊断测试](../tests/unit/test_diagnostics.py)覆盖重复、冲突、引用、修复回退、变更预览、忽略失效和项目隔离。
- [桌面测试](../tests/unit/test_desktop.py)覆盖启动参数、列表筛选、多来源选择、诊断交互、项目规则读回及桌面管理流程。
- [首页交互测试](../tests/unit/test_insights.py)覆盖首页计数、异步过期结果、来源筛选、忽略与恢复、文件补齐和方案核对。
- [打包脚本](../scripts/build_desktop.py)在 Windows x64 上核对打包的 Python 模块、桌面入口和独立提示程序与当前源码是否一致。生成组件版本说明，运行新程序离屏自检，检查本地数据文件、链接和目录差异。逐文件验证压缩包后写出 SHA-256 校验文件。[分发测试](../tests/unit/test_distribution.py)覆盖旧模块、私有数据和文件不一致的情况。
