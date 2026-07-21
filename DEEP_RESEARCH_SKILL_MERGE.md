# Deep Research：Skill 合并机制合理性审计

> Generated 2026-07-21 | Depth: deep | Sources: 43 个外部来源 + 13 组仓库一手证据

## TL;DR

本项目把 Skill 合并分为“保留高绩效版本、特殊化、组合”三类，这个概念框架基本合理；但当前实现把文本相似度直接解释成替代或组合关系，且默认调用链没有稳定身份、可靠的高绩效判定、事务持久化、幂等保证和行为回归门禁。结论是：**作为候选发现与人工预览原型，它有价值；作为默认开启的自动合并器，目前不合理，应立即关闭自动提交，只保留扫描和建议。**

推荐方向不是继续增强字符串拼接，而是保留不可变原 Skill，以稳定 ID、版本、digest 和 provenance 管理身份，用显式关系图描述 duplicate、supersedes、variant_of、complements 和 conflicts_with；真正的组合由 composition manifest 记录成员、顺序、权限、冲突决议和评测结果，仅在导出到具体宿主时物化。

## Executive Summary

本次审计覆盖发现、格式识别、规范化、注册、相似度检测、LLM 终裁、三种合并执行策略、版本历史、持久化、CLI/GUI/daemon 调用链和测试。外部基线包括 Codex、Claude Code、Agent Skills、GitHub Copilot、Cursor，以及 Git/Kubernetes/RFC 的结构化合并机制、npm/VS Code/SLSA/SPDX 的身份与来源治理、NIST/OWASP 的安全实践和 LLM judge/prompt optimization 的评测研究。

审计结论分成两层。第一层是方向：CanonicalSkill 统一模型、分阶段候选筛选、软废弃、预览、版本快照和可选 LLM 辅助，都是值得保留的基础；“重复、变体、组合”也确实是三个不同问题。第二层是实现：当前代码没有把这三类问题转化成各自可验证的前置条件与不变量。一个总分超过阈值便被解释为 full、partial 或 complementary；所谓行为等价仍是静态字段 Jaccard；默认 daemon 未注入 scorer，却会自动执行名为 keep_high_performer 的策略；specialize 反而扩大双方触发范围；composite 直接拼接 instructions、并集 triggers、串联 examples，并丢失 resources。

更严重的是状态闭环没有成立。CLI 和 daemon 执行后不持久化；GUI 虽尝试持久化，但忽略失败，而 composite 没有适配器所以必然失败。平台 serializer 不保存内部 _sm_deprecated、_sm_superseded_by 和 _sm_version；进程重启后软废弃与版本状态会消失。merge-pair 又依赖不会生成 suggestions 的 find_similar，因此目前实际上无法完成指定两项合并。README 中“自动保留高分、不可变历史、随时回滚、结果落盘”的承诺与默认调用链不一致。[C2][C4][C8][C9][C10][C11][C13]

外部生态并不支持“把同名 Skill 自动揉成一个文件”作为默认模型。Codex 明确不合并同名 Skill，Claude 使用作用域优先级和插件命名空间，Agent Skills 规范关注包结构与渐进加载，Copilot 也要求避免冲突并保持指令短小。[1][3][5][6] 结构化合并的成熟做法则强调共同基线、字段所有权、显式冲突、操作顺序和来源；身份与发布系统强调稳定命名空间、版本、依赖、弃用和 provenance。[13][14][15][16][34][35][37][38][39]

因此建议分三阶段改造。P0 先把自动合并默认关闭，修通 merge-pair、注入 scorer、过滤 deprecated、让所有写入失败可见，并把内部状态放入独立 sidecar 或事务状态库。P1 将合并改成“关系与 manifest”，分别定义 deduplicate、specialize 和 compose 的前置条件、字段规则和回滚语义。P2 建立离线任务集、多提示行为回归、安全检查和 canary 发布。完成 P0 前，不应把任何非字节级完全相同的 Skill 自动废弃。

## 1. Status Quo：当前实现与数据流 [Confidence: High]

### 1.1 当前管线

当前主流程可以概括为：

~~~text
发现文件
  → 平台适配器解析
  → CanonicalSkill
  → Registry（同 ID 覆盖）
  → TF-IDF 粗筛
  → Semantic + 静态“行为”等价
  → 总分阈值分类
  → keep / specialize / composite 建议
  → MergeEngine 改内存对象
  → 调用方选择性持久化
~~~

CanonicalSkill 至少为 name、description、triggers、instructions、examples、resources、source_format、source_path 和 metadata 提供统一表示，这使跨平台比较成为可能。[C1] GUI discovery 还会计算用户可见语义的 content fingerprint，并能在导入前把同 ID、不同 fingerprint 的候选标成冲突。[C4] 这些是当前设计最有价值的部分：它已经具备建立可靠 catalog 的大部分原材料。

但身份层先天不足。YAML Skill 的 ID 只由 format 与 name 生成；没有显式平台线索时，通用 SKILL.md 固定按 codex、qoder、claude 顺序归类。Registry 对同 ID 的新对象直接覆盖旧对象。[C2][C3] 于是两个来自不同发布者、不同目录、同名的 Codex Skill，会在进入相似度检测前就竞争同一个身份。GUI discovery 能预警部分冲突，但 CLI import 和 Registry 本身仍允许覆盖，且原始来源并非 ID 的组成部分。

这与外部系统存在明显差异。Codex 官方文档明确说同名 Skill 不会被内容合并，两者都可能出现在 selector；Claude 则通过 enterprise、personal、project、bundled 的覆盖顺序和 plugin-name:skill-name 命名空间解决身份冲突。[1][3][4] VS Code 使用 publisher.name，npm 把 name 与 version 视为发布标识。[34][35] 因此，本项目的 platform:name 适合展示，不足以承担全局逻辑身份。

### 1.2 候选检测

SimilarityDetector 使用 TF-IDF、semantic 和 behavioral 三部分加权，总权重为 0.35、0.40、0.25，再用大于 0.9、0.7、0.5 的阈值映射 full、partial、complementary。[C5] 分阶段架构合理：廉价候选生成与较昂贵精排分离，能避免所有 Skill 都进入 LLM 判断。

问题在于“分数意义”被过度解释。BehavioralEquivalence 并没有执行 Skill，也没有跑任务；它比较 triggers、example inputs 和 resources 的 Jaccard。双方都没有 examples 或 resources 时，各自得到 0.5 的中性分；用于文本相似度的 instructions 又只取前 500 字符。[C6] 这最多说明“结构化字段看起来接近”，不能证明两个 Skill 在相同输入上产生等价结果，也不能证明一个是另一个的子集，或者二者互补。

LLM 终裁只处理灰区，这是成本意识较好的设计；调用失败返回 uncertain，也避免网络故障直接促成合并。但 detector 在收到 duplicate verdict 后不使用 confidence 门槛，低置信 duplicate 仍可被抬升为 full；随后默认自动路径可能执行 keep。[C5] IHEval 的 3,538 个样例显示，受测模型在冲突指令上均显著退化，最强开源模型解决冲突的准确率也约为 48%。[17] 这说明 LLM 可以生成解释或补充证据，却不应单独决定破坏性状态变化。

### 1.3 三种策略的实际语义

keep_high_performer 会归档双方，然后给低分对象写 _sm_deprecated 和 _sm_superseded_by，并 bump keeper 版本。[C7] “软废弃而不是删除”的方向正确，也符合 npm 建议优先 deprecate 而非 unpublish 的生命周期经验。[37] 然而默认 detector 与 merger 都没有注入 ScoringEngine，因此 keeper 通常只是候选对里的 A；名称中的 high_performer 与真实执行不一致。[C5][C9][C10]

specialize 会互相写 _sm_specialized_from，然后把 B 独有的 trigger 添加给 A，把 A 独有的 trigger 添加给 B。[C7] 这不是特殊化，而是让二者覆盖面进一步趋同。真正的特殊化需要缩窄或明确区分路由条件，例如 parent 处理通用任务、variant 只在 framework=FastAPI 或 file_glob=*.sql 时激活；当前实现没有 discriminator、优先级或互斥约束。

composite 以有序的 A:B 字符串生成 hash ID，拼接两段 instructions，并集 triggers，串联 examples，但不复制 resources。[C7] 这会带来四类问题：输入顺序改变身份；相同 trigger 的字符串去重不等于语义消歧；examples 失去来源与适用条件；脚本、参考资料和 assets 被丢失。source_format 被写成 composite，而 AdapterRegistry 不含 composite serializer，因此 GUI 持久化也会失败。[C4][C11]

### 1.4 版本、持久化和入口

VersionManager 的 JSONL 快照是追加写的，能够保留 pre-change CanonicalSkill，这是积极基础。[C8] 但“历史”和“活跃状态”没有统一事务：archive 记录的是变更前对象，rollback 返回一个旧对象；是否重新注册、是否写文件由调用者决定。CLI 的 version-rollback 只 add 到内存 registry，没有持久化。[C8][C10]

daemon 默认 auto_merge=true，扫描后对 full 类型执行 execute_all，却不持久化结果；CLI 的 merge-preview 和 merge-pair 也不持久化。[C9][C10] GUI 是唯一尝试持久化受影响 ID 的入口，但 helper 丢弃 persist_skill 的布尔返回值；而 persist_skill 本身捕获所有异常并返回 False。[C4][C11] 更进一步，YAML 和 ChatGPT serializer 都不会把顶层 metadata 中的 _sm_deprecated、_sm_superseded_by、_sm_specialized_from 和 _sm_version写回平台文件。[C2] 即便文件写成功，reload 也无法恢复合并状态。

还有一个直接功能缺陷：merge-pair 调用 find_similar，然后从 report.suggestions 找目标建议；find_similar 只返回 pairs，不调用 _generate_suggestions，因此 suggestions 永远为空。[C5][C10] 这使 README 推荐的指定两项合并命令在当前调用链上不可用。[C13]

## 2. Emerging Trends：外部实现与最佳实践 [Confidence: High]

### 2.1 Skill 生态倾向“独立包 + 运行时选择”

Codex、Claude、Agent Skills、Copilot 的共同趋势是把 Skill 或 instruction 作为独立、可发现、按需加载的单元，而不是把相似内容预先永久压成一个长 prompt。[1][2][3][4][5][6][7] Agent Skills 规范强调 metadata、完整 instructions、resources 的渐进加载；它并未规定跨来源的通用冲突合并算法，因此 precedence 和 conflict resolution 仍是宿主责任。[5]

这并不意味着“永远不能组合”。Claude plugin、VS Code extensionPack 和 npm dependencies 都证明组合是常见需求；区别在于组合通常由 manifest 表达，成员仍有自己的身份、版本与生命周期。[4][34][35] 对 Skill 来说，当成员有独立作者、许可证、资源、权限、更新节奏，或可能被单独禁用时，manifest 比物化拼接更稳妥。只有当团队明确把结果当作不可拆分的新产品，并完成人工语义重写、重新版本化和全套评测时，单文件物化才合理。

### 2.2 合并从“文本”转向“结构和所有权”

Git 的 three-way merge 使用 base、current、other 区分双方相对共同基线的变化，双方修改同一区域时产生显式冲突。[13] Kubernetes Server-Side Apply 记录 field manager 和 managedFields；字段冲突默认失败，force 可以强制取得冲突字段的独占所有权，但并不是唯一的协调转移方式。[14] RFC 7396 定义轻量对象 merge patch，却明确不能只 patch 数组的一部分；RFC 6902 则用有序 add、remove、replace、move、copy、test 表达更精确的变更。[15][16]

这些机制的共同点不是某个具体算法，而是**语义先于合并**：系统知道字段类型、变更来源、基线和冲突。Skill 也需要同样区分。triggers 是路由条件，instructions 是有 authority 与顺序的规则，examples 更像评测/演示数据，resources 是带路径和权限的依赖，metadata 还可能包含宿主专有字段。把所有字段统一处理成“集合并集或字符串拼接”会掩盖真正冲突。

### 2.3 身份、弃用和 provenance 成为一等信息

VS Code manifest 用 publisher.name、version、engines 和 dependencies 表达扩展身份与兼容关系；npm 用 name、version、dependencies、overrides 和 deprecation 管理发布生命周期。[34][35][36][37] SLSA provenance v1.1 页面现已标为 retired，但其核心思想仍清晰：记录制品在何处、何时、如何由哪些输入生成。[38] 将这个思想迁移到 Skill 是本报告的工程推断，不意味着本地项目必须实施完整 SLSA attestation。

SPDX Relationship 把 contains、dependsOn、generatedFrom 等关系作为一等对象。[39] 对本项目更合适的模型是：原 Skill 不变，catalog 记录 active、deprecated、superseded；关系图记录 duplicate_of、variant_of、complements、conflicts_with；composition manifest 记录 generated_from。这样可以回答“谁覆盖谁、为什么、依据什么版本、能否独立回滚”，而不仅是“最后拼出来什么文本”。

### 2.4 安全边界正在前移

Skill 不只是提示文本，它可能携带脚本、资源、工具调用建议和权限要求。NIST GenAI Profile 把第三方组件、供应链和持续监控纳入生命周期治理；OWASP 的 MCP 指南强调工具描述投毒、跨服务器 shadowing、最小权限、hash pinning、结构化输入输出和审计。[21][22][23][24] 这些资料针对的对象不完全等于 SKILL.md，但信任边界高度相似。

2026 年一项预印本在两个 marketplace 收集 42,447 个 Skill，并对其中 31,132 个可分析样本报告 26.1% 至少出现一种漏洞迹象；这个数字来自研究检测框架，不能泛化成所有公开 Skill 的确定发生率。[11] 另一项 Skill-Inject 预印本也表明 Skill 文件可成为 prompt injection 载体。[12] 因此，合并器至少应保留来源和 digest，禁止隐式扩大权限，并把跨信任域组合作为高风险操作。

运行期 sandbox 是补充而非替代。Claude 的工程实践显示文件系统与网络隔离可以降低影响面，但也承认完整沙箱维护成本高、会限制需要网络或主机能力的工作流。[25][26] 合理做法是分级：纯文本、同来源、无工具权限的低风险组合可以自动生成 preview；含脚本、网络、写权限或不可信来源的组合必须人工批准，并在受限环境中做 canary。

## 3. Critical Assessment：合理性判断 [Confidence: High]

### 3.1 总体判断

如果“合理”指能否作为研究原型展示 Skill 去重、变体和组合，本实现是合理的起点；如果“合理”指能否默认自动修改真实 Skill catalog，答案是否定的。问题不在某一个阈值，而在于系统尚未建立从身份、证据、决策、提交到回滚的闭环。

| 维度 | 当前判断 | 说明 |
|---|---|---|
| 概念分类 | 基本合理 | duplicate、variant、composition 确实应分开 |
| 身份与来源 | 不合理 | platform:name 会碰撞，来源未进入稳定身份 |
| 候选发现 | 可用于人工筛选 | 分阶段设计好，但“行为”等价名不副实 |
| 策略判定 | 不合理 | 总相似度不能推出替代、子集或互补 |
| 合并执行 | 不合理 | specialize 和 composite 语义存在直接缺陷 |
| 持久化与回滚 | 不合理 | 内存、平台文件、JSONL 历史不构成事务 |
| 安全治理 | 不充分 | 无 trust、permission、digest 与资源隔离 |
| 测试与评测 | 不充分 | happy path 为主，无行为回归和故障注入 |

### 3.2 P0：在继续自动化前必须修复

**P0-1：关闭默认自动提交。** daemon 当前默认 auto_merge=true，但默认入口没有 scorer，keeper 不是基于绩效选出的。[C9] 在真实成功率、回归集和人工审批都缺失时，自动废弃不应开启。建议默认值改为 false；只有字节级或 canonical digest 完全一致、来源可信、无权限差异的重复项，才允许可配置的自动 alias。

**P0-2：建立唯一持久化契约。** MergeEngine 不应只改内存并把落盘责任交给多个调用方。一次提交必须原子更新 catalog 状态、artifact/manifest、关系图和审计事件；任一步失败都应回滚，并把 operation 标成 failed。至少应让 persist_skill 抛出结构化错误，CLI/GUI/daemon 统一处理，而不是静默返回 False。[C4][C9][C10][C11]

**P0-3：内部状态与平台文件分离。** _sm_* 字段不应依赖平台 serializer 是否允许未知 frontmatter。建立独立 catalog sidecar 或 SQLite 状态库，保存 stable_id、version、digest、origin、trust、status、relations 和 active revision；平台文件只作为导入/导出制品。[34][35][38][39] 这样 reload 才能恢复 soft deprecation 与谱系。

**P0-4：修复入口与默认依赖注入。** find_similar 应生成 suggestions，或 merge-pair 直接调用一个明确的 plan_pair API；SimilarityDetector 与 MergeEngine 的生产 factory 应注入同一个 ScoringEngine。提交前必须验证 keep/deprecate 仍指向输入 revision，避免预览后内容已变化的 TOCTOU 问题。

**P0-5：让 deprecated 退出默认扫描。** 软废弃对象可以保留可寻址，但不应继续进入普通 list_all、候选检测、自动优化和默认 selector；否则同一对可能在下一轮再次被建议和归档。[C3][C5][C7] 默认查询应只返回 active，审计和恢复入口显式 include_deprecated。

### 3.3 P1：纠正三种策略的语义

deduplicate 的前置条件应是“可替代”，而不是“文本高度相似”。强证据包括相同 canonical digest、相同任务契约、代表性任务集上无显著退化、权限与资源兼容。执行结果应是 active pointer 转移和 supersedes 关系，原 artifact 不变。选择 keeper 需要最小样本量、时间窗和不确定性；没有足够绩效数据时应进入 needs_review，而不是保留 A。

specialize 的前置条件是存在可表达的子集关系。系统必须生成 discriminator，例如 scope、file glob、framework、language、risk tier 或显式 invocation；parent 与 child 的触发条件要可解释、最好互斥或有明确 precedence。当前交换独有 triggers 的逻辑应删除，现有单元测试也要从“能看到对方 trigger”改成“差异被保留且路由不重叠”。[C7][C12]

compose 的前置条件是成员在任务流程上互补，且组合有明确顺序或数据依赖。默认产物应是 manifest，而不是新文本。只有 adapter-specific materializer 知道目标宿主能力后，才将 sections、references、scripts 和 tools 编译为可执行 Skill。直接拼接可保留为 simple_concat 实验策略，但必须限制在同信任域、无冲突、无资源、长度受控并通过回归测试的场景。

### 3.4 P1：幂等、冲突和版本不变量

当前 composite ID 对 A:B 顺序敏感，execute_all 的 pair 去重也依赖顺序；重复 keep 会再次归档和 bump 版本。[C7] 推荐为每次计划生成 operation_key：

~~~text
hash(
  strategy_version,
  ordered_or_canonical_component_revisions,
  field_policy,
  conflict_resolutions,
  target_host
)
~~~

同一 operation_key 再执行必须返回原结果。对明确有顺序的 composition，顺序是 manifest 内容的一部分；对声明无序的 duplicate set，成员先按 stable_id + revision 排序。不要笼统追求交换律：有 precedence 的 instructions 本来就非交换；重要的是顺序显式、可重建、可测试。

版本号也应绑定 artifact revision，而不是仅写在可丢失的 metadata。rollback 应创建一条新提交，将 active pointer 指向旧 revision，并记录 rolled_back_from；历史不可改写。这样回滚既保留事实，又能被再次回滚。

### 3.5 LLM 合并与 A/B 门禁的边界

LLM judge 存在位置偏差，且偏差随 judge、任务和候选差异变化。[27] Pairwise 也可能比 pointwise 更容易受无关特征影响；单一相关系数还会掩盖逐样本和人类不确定性。[28][29][30] 因此“交换 A/B 顺序是必要但不充分的缓解”是基于这些证据的工程推断。至少要双向评判、一致性检查、tie、固定盲测集、抽样人审和失败样例分析。

Wilson interval 比小样本 Wald interval 稳健，但它估计的是单个二项比例；同一任务上原版与候选是配对观测，不能仅以 candidate wins / rounds 的 Wilson 下界宣称显著更优。[32] 更合适的是按任务记录 paired outcome，使用 McNemar、paired bootstrap 或置换检验，并报告 effect size 与置信区间。当前 ABGate 把一次 LLM 返回的多轮理由当成多轮样本，独立性尤其可疑。[C12]

DSPy/MIPROv2 的价值在于根据 metric 和数据生成候选，而不是为候选自动背书。[19][31] SEE 也表明 instructions 与 demonstrations 应联合优化，而非分别或机械合并。[20] 优化集、验证集和最终回归集必须分离；judge prompt、合并算法或模型升级都应使旧缓存失效。

## 4. Recommended Architecture：目标方案 [Confidence: High]

### 4.1 五个核心对象

建议把当前“一个 CanonicalSkill + metadata”拆成五个职责清晰的对象：

1. **SkillArtifact**：不可变原件或规范化 revision，包含 stable_id、version、content_digest、origin、publisher、license、host compatibility、resources digest 和 permission declaration。
2. **SkillRelation**：有向关系，类型包括 duplicate_of、supersedes、variant_of、complements、conflicts_with、generated_from，带创建依据与置信度。
3. **ResolutionPolicy**：说明 scope precedence、用户覆盖、同名策略、冲突是否允许 force，属于宿主/工作区策略而非 Skill 内容。
4. **CompositionManifest**：引用成员的精确 revision，记录顺序、字段策略、冲突决议、目标宿主、生成器版本和评测快照。
5. **MergeOperation**：事务状态机，保存 planned、evaluated、committed、failed、rolled_back 及完整审计事件。

一个最小 manifest 可以是：

~~~yaml
kind: SkillComposition
apiVersion: skill-manager/v1alpha1
metadata:
  id: acme/release-pipeline
  version: 1.0.0
spec:
  targetHost: codex
  components:
    - ref: acme/test@2.1.0
      digest: sha256:...
      trust: verified
    - ref: acme/deploy@3.4.2
      digest: sha256:...
      trust: verified
  order: [acme/test@2.1.0, acme/deploy@3.4.2]
  fieldPolicy:
    instructions: sectioned
    triggers: explicitRoutes
    examples: keepProvenance
    resources: namespaceByComponent
    permissions: denyImplicitUnion
  conflictResolutions: []
  evaluationSnapshot: eval-2026-07-21-001
~~~

这个设计借鉴 manifest、dependency、provenance 和 relationship 的思想，[34][35][38][39] 但可以从本地 digest 和 JSON/SQLite 开始，不要求立即引入远程签名、复杂依赖 solver 或完整 SBOM。

### 4.2 字段级合并政策

| 字段 | 默认策略 | 原因 |
|---|---|---|
| stable_id / publisher | 禁止隐式合并 | 身份不能由文本推断 |
| version / digest | 保留每个成员 revision | 用于重建、升级、回滚 |
| description | 生成新摘要但保留来源 | 描述是发现信息，不是权威规则 |
| triggers | 显式 route/discriminator | 直接并集会扩大激活范围 |
| instructions | 分节 + authority + 顺序 | 拼接顺序会改变行为 [17][18] |
| examples | 带 component 标签保留 | 既是演示也可转成评测样例 |
| resources | 按成员命名空间引用 | 避免路径碰撞和丢失 |
| tools/permissions | 禁止隐式并集 | 防止能力链升级 [22][23][24] |
| 未知 metadata | preserve 或显式冲突 | 不能静默丢平台字段 |

RFC 7396 可作为“简单 object 字段”的轻量规则，但数组、ordered instructions 和权限不适用；更复杂变更应使用 RFC 6902 风格的显式操作。[15][16] 如果两个 manager 修改同一个权威字段，系统应像 Server-Side Apply 那样产生 conflict，允许经过审批的 force resolution，而不是悄悄选后者。[14]

### 4.3 计划、评测、提交

新的主流程应是：

~~~text
discover
  → resolve stable identity and provenance
  → generate candidates
  → classify evidence dimensions
  → create immutable merge plan
  → static validation
  → behavioral and security evaluation
  → human approval or low-risk policy
  → atomic commit
  → canary
  → promote or rollback
~~~

detector 只负责候选和证据，不直接决定 mutation。planner 根据关系类型和字段策略生成结构化 diff。evaluator 输出分任务结果、冲突、安全警告与置信区间。publisher 在锁内验证输入 revision 未变化，然后原子提交 artifact、manifest、catalog 和 audit log。Terraform validate 与隔离 test 的分层可作为轻量工程参照。[40][41]

### 4.4 分级自动化，避免过度设计

对个人本地仓库，完整 package manager 确实可能过重。最小可行版本只需四项：稳定 ID + digest；独立 catalog 状态文件；manifest 引用原件；原子写和可验证回滚。关系图可以先存普通 JSON，权限声明可以先是 none/read/write/network 四级，评测集可以先从每个 Skill 的 examples 和历史成功任务生成。

自动化分级如下：

- L0：仅扫描和展示相似证据，不写状态。
- L1：canonical digest 完全相同，自动建立 duplicate relation，但不删除原件。
- L2：高置信可替代，离线回归通过，人工批准后切 active pointer。
- L3：组合或跨信任域，必须 manifest、权限审查、多提示回归和 canary。
- L4：含脚本、写权限、网络或敏感数据，必须沙箱与显式审批。

这种分级保留了当前系统的轻量优势，同时把复杂度集中到真正高风险的操作。

## 5. Action Plan

### P0：先恢复可信状态闭环

- [ ] 将 SKILL_DAEMON_AUTO_MERGE 默认值改为 false；在 GUI/CLI 明确标注当前仅为实验性建议。
- [ ] 新增 plan_pair(skill_a, skill_b) 公共 API，修复 merge-pair 不生成 suggestion 的问题。
- [ ] 在生产 factory 中显式注入 ScoringEngine；无足够绩效样本时不允许 keep_high_performer 自动提交。
- [ ] 为 registry 增加 active/deprecated 默认过滤；所有检测、优化和普通列表默认只处理 active revision。
- [ ] 把 _sm_* 状态迁移到独立 catalog sidecar 或 SQLite；平台 serializer 只负责平台制品。
- [ ] 让 persist 失败抛出结构化异常；CLI、GUI、daemon 统一使用一个 transactional publisher。
- [ ] 为 keep 增加幂等 operation_key；重复执行返回原结果而不是再次 archive/bump。
- [ ] 修正文档，直到实现完成前删除“自动保留高分、随时回滚、全部落盘”的无条件表述。[C13]

### P1：把三种“合并”改成三个明确工作流

- [ ] Deduplicate：只建立 supersedes/duplicate relation 和 active pointer，不改写原 artifact。
- [ ] Specialize：引入 discriminator 与 route precedence；删除互相复制独有 triggers 的逻辑及错误测试。
- [ ] Compose：先生成 CompositionManifest；为 resources、examples、permissions 和未知 metadata 定义字段策略。
- [ ] 添加 composite materializer 或禁止导出；不得再把持久化失败当成功。
- [ ] 将 identity 改为 namespace/name + revision；导入同名不同来源时强制冲突或显式 precedence。
- [ ] 将 LLM verdict confidence、双向一致性、缓存模型/提示版本纳入 plan 证据。
- [ ] rollback 改为新提交，原子恢复 active pointer 与平台导出制品。

### P2：建立可量化评测与安全门禁

- [ ] 为每个高价值 Skill 建立 10–30 个版本化真实任务，覆盖成功、拒绝、边界和恶意输入。
- [ ] 同时比较原 Skill、候选 Skill、上一稳定版，并至少使用两种等价 prompt 表达。[42][43]
- [ ] 增加 schema、golden 和 property-based tests：确定性、幂等、字段不丢失、未知字段保留、顺序显式。
- [ ] 增加故障注入：写文件失败、catalog 失败、进程中断、重复请求、输入 revision 变化、rollback 失败。
- [ ] 增加 mutation tests，确保删除冲突检测、permission 检查或 resource 保留逻辑会导致测试失败。
- [ ] 对高风险组合执行静态注入扫描、权限差异检查、沙箱 canary 和人工审批。[21][22][24][25]
- [ ] 用 paired outcome 和 bootstrap/McNemar/置换检验评估候选，而不是只看单次 LLM judge 胜率。

### 建议验收标准

P0 完成应满足：进程重启后 active/deprecated/supersedes 状态完全一致；任一落盘步骤失败不产生部分提交；同一 operation 重试不增加版本；merge-pair 可生成可解释 plan；默认 daemon 不执行写操作。

P1 完成应满足：任一 composition 都可从 manifest 和固定 revision 完整重建；resources、permissions、examples 和未知 metadata 不丢失；成员升级必须生成新 plan；同名不同 publisher 不会覆盖；specialize 的路由范围可被自动测试。

P2 完成应满足：每次发布都有版本化 eval snapshot；关键任务无统计上和业务上不可接受的退化；高风险权限不被隐式扩大；canary 失败能自动回滚；抽样人审与 judge 的一致性被持续监控。

## 6. Open Questions & Caveats

第一，本次无法执行动态测试。当前 PowerShell 环境找不到 pytest、python 或 python3，因此测试结论来自代码与测试文件静态审计；不能宣称重复合并、持久化失败和 rollback 已在运行时复现。[C12] 不过相关调用链是直接可读的，尤其是 find_similar 不生成 suggestions、daemon/CLI 不 persist、composite 无 adapter、serializer 不写 _sm_*，属于高置信代码事实。

第二，缺少真实合并质量数据。仓库有约数十个受管 Skill，但没有一套标注过的 duplicate/variant/complementary ground truth，也没有合并前后任务成功率。当前阈值是否召回不足或误报过多无法定量回答。上线任何自动策略前，应先人工标注 100–300 对候选并绘制 precision/recall 与 calibration。

第三，自然语言 Skill 的“兼容版本”比 API 更模糊。SemVer 可借鉴，但 breaking change 需要项目自己的定义，例如触发范围扩大、权限增加、输出契约变化、依赖工具变化均可视为 major。[36] 不能只因文案修改就机械 bump major，也不能把所有改动都视为 patch。

第四，安全实证仍在快速演进。Skill marketplace 漏洞率和 Skill-Inject 均为 2026 年预印本，[11][12] 应作为风险信号而非确定基线。NIST、OWASP 和宿主 sandbox 文档提供更稳健的治理方向，但 MCP 与 Skill 也不是完全相同的执行模型。[21][22][25]

第五，反方观点值得保留：对于单用户、单来源、无脚本、无权限、最多几十个 Skill 的本地工具，完整 provenance attestation、依赖 solver、SBOM 和持续在线实验会过度设计。报告推荐的是渐进路径，不是复制 npm 或 Kubernetes。最小 P0 方案仍然可以只用 JSON sidecar、内容 digest、manifest、原子 replace 和小型回归集。

第六，外部宿主策略会变化。Codex、Claude、Copilot 和 Cursor 的发现及 precedence 规则必须在 adapter 层按版本维护；尤其 Cursor 的可核验证据主要来自社区讨论，置信度低于官方文档。[8][9]

## Methodology

本研究采用 deep 档位。Phase 1 将问题拆成当前实现、身份与生命周期、结构化合并、外部 Skill 系统、安全与供应链、LLM/DSPy 评测六个领域。Phase 2 运行一轮四路 Retrieval Agent：外部宿主系统、合并语义、供应链与评测、身份生命周期与测试；共收集 43 个去重后的外部来源，其中 38 个 Tier 1、3 个 Tier 2、2 个 Tier 3。趋势与工具来源优先使用近 18 个月资料；Git/RFC、统计和长上下文等基础资料标为 foundational 使用。

质量门在第一轮通过：每个领域至少有两个来源，整体超过 deep 模式 30 个来源目标，没有领域完全依赖低置信来源，并且每个领域都保留反方或成本视角，因此没有启动第二轮泛化检索。代码审计由主代理直接完成，覆盖 13 组仓库一手证据。

Phase 3.1 独立核验 10 个最高影响 claim-source 对。7 项为 SUPPORTED；3 项为 PARTIAL 并已修正：Kubernetes 不再表述为“只有 force 才能转移所有权”；26.1% 限定为预印本对两个 marketplace 中 31,132 个可分析样本的估计；position bias 的“换序必要但不充分”明确标为本报告推断。SLSA v1.1 的 retired 状态及 Skill 类比也已注明。

Phase 3.5 保留 Status Quo、Emerging Trends、Critical Assessment、Action Plan、Open Questions 的主结构，同时基于证据增加 Recommended Architecture，因为仅指出缺陷不足以回答用户要求的改进方案；结构变化小于 50%。Phase 4 红队审视发现三项主要限制：无法动态运行测试、没有标注候选集与生产结果、完整治理可能对小型本地工具过重。它们已进入 Open Questions，并通过分级自动化与最小 P0 方案处理。

既有 docs/deep-research 报告仅用于了解项目历史目标，没有作为本报告外部事实的替代来源。所有外部结论优先回到官方文档、规范或论文。报告语言为中文；检索覆盖英文与中文术语。

## Internal Repository Evidence

[C1] src/skill_manager/domain/canonical.py — CanonicalSkill 数据模型。

[C2] src/skill_manager/adapters/yaml_adapter.py；src/skill_manager/adapters/registry.py；src/skill_manager/adapters/chatgpt_adapter.py — ID、格式检测和序列化。

[C3] src/skill_manager/skill/registry.py — 同 ID 替换和默认列表。

[C4] src/skill_manager/skill/discovery.py；src/skill_manager/skill/persistence.py — fingerprint、冲突分类与 best-effort 持久化。

[C5] src/skill_manager/similarity/detector.py；src/skill_manager/similarity/llm_adjudicator.py — 阈值、建议和 LLM 终裁。

[C6] src/skill_manager/similarity/behavioral.py；src/skill_manager/similarity/text_processor.py — 静态字段相似度。

[C7] src/skill_manager/merge_optimize/merger.py — keep、specialize、composite 执行。

[C8] src/skill_manager/merge_optimize/versioner.py — JSONL 快照与 rollback。

[C9] src/skill_manager/scheduler.py — 自动扫描与合并调用链。

[C10] src/skill_manager/__main__.py — CLI merge 与 rollback 入口。

[C11] src/skill_manager/gui/services.py — GUI 持久化封装。

[C12] tests/unit/test_merge_optimize；tests/unit/test_similarity；pyproject.toml — 测试覆盖与运行环境。

[C13] README.md；docs/architecture.md — 对外能力与架构承诺。

## Bibliography

[1] OpenAI — Build skills — https://developers.openai.com/codex/skills — Accessed 2026-07-21 — Tier: 1.

[2] OpenAI — Skills Catalog for Codex — https://github.com/openai/skills — Accessed 2026-07-21 — Tier: 1.

[3] Anthropic — Extend Claude with skills — https://code.claude.com/docs/en/slash-commands — Accessed 2026-07-21 — Tier: 1.

[4] Anthropic — Create plugins — https://code.claude.com/docs/en/plugins — Accessed 2026-07-21 — Tier: 1.

[5] Agent Skills — Specification — https://agentskills.io/specification — Accessed 2026-07-21 — Tier: 1.

[6] GitHub — About customizing Copilot responses — https://docs.github.com/en/copilot/concepts/prompting/response-customization — Accessed 2026-07-21 — Tier: 1.

[7] GitHub — Adding custom instructions for Copilot CLI — https://docs.github.com/en/enterprise-cloud@latest/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions — Accessed 2026-07-21 — Tier: 1.

[8] Cursor Community — Rules Hierarchy in Cursor — https://forum.cursor.com/t/rules-hierarchy-in-cursor/108589 — 2025-06-24 — Accessed 2026-07-21 — Tier: 3.

[9] Cursor Community — Cursor command precedence — https://forum.cursor.com/t/cursor-command-precedence/146814 — 2025-12-18 — Accessed 2026-07-21 — Tier: 3.

[10] GitHub — Manage agent skills with GitHub CLI — https://github.blog/changelog/2026-04-16-manage-agent-skills-with-github-cli/ — 2026-04-16 — Accessed 2026-07-21 — Tier: 1.

[11] Agent Skills in the Wild authors — Agent Skills in the Wild: An Empirical Study of Security Vulnerabilities at Scale — https://arxiv.org/abs/2601.10338 — 2026-01-15 — Accessed 2026-07-21 — Tier: 1.

[12] Skill-Inject authors — Skill-Inject: Measuring Agent Vulnerability to Skill File Attacks — https://arxiv.org/abs/2602.20156 — 2026-02-23 — Accessed 2026-07-21 — Tier: 1.

[13] Git Project — git-merge-file: Run a three-way file merge — https://www.kernel.org/pub/software/scm/git/docs/git-merge-file.html — Accessed 2026-07-21 — Tier: 1 [foundational].

[14] Kubernetes Authors — Server-Side Apply — https://kubernetes.io/docs/reference/using-api/server-side-apply/ — Accessed 2026-07-21 — Tier: 1.

[15] Hoffman and Snell / IETF — RFC 7396: JSON Merge Patch — https://www.rfc-editor.org/rfc/rfc7396 — 2014-10 — Accessed 2026-07-21 — Tier: 1 [foundational].

[16] Bryan and Nottingham / IETF — RFC 6902: JSON Patch — https://www.rfc-editor.org/rfc/rfc6902 — 2013-04 — Accessed 2026-07-21 — Tier: 1 [foundational].

[17] Zhang et al. — IHEval: Evaluating Language Models on Following the Instruction Hierarchy — https://aclanthology.org/2025.naacl-long.425/ — 2025-04 — Accessed 2026-07-21 — Tier: 1.

[18] Liu et al. — Lost in the Middle: How Language Models Use Long Contexts — https://arxiv.org/abs/2307.03172 — 2023/2024 — Accessed 2026-07-21 — Tier: 1 [foundational].

[19] Opsahl-Ong et al. — Optimizing Instructions and Demonstrations for Multi-Stage Language Model Programs — https://aclanthology.org/2024.emnlp-main.525/ — 2024-11 — Accessed 2026-07-21 — Tier: 1.

[20] Cui et al. — SEE: Strategic Exploration and Exploitation for Cohesive In-Context Prompt Optimization — https://aclanthology.org/2025.acl-long.1431/ — 2025 — Accessed 2026-07-21 — Tier: 1.

[21] Autio et al. / NIST — Artificial Intelligence Risk Management Framework: Generative Artificial Intelligence Profile — https://doi.org/10.6028/NIST.AI.600-1 — 2024, updated 2026 — Accessed 2026-07-21 — Tier: 1 [foundational].

[22] OWASP Cheat Sheet Series — MCP Security Cheat Sheet — https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html — Accessed 2026-07-21 — Tier: 1.

[23] OWASP Foundation — MCP Tool Poisoning — https://owasp.org/www-community/attacks/MCP_Tool_Poisoning — Accessed 2026-07-21 — Tier: 2.

[24] OWASP GenAI Security Project — A Practical Guide for Securely Using Third-Party MCP Servers 1.0 — https://genai.owasp.org/resource/cheatsheet-a-practical-guide-for-securely-using-third-party-mcp-servers-1-0/ — 2025-11-04 — Accessed 2026-07-21 — Tier: 1.

[25] Dworken and Weller-Davies / Anthropic — Beyond permission prompts: making Claude Code more secure — https://www.anthropic.com/engineering/claude-code-sandboxing — 2025-10-20 — Accessed 2026-07-21 — Tier: 2.

[26] Anthropic — How we built Claude Code auto mode: a safer way to skip permissions — https://www.anthropic.com/engineering/claude-code-auto-mode — 2026-03-25 — Accessed 2026-07-21 — Tier: 2.

[27] Shi et al. — Judging the Judges: A Systematic Study of Position Bias in LLM-as-a-Judge — https://arxiv.org/abs/2406.07791 — 2024-06 — Accessed 2026-07-21 — Tier: 1 [foundational].

[28] Tripathi et al. — Pairwise or Pointwise? Evaluating Feedback Protocols for Bias in LLM-Based Evaluation — https://arxiv.org/abs/2504.14716 — 2025-04 — Accessed 2026-07-21 — Tier: 1.

[29] Gu et al. — A Survey on LLM-as-a-Judge — https://doi.org/10.48550/arXiv.2411.15594 — 2024, revised 2025 — Accessed 2026-07-21 — Tier: 1.

[30] ICLR 2025 authors — Beyond Correlation: The Impact of Human Uncertainty in Measuring Automatic Evaluation and LLM-as-a-Judge — https://openreview.net/forum?id=E8gYIrbP00 — 2025-01 — Accessed 2026-07-21 — Tier: 1.

[31] StanfordNLP / DSPy — Optimizers documentation — https://github.com/stanfordnlp/dspy/blob/main/docs/docs/learn/optimization/optimizers.md — Accessed 2026-07-21 — Tier: 1.

[32] Brown, Cai and DasGupta — Interval Estimation for a Binomial Proportion — https://doi.org/10.1214/ss/1009213286 — 2001 — Accessed 2026-07-21 — Tier: 1 [foundational].

[33] Sandan et al. — Knockout LLM Assessment — https://aclanthology.org/2025.gem-1.10/ — 2025 — Accessed 2026-07-21 — Tier: 1.

[34] Microsoft — Extension Manifest, Visual Studio Code Extension API — https://code.visualstudio.com/api/references/extension-manifest — updated 2026-07-15 — Accessed 2026-07-21 — Tier: 1.

[35] npm Docs — package.json — https://docs.npmjs.com/files/package.json/ — Accessed 2026-07-21 — Tier: 1.

[36] npm Docs — About semantic versioning — https://docs.npmjs.com/about-semantic-versioning — updated 2026-01-14 — Accessed 2026-07-21 — Tier: 1.

[37] npm Docs — Deprecating and undeprecating packages or package versions — https://docs.npmjs.com/deprecating-and-undeprecating-packages-or-package-versions/ — 2024-06 — Accessed 2026-07-21 — Tier: 1 [foundational].

[38] OpenSSF SLSA Community — SLSA Provenance v1.1 — https://slsa.dev/spec/v1.1/provenance — 2024, retired version — Accessed 2026-07-21 — Tier: 1 [foundational].

[39] SPDX Project / Linux Foundation — SPDX Specification 3.0.1: Relationship — https://spdx.github.io/spdx-spec/v3.0.1/model/Core/Classes/Relationship/ — 2024 — Accessed 2026-07-21 — Tier: 1 [foundational].

[40] HashiCorp — terraform validate command reference — https://developer.hashicorp.com/terraform/cli/commands/validate — Accessed 2026-07-21 — Tier: 1.

[41] HashiCorp — terraform test command reference — https://developer.hashicorp.com/terraform/cli/commands/test — Accessed 2026-07-21 — Tier: 1.

[42] Mizrahi et al. — State of What Art? A Call for Multi-Prompt LLM Evaluation — https://aclanthology.org/2024.tacl-1.52/ — 2024 — Accessed 2026-07-21 — Tier: 1.

[43] Zhu et al. — PromptBench: A Unified Library for Evaluation of Large Language Models — https://www.jmlr.org/papers/v25/24-0023.html — 2024 — Accessed 2026-07-21 — Tier: 1.

## Source Extracts

### [1] OpenAI — Build skills

- **Summary:** Codex 从多个 scope 发现 Skill；同名 Skill 不做内容合并，可以同时出现在 selector。完整内容按需加载。
- **Key quote:** “Codex doesn’t merge them; both can appear.”
- **Source type:** official documentation
- **Credibility tier:** 1

### [2] OpenAI — Skills Catalog for Codex

- **Summary:** 官方目录把 Skill 定义为包含 instructions、scripts 和 resources 的文件夹，说明 Skill 的边界不只是 prompt 文本。
- **Key quote:** “folders of instructions, scripts, and resources”
- **Source type:** official repository
- **Credibility tier:** 1

### [3] Anthropic — Extend Claude with skills

- **Summary:** Claude Code 为同名 Skill 定义 enterprise、personal、project、bundled 的覆盖关系，并把旧 command 与 Skill 的冲突纳入规则。
- **Key quote:** “enterprise overrides personal, and personal overrides project”
- **Source type:** official documentation
- **Credibility tier:** 1

### [4] Anthropic — Create plugins

- **Summary:** Plugin manifest 提供版本和分发边界；plugin-name:skill-name 命名空间避免不同插件的同名冲突。
- **Key quote:** “namespacing prevents conflicts between plugins”
- **Source type:** official documentation
- **Credibility tier:** 1

### [5] Agent Skills — Specification

- **Summary:** 规范要求 name 与目录一致，并采用 metadata、完整 instructions、resources 的渐进加载；未定义通用跨来源合并算法。
- **Key quote:** “Agents load skills progressively”
- **Source type:** open specification
- **Credibility tier:** 1

### [6] GitHub — Customizing Copilot responses

- **Summary:** Copilot 某些产品面定义 personal、repository、organization 及 path-specific 层级，同时明确要求避免冲突、保持指令短小。
- **Key quote:** “avoid providing conflicting sets of instructions”
- **Source type:** official documentation
- **Credibility tier:** 1

### [7] GitHub — Copilot CLI custom instructions

- **Summary:** CLI 会组合适用的用户级与仓库级指令并删除完全相同副本，但不承诺通用 precedence。
- **Key quote:** “does not define a general precedence order”
- **Source type:** official documentation
- **Credibility tier:** 1

### [8] Cursor Community — Rules hierarchy

- **Summary:** 社区经验称 Cursor rules 没有稳定、正式的通用 precedence，过长或冲突规则可能被忽略；由于不是正式契约，只作补充证据。
- **Key quote:** “There is no precedence.”
- **Source type:** community discussion
- **Credibility tier:** 3

### [9] Cursor Community — Command precedence

- **Summary:** 社区答复给出 command 的层级覆盖，但与 rules 的社区结论不同，提示不同组件类型应分别建模。
- **Key quote:** “Personal commands … wins”
- **Source type:** community discussion
- **Credibility tier:** 3

### [10] GitHub — Manage agent skills with GitHub CLI

- **Summary:** GitHub CLI 支持跨 Copilot、Claude Code、Cursor、Codex、Gemini CLI 管理开放格式 Skill，趋势是标准化包和分发。
- **Key quote:** “work across multiple agent hosts”
- **Source type:** official product announcement
- **Credibility tier:** 1

### [11] Agent Skills in the Wild

- **Summary:** 预印本从两个 marketplace 收集 42,447 个 Skill，对 31,132 个可分析样本估计 26.1% 至少含一种漏洞迹象。检测方法与样本限制了外推。
- **Key quote:** “26.1% of skills contain at least one vulnerability”
- **Source type:** research preprint
- **Credibility tier:** 1

### [12] Skill-Inject

- **Summary:** 预印本用 202 个注入—任务对研究 Skill 文件攻击，认为简单过滤或模型扩展不足以构成安全边界。
- **Key quote:** “require context-aware authorization frameworks”
- **Source type:** research preprint
- **Credibility tier:** 1

### [13] Git — Three-way merge

- **Summary:** 使用 current、base、other 三份输入合并双方相对共同基线的变化；共同区段同时修改会生成显式冲突。
- **Key quote:** “changes in a common segment of lines”
- **Source type:** official manual
- **Credibility tier:** 1

### [14] Kubernetes — Server-Side Apply

- **Summary:** API server 保存 managedFields 与 field manager；冲突默认失败，force 可强制取得冲突字段的独占所有权。
- **Key quote:** “field-level conflicts always fails”
- **Source type:** official documentation
- **Credibility tier:** 1

### [15] RFC 7396 — JSON Merge Patch

- **Summary:** 对象字段递归添加、替换或以 null 删除；非对象 patch 整体替换目标，数组不能局部 patch。
- **Key quote:** “not possible to patch part of … an array”
- **Source type:** IETF standard
- **Credibility tier:** 1

### [16] RFC 6902 — JSON Patch

- **Summary:** 用有序 add、remove、replace、move、copy、test 操作表达精确变更，可处理 merge patch 难以表达的数组和前置条件。
- **Key quote:** “exactly one ‘op’ member”
- **Source type:** IETF standard
- **Credibility tier:** 1

### [17] IHEval

- **Summary:** NAACL 2025 基准含 3,538 个样例和九类任务；所有受测模型在冲突指令下明显退化，最强开源模型约 48%。
- **Key quote:** “sharp performance decline”
- **Source type:** peer-reviewed research
- **Credibility tier:** 1

### [18] Lost in the Middle

- **Summary:** 长上下文中相关信息的位置会显著影响模型表现，中部信息更容易被忽略；拼接顺序因此可能改变 Skill 行为。
- **Key quote:** “performance can degrade significantly”
- **Source type:** peer-reviewed research
- **Credibility tier:** 1

### [19] MIPROv2 / Multi-stage LM optimization

- **Summary:** 多模块 LM program 的 instructions 与 demonstrations 要对下游 metric 联合有效，并通过数据与 mini-batch 评估搜索。
- **Key quote:** “jointly effective for all modules”
- **Source type:** peer-reviewed research
- **Credibility tier:** 1

### [20] SEE prompt optimization

- **Summary:** 分开优化 instructions 与 examples 可能产生不连贯结果；论文支持联合选择和任务级验证，而非机械并集。
- **Key quote:** “incohesive, suboptimal results”
- **Source type:** peer-reviewed research
- **Credibility tier:** 1

### [21] NIST GenAI Profile

- **Summary:** 把第三方组件、价值链风险、测量、治理与持续监控纳入生成式 AI 全生命周期风险管理。
- **Key quote:** “design, development, use, and evaluation”
- **Source type:** government standard profile
- **Credibility tier:** 1

### [22] OWASP MCP Security Cheat Sheet

- **Summary:** 覆盖 tool poisoning、shadowing、confused deputy、过宽权限和供应链风险，建议最小权限、schema 审查、hash pinning 与审计。
- **Key quote:** “Pin tool definitions using cryptographic hashes”
- **Source type:** security guidance
- **Credibility tier:** 1

### [23] OWASP MCP Tool Poisoning

- **Summary:** 指出 connect-time 审核与 runtime 返回之间存在信任缺口，结构化 schema 有帮助但自由文本注入仍难完全解决。
- **Key quote:** “trust gap between connect-time and runtime”
- **Source type:** security guidance
- **Credibility tier:** 2

### [24] OWASP Third-Party MCP Guide

- **Summary:** 建议对第三方组件实施认证授权、沙箱、安全发现、版本与完整性监控、最小权限和 human-in-the-loop。
- **Key quote:** “pin the version”
- **Source type:** security guidance
- **Credibility tier:** 1

### [25] Anthropic — Claude Code sandboxing

- **Summary:** 工程实践强调文件系统与网络双重隔离，说明运行期安全不能只依赖 prompt 或逐次批准。
- **Key quote:** “both filesystem and network isolation”
- **Source type:** company engineering article
- **Credibility tier:** 2

### [26] Anthropic — Claude Code auto mode

- **Summary:** 文章说明权限审批存在疲劳，完整沙箱又有维护与能力限制，支持按风险分级而非一刀切。
- **Key quote:** “Sandboxing is safe but high-maintenance.”
- **Source type:** company engineering article
- **Credibility tier:** 2

### [27] Judging the Judges

- **Summary:** 在多 judge、多任务和大量判断上发现 position bias 非随机，并随模型、任务与候选差异变化。
- **Key quote:** “position bias … compromised its effectiveness”
- **Source type:** research preprint
- **Credibility tier:** 1

### [28] Pairwise or Pointwise?

- **Summary:** 实验发现 pairwise 更可能受无关干扰特征影响，说明成对比较不天然比独立打分可靠。
- **Key quote:** “more vulnerable to distracted evaluation”
- **Source type:** research preprint
- **Credibility tier:** 1

### [29] Survey on LLM-as-a-Judge

- **Summary:** 系统总结 judge 的一致性、偏差、鲁棒性、人与模型对齐及规模化挑战，支持多维度与人审校准。
- **Key quote:** “subjectivity, variability, and scale”
- **Source type:** research survey
- **Credibility tier:** 1

### [30] Beyond Correlation

- **Summary:** 单一聚合相关系数会掩盖自动评测与人类标签之间的逐样本差异与不确定性。
- **Key quote:** “can obscure fundamental differences”
- **Source type:** peer-reviewed research
- **Credibility tier:** 1

### [31] DSPy Optimizers documentation

- **Summary:** MIPROv2 从高 metric 轨迹筛选示例、生成候选指令并在 mini-batch 上搜索；效果受 metric 与数据代表性支配。
- **Key quote:** “evaluates the candidate program on the mini-batch”
- **Source type:** official project documentation
- **Credibility tier:** 1

### [32] Binomial proportion intervals

- **Summary:** 经典研究表明 Wald interval 在小样本和概率边界附近覆盖不佳，Wilson 通常更稳健；它并不解决配对观测推断。
- **Key quote:** 未直接引用。
- **Source type:** peer-reviewed statistical research
- **Credibility tier:** 1

### [33] Knockout LLM Assessment

- **Summary:** 通过迭代成对淘汰获得更全局的候选排序视角，说明单次 pairwise 并非唯一评测设计。
- **Key quote:** “improves scoring accuracy”
- **Source type:** peer-reviewed research
- **Credibility tier:** 1

### [34] VS Code Extension Manifest

- **Summary:** 扩展以 publisher.name 为 ID，并声明 version、engines、dependencies、extensionPack；组合与依赖不会抹除成员身份。
- **Key quote:** “publisher.name”
- **Source type:** official documentation
- **Credibility tier:** 1

### [35] npm package.json

- **Summary:** name 与 version 共同形成发布标识；manifest 表达 dependencies、engines、overrides 等，且 root package 决定 overrides。
- **Key quote:** “name and version together form an identifier”
- **Source type:** official documentation
- **Credibility tier:** 1

### [36] npm Semantic Versioning

- **Summary:** patch、minor、major 分别用于兼容修复、兼容功能和破坏性变化；自然语言 Skill 需要额外定义何为 breaking。
- **Key quote:** “incrementing the version major number”
- **Source type:** official documentation
- **Credibility tier:** 1

### [37] npm Deprecation

- **Summary:** npm 强烈建议 deprecate 而非 unpublish，以免依赖方无警告失去包；支持保留可恢复历史。
- **Key quote:** “deprecating … instead of unpublishing”
- **Source type:** official documentation
- **Credibility tier:** 1

### [38] SLSA Provenance v1.1

- **Summary:** 定义制品如何由输入和构建过程生成的可验证信息；v1.1 页面已 retired，本文仅迁移其 provenance 思想。
- **Key quote:** “verifiable information about software artifacts”
- **Source type:** supply-chain specification
- **Credibility tier:** 1

### [39] SPDX Relationship

- **Summary:** 用一等有向 Relationship 表达元素之间的 contains、dependsOn、generatedFrom 等关系，可类比 Skill 谱系。
- **Key quote:** “related to one or more other Elements”
- **Source type:** open standard
- **Credibility tier:** 1

### [40] Terraform validate

- **Summary:** 在不访问具体运行状态的前提下检查语法有效性与内部一致性，可类比 Skill 合并的离线静态门禁。
- **Key quote:** “syntactically valid and internally consistent”
- **Source type:** official documentation
- **Credibility tier:** 1

### [41] Terraform test

- **Summary:** 测试状态与现有环境隔离并从空状态开始，支持在临时 catalog 中验证 plan 与重跑幂等。
- **Key quote:** “entirely separate from any existing state”
- **Source type:** official documentation
- **Credibility tier:** 1

### [42] State of What Art?

- **Summary:** 研究覆盖约 650 万实例、20 个模型和 39 个任务，发现等价模板显著影响绝对表现和相对排名。
- **Key quote:** “different instruction templates”
- **Source type:** peer-reviewed research
- **Credibility tier:** 1

### [43] PromptBench

- **Summary:** 将 prompt、任务数据、模型、对抗扰动、评测协议和分析模块化，适合作为版本化 Skill 行为回归的参考。
- **Key quote:** “a unified library to evaluate LLMs”
- **Source type:** peer-reviewed research
- **Credibility tier:** 1
