# 讲解规则与资料目录

- [规则与验收要点](#ref-nav-01)
- [参考资料、模板与示例](#ref-nav-02)
- [脚本与依赖](#ref-nav-03)

按当前任务选读所需文件。模板 ID、版本、组合和适用范围以 [模板索引](template-index.md) 为准。此处的路径相对于技能根目录。

<a id="ref-nav-01"></a>

## 规则与验收要点

机械检查只覆盖可确定的格式与源码一致性。执行语义和推论边界须对照材料复核。

| 规则 ID | 适用范围与依据 | 模板与检查工具 | 验收要点 | 状态 |
|---|---|---|---|---|
| PLC-SAFE-READONLY | 全部讲解；`references/template-index.md` 的只读边界；保护块处理见 workflow | HBK、FB、ST、STATE、INTERFACE、FLOW；`scripts/validate_handbook.py` | 只读核对，保护块记未覆盖 | 当前 |
| PLC-EVIDENCE-LEVELS | 结构与手册结论；`references/structure-mapping.md` 的四级证据；HBK 仅定义呈现字段 | HBK、MAP；`scripts/validate_structure_map.py` | 区分资料直接证明、合理推断、未知与不适用 | 当前 |
| PLC-ST-LAYERS | 可读 ST 的层级与阶段；`references/code-reading.md` | ST、HBK；`scripts/validate_handbook.py` 检查块级五部分、关键变量前置与正文实质内容；行内注释门禁另行覆盖每条非空源行（含闭合行） | 由执行框架逐层下钻，保留完整结构及顺序 | 当前 |
| PLC-CODE-SOURCE | 源码保真与来源标注；`references/code-reading.md` | HBK、ST、FB；`scripts/check_code_integrity.py`、`scripts/validate_handbook.py` | 剥离新增尾注后逐字符还原原文 | 当前 |
| PLC-COMMENT-VALUE | 完整手册/教学重建及局部 B 同口径：默认对每条非空源行（含结构闭合行）追加简短业务尾注，不需要用户再次要求逐行；完整单行单赋值 IF 可共用一句；`check_plc_comments.py` 默认逐行，`--require-every-line` 为兼容别名，`--legacy-selective` 仅历史夹具审查，`--original-source` 仅当次明确原样源码；`references/comment-quality.md` | 各源码专题；`scripts/check_plc_comments.py`、`scripts/validate_handbook.py`；最终须逐块语义审查 | 结合条件与后果逐块复核，排除套话 | 当前 |
| PLC-SEGMENT-DELIVERY | 长任务自动盘点全部范围、逻辑分段、连续推进、不等逐段确认，跟踪源码覆盖与逐段教学质量双状态，质量未过不得记已讲解，最终合并 Markdown；不得截断源码 | `SKILL.md`、`references/workflow.md` | 批次按依赖连续，合并后无漏段或重复编号 | 当前 |
| PLC-KEY-VAR-TYPES | 关键变量表必须含数据类型列；数组写范围与元素类型、结构体写到成员层；允许命名＋注释＋读写辅助推断用途，不按前缀确认类型/作用域；类型影响结论须点明 | `references/handbook-guide.md` | 类型和作用域须有声明，缺失时标未知 | 当前 |
| PLC-LAYOUT-PLAIN | 模块编号文首声明且统一；章只放工程内容、单对象模块 H3、小节 H4；多工位工位 H3、模块 H4、小节 H5；模块顺序固定；每模块一句“一句话说清”，术语白话、人话先于代码依据 | `references/handbook-guide.md` | 核对模块层级、字段顺序与首句 | 当前 |
| PLC-TITLE-EMOJI | 模块标题表情必填，同类标题固定一组，整篇无表情算版式缺陷；代码与字段内禁放 | `references/handbook-guide.md`、`references/template-handbook.md` | 核对模块标题和源码展示 | 当前 |
| PLC-DELIVERY-FORM | 详细讲解与手册最终交付 `.md`；长文可先在聊天自动分段连续完成，再合并成单文件 | `SKILL.md`、`references/handbook-guide.md` | 核对最终文件、正文范围和交付状态 | 当前 |
| PLC-TEMPLATE-COMPOSE | ID、组合、版本与降级；`references/template-index.md` | 全部已注册模板；`scripts/validate_template_index.py`、`scripts/validate_handbook.py` | 按登记的 ID、版本和组合使用模板 | 当前 |
| PLC-DELIVERY-VERIFY | 复杂框架的依赖驱动学习、覆盖状态、分批合并与完成判定；`references/workflow.md` | HBK、BOOKSET；`scripts/validate_handbook.py`、`scripts/check_code_integrity.py` | 未覆盖、未执行或待审的项目单列 | 当前 |
| PLC-SOURCE-DEEP-TEACHING | 真实源码的初学者逐块讲解；[teaching-from-scratch 的源码深讲模式](teaching-from-scratch.md#源码深讲模式读真实工程时加载) | HBK+ST；格式/围栏检查 | 逐块检查因果、状态变化及交接 | 当前 |
| PLC-ORDER-SCOPE | 跨块执行顺序与下标保护范围；`references/teaching-from-scratch.md`（源码深讲的条件式时序）、`references/structure-mapping.md`（证据分级） | HBK+ST；`scripts/validate_handbook.py`；静态检查只覆盖可判定部分 | 用任务、调用、实例证据核实执行先后 | 当前 |
| PLC-BLOCK-GRANULARITY | 大闭合结构分块：外层骨架 → 内部子块逐段 → 整体汇总；子块边界取闭合结构或语义单元，不切断表达式、单条赋值与原注释；`SKILL.md` 领域底线、`references/local-code-explanation.md` | HBK、ST；`scripts/block_layout.py`、`scripts/validate_handbook.py` | 边界完整且原码仅保留一次 | 当前 |
| PLC-COMMENT-DEFAULT | 代码讲解与教学交付默认逐行追加简洁业务尾注（` // AI: `，含结构闭合行）；说明对象、动作、结果；IF/ELSIF、ELSE 选路及跨行条件必须逐行 ` // AI: `；明确的编写/修改代码任务不自动加教学尾注 | HBK、ST；`scripts/check_plc_comments.py`、`scripts/validate_handbook.py` | 检查逐行覆盖、原注释及标记位置 | 当前 |
| PLC-COMMENT-PRECEDENCE | 当次任务与交付优先；只给可读代码时默认讲解；保存原文不加教学尾注；讲解/教学默认逐行教学尾注，原样/归档例外；只改注释不动讲解正文 | HBK、ST；`scripts/check_plc_comments.py` | 区分讲解、原样归档与修改程序 | 当前 |
| PLC-FB-STATE | FB 保持语义分三层：同实例调用间保持属语言语义；首次初值与初始化未见即未知；掉电/下载/RETAIN 未给资料即未知；不得以②③未知否定①；`SKILL.md` 领域底线、`references/code-reading.md` | HBK、ST；`scripts/validate_handbook.py` | 核对同实例连续调用下的写入与保持 | 当前 |
| PLC-TEMPLATE-ADDITIVE | 用户要求在既有模板上增加目录/分章/编号/分块时，原栏目、顺序、变量表、四字段与审查状态逐字保留，新导航放外层或可选槽位；不得改名、合并或重写骨架；`references/template-index.md` | 全部已注册模板；`scripts/validate_template_index.py`、`scripts/validate_handbook.py` | 与原模板对照字段、顺序及新增内容 | 当前 |

<a id="ref-nav-02"></a>

## 参考资料、模板与示例

示例只演示写法，不代表实际工程。按品牌查阅资料时须核对控制器与软件版本。

| 资产 | 职责 | 加载时机 / 场景 | 规则或工具 | 类型 |
|---|---|---|---|---|
| `references/catalog.md` | [资产职责与规则追踪导航](catalog.md) | 查找资料和规则来源 | `scripts/validate_skill.py` | 规范 |
| `references/core-requirements.md` | [已确认的十一条核心强规则：源码保真、默认逐行注释、五部分不缩水、因果讲解、示例交接、分项验收与修订纪律](core-requirements.md) | 交付前核对；规则冲突时以此为准 | R1–R11、`scripts/check_plc_comments.py` | 契约 |
| `references/template-index.md` | [模板 ID、版本、路由、组合唯一注册表](template-index.md) | 每次选择或组合模板 | `scripts/validate_template_index.py` | 注册 |
| `references/handbook-guide.md` | [手册章节、深度、三层结构、模块五部分、关键变量前置与版式](handbook-guide.md) | 写手册与模块说明 | HBK；`scripts/validate_handbook.py`、`scripts/check_document_layout.py` | 规范 |
| `references/workflow.md` | [分阶段学习、覆盖状态、分批与完成标准](workflow.md) | 复杂框架学习与交付验收 | PLC-DELIVERY-VERIFY；`scripts/validate_handbook.py` | 规范 |
| `references/code-reading.md` | [通用第一性原理推导、A/B 短答、ST 分层与源码保真](code-reading.md) | 讲解任何可读代码时，按规模取用 | PLC-ST-LAYERS、PLC-CODE-SOURCE、`scripts/check_code_integrity.py` | 规范 |
| `references/one-page-prompt.md` | [一页讲解模板：可复用的精简版式（源码保真优先）](one-page-prompt.md) | 长文遗漏内容或代码被截短时 | `references/core-requirements.md` | 模板 |
| `references/local-code-explanation.md` | [局部五部分块级版式、语义表情、原样源码与因果取证](local-code-explanation.md) | 模式 B：局部代码块默认讲解 | `scripts/check_local_explanation.py` | 局部参考 |
| `scripts/local_explanation_contract.py` | 模式 B 字段、表列、执行次数与段末标记的共享契约 | 局部校验时自动调用 | `references/local-code-explanation.md` | 脚本 / 当前 |
| `scripts/check_local_explanation.py` | 模式 B 专用出稿检查：元信息、块级结构、原码逐字符对账、源范围映射与待审提示 | B 出稿后按局部参考运行；不替代语义审查 | `references/local-code-explanation.md` | CLI / 当前 |
| `references/quality-checklist.md` | [讲解质量检查清单：事实、必要性、单因素反例、连续轨迹与证据边界；格式和语义分栏](quality-checklist.md) | 生成讲解后自查或复核质量 | HBK@3.0 与 `scripts/block_layout.py` | 检查清单 |
| `references/comment-quality.md` | [注释价值、条件分组、意图与反例](comment-quality.md) | 完整手册/教学重建或审查已追加注释；局部 B 同口径逐行短尾注，仅当次明确原样源码/仅归档不追加 | PLC-COMMENT-VALUE；`scripts/validate_handbook.py` | 规范 |
| `references/inline-comment-style.md` | [源码内逐行注释的业务短句风格](inline-comment-style.md) | 每次写注释前加载（含命名辅助推断），恢复时重载；表达口径优先于历史示例 | PLC-COMMENT-PRECEDENCE | 规范 |
| `references/inline-comment-examples.md` | [11组自造行内注释案例](inline-comment-examples.md) | 与风格规则共同加载，校准条件、赋值、循环、调用、状态与原注释追加 | inline-comment-style | 教学合成；非工程事实 |
| `references/teaching-from-scratch.md` | [教学重建与真实源码深讲的分工、六槽位和协议验收](teaching-from-scratch.md) | 从零带练或初学者需要读懂真实源码 | PLC-SOURCE-DEEP-TEACHING | 规范 |
| `references/handbook-build-toolchain.md` | [生成器切片、源码保真与校验收敛](handbook-build-toolchain.md) | 生成上千行手册或校验反复返工时 | PLC-CODE-SOURCE；`scripts/check_code_integrity.py` | 规范 |
| `references/source-archive.md` | [可读源码归档、缺口与对账规则](source-archive.md) | 用户只要原样留档、不要讲解时 | PLC-CODE-SOURCE；归档对账 | 规范 |
| `references/locating-and-tracing.md` | [定位、追踪与候选核实：符号查找、声明-写入-消费者链、坐标映射、结论强度](locating-and-tracing.md) | 讲代码前定位对象、追读写与调用关系、核实扫描候选 | PLC-CODE-SOURCE、PLC-EVIDENCE-LEVELS；`scripts/validate_skill.py` | 规范 |
| `references/structure-mapping.md` | [对象地图、关系证据、四级证据、阅读顺序与漂移](structure-mapping.md) | 写结构分册或判断结构是否过期 | PLC-EVIDENCE-LEVELS；`scripts/validate_structure_map.py` | 规范 |
| `references/common/evidence-and-causality.md` | [证据类别、纸面轨迹与执行因果](common/evidence-and-causality.md) | 判断源码事实、纸面轨迹、推断与未知；写因果与保持结论前 | PLC-EVIDENCE-LEVELS | 规范 |
| `references/workflows/explain-code.md` | [局部/手册代码讲解流程与长手册分段续接](workflows/explain-code.md) | 按讲解深度执行分析、分段与最终合并 | PLC-SEGMENT-DELIVERY、PLC-BLOCK-GRANULARITY | 规范 |
| `references/workflows/read-project.md` | [可读工程资料的来源、范围和执行证据](workflows/read-project.md) | 对照源码、声明、调用点和任务资料时 | `references/vendors/README.md` | 规范 / 按所给证据核对 |
| `references/workflows/project-navigation.md` | [复杂工程导航：总览、结构地图与对象选择](workflows/project-navigation.md) | 多对象/复杂框架尚未选定学习范围时 | PLC-EVIDENCE-LEVELS；`templates/project-navigation.md` | 规范 |
| `references/reader-first-progression.md` | [读者递进式讲解：模板被判空泛时的重建骨架](reader-first-progression.md) | 需要从基本事实重组阅读路径时 | PLC-EVIDENCE-LEVELS | 规范 |
| `references/standards/README.md` | [PLC 厂商资料核对](standards/README.md) | 核对来源层级与能力边界时 | 核对资料、产品线和版本 | 厂商参考 |
| `references/vendors/README.md` | [厂商资料导航与平台语义边界](vendors/README.md) | 根据产品和版本核对指令、I/O 和调度语义时 | `references/workflows/read-project.md` | 导航 / 平台资料 |
| `references/vendors/siemens/README.md` | [西门子资料入口与未验证边界](vendors/siemens/README.md) | 涉及 SCL、I/O、诊断或在线行为前 | 只读资料；人工 | 调研 / 未验证支持 |
| `references/vendors/omron/README.md` | [欧姆龙资料入口与未验证边界](vendors/omron/README.md) | 涉及 ST、I/O、事件或 Cross Reference 前 | 只读资料；人工 | 调研 / 未验证支持 |
| `references/vendors/beckhoff/README.md` | [倍福资料入口与未验证边界](vendors/beckhoff/README.md) | 涉及 TwinCAT ST、GVL、I/O 映射或 EventLogger 前 | 只读资料；人工 | 调研 / 未验证支持 |
| `references/vendors/delta/README.md` | [台达资料入口与未验证边界](vendors/delta/README.md) | 涉及 ISPSoft、ST、I/O 或诊断前 | 只读资料；人工 | 调研 / 未验证支持 |
| `references/process-and-signal-flow.md` | [工艺/信号规则与 FLOW 双骨架](process-and-signal-flow.md) | 工艺动作、握手、逐跳信号链 | FLOW；`scripts/validate_handbook.py`；规则由本文件维护 | 模板 |
| `references/template-handbook.md` | [HBK 共享字段和手册骨架唯一来源](template-handbook.md) | 默认手册或对象说明基底 | HBK；`scripts/validate_handbook.py` | 模板 |
| `references/template-mfb-xml.md` | [FB 定义、接口、调用实例与内部说明骨架](template-mfb-xml.md) | FB/FC/MFB/POU 讲解 | FB；`scripts/validate_template_index.py`、`scripts/validate_handbook.py` | 模板 |
| `references/template-st-xml-framework.md` | [ST 分层呈现骨架](template-st-xml-framework.md) | 可读 ST 组织与精讲 | ST；`scripts/validate_template_index.py`、`scripts/validate_handbook.py` | 模板 |
| `references/template-state-machine.md` | [STATE 状态转移专题骨架](template-state-machine.md) | 步序、等待、转移与复位 | STATE；`scripts/validate_handbook.py` | 模板 |
| `references/template-interface-instances.md` | [INTERFACE 字典与实例映射骨架](template-interface-instances.md) | 接口、多实例、参数差异 | INTERFACE；`scripts/validate_handbook.py` | 模板 |
| `references/template-overview.md` | [OVR 一屏总览骨架](template-overview.md) | 初次整项目梳理或只要总览 | OVR；`scripts/validate_overview.py` | 模板 |
| `references/template-structure-map.md` | [MAP 结构分册骨架](template-structure-map.md) | 对象清单、执行树、段索引、关系与阅读顺序 | MAP；`scripts/validate_structure_map.py` | 模板 |
| `references/template-handbook-index.md` | [BOOKSET 多册总览与分册索引](template-handbook-index.md) | 多对象拆册 | BOOKSET | 模板 |
| `references/example-block-handbook.md` | [当前块级手册样例：变量前置、行内注释与整体说明](example-block-handbook.md) | 新稿或检查当前版式 | HBK@3.0 | 样例 |
| `references/example-local-ton.md` | [定时与状态保持讲解示例](example-local-ton.md) | B、C：比较计时输入与输出条件，推演优先级、未写入与复位 | 自造示例，非工程事实 | 样例 |
| `references/example-overview.md` | [一屏总览成品示范](example-overview.md) | OVR 呈现参照 | OVR；`scripts/validate_overview.py` | 示例 |
| `references/example-structure-map.md` | [结构地图成品示范](example-structure-map.md) | MAP 呈现参照 | MAP；`scripts/validate_structure_map.py` | 示例 |
| `references/runtime-guidance.md` | [按需读取的PLC取证、保持、教学、稿件修订与交付细则](runtime-guidance.md) | 当前问题涉及对应难点时，按需查阅 | 核心规则与局部权威参考 | 运行参考 |
| `references/output-validation.md` | [生成后落盘、执行校验、按错误修稿并重验](output-validation.md) | 局部讲解、完整手册与教学重建成品生成后 | 已有局部、注释、Markdown与完整性校验器 | 必经工作流 |
| `templates/code-explanation.md` | [局部讲解骨架](../templates/code-explanation.md) | 模式 B | `references/local-code-explanation.md` | 模板 |
| `templates/handbook-index.md` | [手册索引视图](../templates/handbook-index.md) | 多册 | `references/template-handbook-index.md` | 模板 |
| `templates/project-navigation.md` | [项目导航视图](../templates/project-navigation.md) | 阅读整套程序 | `references/workflows/project-navigation.md` | 模板 |
| `templates/index.md` | [模板导航](../templates/index.md) | 查找呈现文件 | `references/template-index.md` | 导航 |
| `assets/template-format-contracts.json` | 模板字段与格式约束 | 校验模板 | `scripts/validate_template_format.py` | 数据 |

<a id="ref-nav-03"></a>

## 脚本与依赖

运行参数见各脚本的 `--help`。严格 Markdown 检查需要 `scripts/requirements-markdown.txt` 中的依赖。

| 资产 | 职责 | 加载时机 / 场景 | 规则或工具 | 类型 |
|---|---|---|---|---|
| `scripts/survey_program.py` | 程序统计、地址、调用与跨单元写入候选 | 建立全貌，不代替源码确认 | code-reading | CLI |
| `scripts/diff_export.py` | 比较导出单元新增、删除与修改 | 改版后增量讲解 | workflow | CLI |
| `scripts/make_manifest.py` | 按导出标记或 ST 单元声明建源码范围与摘要清单 | 有可检索导出或完整 ST 源码，需要逐字对账 | PLC-CODE-SOURCE；`scripts/check_st_logic.py` | CLI |
| `scripts/source_annotations.py` | 共享逐块来源标记语法与邻接绑定 | 修改源码来源契约时 | `references/comment-quality.md` | 内部共享 |
| `scripts/check_code_integrity.py` | 源码完整性、覆盖与代码块先后顺序核对 | 有匹配源文本与 manifest；代码块按源行递增；最终加 --final | PLC-CODE-SOURCE | CLI |
| `scripts/check_markdown_format.py` | 表格、围栏、元信息等格式检查 | 所有成品文档 | handbook-guide；核对渲染结果 | CLI |
| `scripts/check_document_layout.py` | 标题、顺序、可读性与模块版式 | 成品版式检查 | handbook-guide | CLI |
| `scripts/markdown_fences.py` | CommonMark 围栏与正文/源码共享视图 | 修改或诊断 Markdown 围栏行为 | `scripts/check_markdown_format.py`、`scripts/check_document_layout.py`、`scripts/check_plc_comments.py`、`scripts/validate_handbook.py`、`scripts/validate_skill.py` | 共享实现 |
| `scripts/validate_st_rendering.py` | ST 代码围栏配对、标签识别及非法/未闭合行号诊断 | 含 ST 源码或示例的交付文档 | `references/workflow.md` | CLI |
| `scripts/check_content_consistency.py` | 术语、步号、空章、重复段落 | 成品内容一致性检查 | handbook-guide | CLI |
| `scripts/validate_overview.py` | OVR 一屏、六块与索引校验 | 总览交付前 | OVR | CLI |
| `scripts/validate_structure_map.py` | MAP 章节、证据、段索引与阅读顺序 | 结构分册交付前 | MAP、PLC-EVIDENCE-LEVELS | CLI |
| `scripts/check_structure_drift.py` | 文档与 manifest 漂移，只报告 | 结构是否过期 | structure-mapping | CLI |
| `scripts/block_layout.py` | 块级五部分、关键变量前置与真实正文检查 | 手册校验器自动调用 | `scripts/validate_handbook.py` | 校验器 |
| `scripts/validate_handbook.py` | 适用章节、模板组合、模块、安全与来源门禁 | 手册交付前；完整稿加 --final | HBK 与专题 | CLI |
| `scripts/check_plc_comments.py` | 全文 PLC 围栏逐单元覆盖、默认逐行尾注、可选条件 AI 尾注（--require-condition-ai）、有限低价值模式及审查记录检查；--legacy-selective 仅历史夹具审查，--original-source 仅当次原样源码 | 教学注释文档；默认逐行（--require-every-line 为兼容别名），最终加 --final 与 --comment-review | PLC-COMMENT-VALUE | 规范；非语义证明 |
| `scripts/requirements-markdown.txt` | 严格 Markdown 渲染检查依赖清单 | 使用 pip 安装一次；缺依赖不放行 | markdown-it-py 3.x / 4.x | 运行依赖 |
| `scripts/markdown_syntax.py` | CommonMark 与管道表格的实际渲染节点、逐表列数、空行、锚点与引用链接检查 | 格式 CLI 与严格技能校验自动调用；依赖 markdown-it-py | `scripts/check_markdown_format.py` | CLI / 确定性 |
| `scripts/validate_template_format.py` | 模板资产格式检查：可渲染骨架、标题、字段、表头、兼容字段映射及登记覆盖 | 改模板后；不证明PLC语义 | `references/template-index.md`、`assets/template-format-contracts.json` | CLI / 离线 |
| `scripts/validate_template_index.py` | 注册字段、ID、版本、路由与组合对称性 | 改模板或技能后的验证 | template-index | CLI |
| `scripts/check_st_logic.py` | ST 静态逻辑检查：块/条件配对、CASE 分支覆盖、状态集与转移表一致性、常量越界、死代码与声明卫生；`--min-severity`、`--json`、`--quiet` | 复杂 ST 或层次状态机出稿前；只查可确定结构，不证明语义 | 静态结构检查 | CLI / 当前 |
| `scripts/validate_skill.py` | 入口结构、catalog 双向资产覆盖与引用可达 | 检查技能文件完整性 | `references/catalog.md` | CLI |
