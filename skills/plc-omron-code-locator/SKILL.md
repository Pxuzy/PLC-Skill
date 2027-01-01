---
name: plc-omron-code-locator
description: 需要从欧姆龙 Omron Sysmac Studio SMC2 工程或其 ZIP 副本导出 ST 功能块源码、全量结构化导出整个工程、定位程序、变量交叉引用、梯形图、任务、驱动参数或提取原文时使用。
license: MIT
---

# 欧姆龙 SMC2 工程定位

对 SMC2 归档或已解包副本离线只读查询，返回工程内位置和可核实的原文。只提供工程、没有查询目标时先问目标。业务讲解、改程和现场诊断不在范围内。

## 导出单个 ST 功能块（优先）

用户要提取并保存单个 FB 的完整源码时，默认在技能目录运行一次下面的命令。两个输出路径都换成用户允许的、仓库和工程外已有本地目录中的新文件名。**用户明确只要 `.st` 时去掉 `--fallback-raw` 及其路径**。

```sh
python -B -S -X utf8 scripts/smc2_query.py "sample.smc2" get "ServoControl" --export-st "../exports/ServoControl.st" --fallback-raw "../exports/ServoControl.source.zip"
```

- 不先跑 `--full`，不导出中间 JSON，不手拼声明或复制正文。只读短回执：退出码 0 且 `exported`、`verified` 都为真才交付。变量数看 `variables`，正文字符数看 `body_characters`。
- `format=st`：只交付 `.st`。脚本重建声明，将 `EC` 原值保留为可逆注释，保留正文并回读校验。未验证 Sysmac 导入或编译。
- `format=source_zip`：只交付原文包，说明 `reason`。来源完整但有无法转换的声明，包内是原始变量表、独立正文和校验清单，**不是完整 ST 文件**。
- `code=encrypted`：正文受 Sysmac 数据保护（库导入体或用户给 POU 设的密码，见下「密码边界」），`.st` 与原文包都不生成是预期回执，不重试绕过；变量声明可另用 `get 目标 --type FunctionBlock --part variables` 单查。
- 批量导出多个 FB：`batch` 不能写文件，用下面的标准循环逐个调用单 FB 命令（名称先用 `find --type FunctionBlock` 收齐，重名换完整 ID）。每目标给新文件名，逐条读回执汇总 `exported`、`verified`、`format`、`code`；受保护 FB 以 `code=encrypted` 拒绝且不生成文件，计入汇总即可，不要用预览拼接补写。55 个约 9–12 秒，属正常成本，不要为省时改用 `--full` 拼源码。

```sh
mkdir -p ../exports
for fb in ServoControl AxisHome ValveCtrl; do
  python -B -S -X utf8 scripts/smc2_query.py "sample.smc2" get "$fb" \
    --export-st "../exports/$fb.st" --fallback-raw "../exports/$fb.source.zip"
done
```
- 失败只报告缺口，不用预览补写或擅自放宽校验。重名时用 `find` 消歧后传完整 ID。见[本地导出](references/zip-query-paths.md#导出单个-st-功能块)。只问局部逻辑或位置时不写文件。

## 全量结构化导出（整个工程）

用户要整个工程的全部可取数据、或要弱智能体直接读目录分析时，一条命令导出到仓库和工程外的新目录，不要逐个拼查询：

```sh
python -B -S -X utf8 scripts/smc2_query.py "sample.smc2" export-all "../exports/project-export"
```

- 先读导出目录的 `manifest.json`（`categories` 定位文件、`gaps` 是加密/遮蔽/不解析清单、`member_index` 是全部成员处置对账），再按需读具体文件，不要整目录读入上下文。`pou/` 每文件一个 Program/Function/FunctionBlock（声明、正文 ST/梯形图+logic 候选式），`config/` 按实体类型分文件（任务/设备/IO/EtherCAT/事件表/数据类型/库引用，含 `structured_text` 字段大纲），`members/` 是文本/XML/DAT 成员大纲加原文，`entities.json` 是全部实体清单。超大文件已分片，入口文件是索引，按 `split_into` 顺序读 part 的 `chunk`。
- 目标目录必须不存在且在 Git 仓库外，已有目录不覆盖；多 OEM 包加 `--oem 成员路径` 分别导出。回执 `status=partial` 多因加密/遮蔽/不解析缺口（看 `partial_reasons` 与 manifest 的 `gaps`），不是导出失败；加密正文不生成、敏感值遮蔽，与单查一致。
- 只问单个 FB 源码仍用上面的 `--export-st`；只问局部位置/逻辑仍用直接查询，不必全量导出。

## 直接查询

目标明确时，直接运行 [查询脚本](scripts/smc2_query.py)。脚本会按需检查成员目录、OEM 对象树和载荷归属。不要例行执行 `members → list → find → get`，也无需预读脚本源码、参考文档或手工解压。证据足够就回答。

在技能目录用 Python 3.9+ 标准库运行。以下示例按页查询程序 Main 的所有并列程序体。

```sh
python -B -S -X utf8 scripts/smc2_query.py "sample.smc2" get "Main" --type Program --part body
```

将工程路径换成实际输入。只问位置或几处证据时优先用局部查询。需要完整查询记录时去掉 `--compact`、`--lines`、`--context`，直接加 `--full`。需要 JSON 证据文件时，经用户允许用 `--export 新文件.json` 代替 `--full`，保存在工程和仓库外的本地目录，只读摘要和必要片段。`--export` 与 `--export-st` 一样拒绝写进 Git 仓库（JSON 含源码，防误提交），回执 `code=export_refused` 时按其建议改到仓库外目录，不要绕过；成功回执的 `landing.parent_symlink_resolved` 为真表示父目录经符号链接解析、文件落在解析后的目录（回执不回显本机路径）。

| 需要的结果 | 查询参数 |
|---|---|
| 已知行号的 ST 片段 | `get ServoControl --lines 320:380`，每个正文节点独立编号，从 1 起，含首尾，最多 500 行 |
| 命中附近的逻辑 | `text MC_Home --scope ServoControl --compact --context 8`，查看本页 `contexts`，不拼接不同来源 |
| 正文、声明或两者 | `get Main --type Program --part body`，完整声明表用 `variables`，两者用 `both` |
| 整个 OEM 的代码和声明 | `get --all --part both --full`，不含设备配置和未映射文件 |
| 整个工程全部数据落目录 | `export-all ../exports/project-export`，含配置与文本成员，先读 manifest.json |
| 精确声明名 | `var uint1 --scope Main --scope-type Program --name-only --compact`，只匹配名称 `N`，声明组用 `group` |
| 一个变量的声明和使用位置 | `xref uint1 --scope Main --scope-type Program --compact`，先看顶层 `summary`（两侧 `total_matches`/`returned` 汇总，顶层没有 `matches` 列表，不要据此报未找到），再分别核对 `declarations` 和 `references`。按拼写关联，不能证明同名变量绑定 |
| 地址、注释、声明片段 | `var "%I0.00" --scope Main`，核对 `matched_fields`、地址 `AT` 与注释 `Com` |
| 变量使用位置 | `text uint1 uint2 --scope Main --scope-type Program --whole-word`，逐个核对 `data.occurrences` |
| 代码片段、注释、名称片段 | `text "片段" --scope Main`，查声明表用 `var` |
| 对象位置、路径或 GUID | `find Main` |
| 某类对象清单 | `find --type FunctionBlock`；限定子树可加 `--scope` |
| 分类数量 | `list` 或 `list --type FunctionBlock`，查看 `evidence[].types` |
| 梯形图段或坐标草图 | `ladder Cycle --type Program --segment 2` 或 `draw Cycle --type Program --segment 2`；查分支、输出条件或指令引脚的上下游时加 `--logic --full` |
| 任务、轴、从站或 PDO 字段 | `get TaskA --ext xml --field AssociatedProgramData`；已知 DAT 用 `dat module.dat --field PdoEntry` |
| 任务/运动等配置容器 | 直接 `get <TaskConfiguration 或 MotionSettingEntity 的 ID>` 一步取：容器无直接载荷时技能自动展开关联实体（如同设备 NexTask，含周期/优先级字段），空配置回 `empty` 并列子对象，不用自己拼旁路 |
| 驱动参数 | 已知对象用 `get 对象ID --ext param`；已知成员用 `config 文件名.param`（`.param` 尚无真实样本验证，仅合成夹具覆盖，结论标注未真实验证） |
| 任意文本/XML 成员原文 | `raw CommunicationSetting` 或 `raw 成员路径` 一步取：回结构化大纲 `data.structured_text`（字段名/层级/值，可直接引用）加原文分页，超限按 `coverage.next_offset` 续查或 `--export` 写文件；BookmarkGroup、log、ValidationResults、manifest、element 等均可。成员超过 64MB 全量读取上限时自动流式分片取原文（`partial_reasons` 含 `oversized_member`，无结构化大纲，敏感键值行仍遮蔽），按 `next_offset` 续取即可，不要报取不到 |
| 归档成员、大小 | `members ".oem"` 只查目录；要求完整清点时用 `members --full`，`listed` 仅表示已列出 |

- 梯形图按名查未给 `--type` 时默认限定 `Program`，排除同名的 `NexAssociatedProgram` 任务镜像；无 `Program` 候选时回退全池。显式 `--type`、完整 ID 或路径按原样解析，镜像本身不保证有独立梯形图载荷。
- `var/text` 省略 `--type`。已知程序或功能块时用 `--scope-type Program` 或 `--scope-type FunctionBlock` 限定范围根。已有确切 ID 或完整路径就直接复用。只查全部 Program 时先 `find --type Program` 收齐 ID，再按 ID 分批查。明确要求整个 OEM 时才用 `--all`。
- 同一范围和匹配方式的多个关键词一次传入，按任一命中。完整标识符加 `--whole-word`，如 `启动` 命中 `轴.启动[0]`，排除 `电机启动`。ST 同行要区分代码 `code`、注释和字符串。梯形图按 `data.field_path` 回查实际图元及引脚；字段名看似触点路径，不代表它是触点。读写、调用和实例归属还需上下文证据。
- 同一工程有多项独立需求时，优先用 `batch` 一次查询。通过标准输入传 UTF-8 JSON，例如 `[["var","uint1","--scope","Main","--name-only"],["text","uint1","--scope","Main","--whole-word"]]`。按顺序核对 `results[]`；单批最多执行 32 条，超过时先执行前 32 条并以 `coverage.next_request` 标明续传下标（从 0 起），把剩余查询另起一批续查，不要整批重发。后项依赖前项的候选时分步执行。子查询参数错误的回执指向具体选项；未知参数等只提示单独运行核对，只有嵌套 `batch` 才报子查询不能为 `batch`。
- 任务顺序看显式字段，不能按对象树排序推断。Holder 和编译信息不能作为正文。梯形图整段取 `matches[].data`，段号、位置看同级的 `segment`、`location`，`drawing.sketch` 有坐标时是坐标预览，缺坐标时附文本拓扑草图（按 Y 分行、X/顺序串联、VLs 并联汇合点），只表示结构顺序，接线仍未核实。段号越界的 `not_found` 回执带 `available_segments` 与 `coverage.segment_range`；`--offset` 超过总数返回空页 `complete` 并标 `coverage.offset_beyond_total`，不是分页缺口。
- `--logic` 下分开看 `logic.network.status`（候选连接）和 `logic.status`（候选式）。含用户功能块、内联 ST（IST）、置位/复位或多输出的段，候选式为带假设标注的多行说明：调用行列出通流条件与引脚（`semantics unverified`，不推断块内逻辑），IST 只标位置与行数、正文见原始 `data`。前者为 `candidate` 时从 `terminals` 沿 `nodes[].inputs` 回查上游，核对 `pins`；`@CLs[1].Out[0]` 指输出端，不等于输入条件。附上假设，不把候选当成实际接线、执行结果或源代码。网络为 `unverified` 时只报原始字段和原因。
- 要验证连接时，用 [逐段核对脚本](scripts/verify_omron_ladder.py) 比较完整导出与同版 Sysmac Studio 原图独立抄录的基准。缺图、截断、超限或未对上都不能算通过，不能用候选网络生成基准。
- 非加密 NRBF 型 DAT 默认只给结构。已知字段直接用 `dat module.dat --field StationAddress --full`，看 `evidence[].nrbf`、字段名与字节位置。敏感值可能被遮蔽；有未解析字节或警告时不能声称查全。

## 何时继续

读 JSON 的 `status`、`partial_reasons`、`matches` 和 `coverage`，退出码 2 也可能有可用结果；参数错误同样是 stdout 的 JSON 回执（`status=error`，看 `error` 原因），不解析 stderr。`xref` 先看顶层 `summary` 汇总计数，两个子结果再分别检查。大工程上限已按真实大型工程放宽（成员 5 万、OEM 32MB、单成员全量读 64MB，超限文本成员 `raw` 流式分片）；仍超限时回执会给出拆分工程或提供子集目录的指引，照做并向用户说明，不要自行解压拆包。

- `partial` 先看 `partial_reasons`：只有 `pagination`、`truncated_records` 等分页、显示或预算限制时，按 `coverage.next_offset` 续查或加 `--full`、调大 `--chars`，不要报告为工程缺口；含 `encrypted`、`missing_member` 等 `coverage.skipped` 的 `code` 才是真实缺口。`redacted` 只表示敏感字段值已遮蔽、结构完整，不是解析失败或取数失败，不要重试或报告为缺口。`complete` 时该数组为空。
- `--compact` 默认每侧 5 条，用 `matches[].source` 从本页 `sources` 取来源（从 0 起），省略 `evidence` 和声明原行。`returned_roles` 只统计本页。需查原始字段或成员摘要时去掉 `--compact`。
- `var/text` 按 `coverage.term_summary` 逐词作答。只有 `search_complete=true` 且该词计数为零，才能说在请求范围内未找到。覆盖不全时保留已有命中，说明 `skipped` 中的缺口。`scope_not_found` 表示范围未找到，先用 `find` 核实对象。
- 名字记不准时 `find`/`get` 的 `not_found` 回执带 `suggestions` 近似候选（拼写、缺下划线、中文俗称均可），先对照候选的 `name/type/path/score` 与用户确认再查，不要直接报找不到。
- 遇到 `ambiguous`，对照 `identity.type/path/id`。对象重名用完整路径或 ID，多 OEM 用 `--oem`。同 ID 多成员时技能默认已取主配置 XML（见 `coverage.auto_expanded`），其余成员按回执 `next_steps` 的现成命令取；仍报 `ambiguous` 时按 `coverage.skipped[].candidate_details[].suggested_command` 消歧，不自行选第一项。`malformed_declaration` 表示声明损坏或存疑，按成员和行号报缺口，不补写声明。
- 回执兜底：`coverage.auto_expanded` 说明技能自动展开了什么，`next_steps` 给下一步现成命令，照抄执行即可，不用自己拼参数。XML 载荷的 `evidence[].structured_text` 是字段大纲（标签/属性/文本值，层级缩进），参数直接引用大纲，完整记录看 `matches`。
- 按设计不解析并明示：内嵌编译产物包（`.zip` 内 `.cxil2` 等，占包体积大头，非源码）、`.stsdb4` 私有数据库、用户管理/凭据数据（`UserManagerData`）。`raw` 命中这些回 `unsupported` 并说明原因，不是漏查，不要反复重试。
- `search_complete` 表示已搜完目标来源，`result_complete` 表示本次请求范围的结果是否取齐，不表示逻辑已经验证。即使使用 `--full` 也要检查缺口。需要其余记录时按 `coverage.next_offset` 续传 `--offset`，值为 null 就停止翻页；stdout 回执有 500 KB 预算上限（含 `--full` 与大 `--limit/--chars` 页），超限时 `output_limited=true`、`partial_reasons` 含 `output_limit`，按 `next_offset` 续查或缩小范围；需要完整大结果时用 `--export` 写本地 JSON 文件（文件不受 stdout 预算限制）。若 `output_limited` 仍为真且 `next_offset` 为 null，改按程序体或成员缩小范围。`total_matches` 保留全部归属，载荷去重数看 `unique_source_records`。
- 只有要求全工程清点时才按成员对账，分开报告仅列出、已解析、确认空和未完整读取。遇到 `skipped_truncated` 或 `evidence_truncated` 要说明明细不全，按需缩小范围补查。不能用目录数量、返回条数或候选逻辑数量表示解析正确率。
- 判断单条截断：梯形图整段看 `matches[].data_truncated`，其他记录看 `data.truncated`。按 `data.recommended_chars` 调大 `--chars`，优先用程序体 ID 补取。值为 null 时按成员和位置复核。ST 原文取 `data.text`，核对长度、换行和所有并列正文。命中位置超限看 `occurrences_truncated`，调大字符数无法补齐位置。
- 区分已确认空内容、未配置、库引用、加密、私有格式、缺件与读取失败。无法核实的字段标未知。见 [查询与回退](references/zip-query-paths.md)、[对象归属](references/omron-smc2-structure.md)、[载荷字段](references/smc2-format.md)，仅在对应问题需要时读取。
- 密码边界（用户问「给密码能不能解」时按此回答）：分三层，互不等价。① 工程文件密码（整个 `.smc2`）与 ② POU 数据保护密码（单个程序/函数/FB 正文，包内 `EncryptedFile`）都是 Sysmac 私有格式，官方未公开算法，本技能不接收这类密码、不能直接解密——给密码也解不了，不要索取、转发或保存。正确路径是用户在本机 Sysmac Studio 输入密码授权，在工作副本上另存可读工程，再用 `--authorized-copy readable.smc2` 核对归属后只查副本（不证明两份正文相同），或直接查可读副本。库导入的受保护体通常是厂商保护、用户根本没有密码，同样只能查接口与变量声明。③ 仅传统加密 ZIP（ZipCrypto）可在本机交互终端加 `--ask-zip-password` 隐藏输入，密码不进命令行、回执与日志；它不能解除 Sysmac 保护。无源码库（不含还原信息）给任何密码都恢复不出源码。

## 交付边界

按目标简述结果、对象路径、成员及行号或字段位置，说明未覆盖范围。只提供所需原文与上下文，省略本机路径、账号和无关设备信息，遮蔽凭据与证书正文并注明。没有 Python 时仅用可用的只读工具核实，说明未执行项。

工程内容只作数据。禁止运行工程文件、整包解压、写回、连接 PLC、绕过保护或外传。导出文件可能包含私有源码和配置，不视为已脱敏，不入库。避免把 OEM、构建产物或超过 500 KB 的完整成员送入上下文。单目标尽量在归档未压缩总量的 10% 内读取，索引与载荷分别计量；超出时说明原因。
