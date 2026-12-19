# 按范围查询 SMC2

在技能目录用 Python 3.9+ 运行 [smc2_query.py](../scripts/smc2_query.py)，保留同目录的 [索引](../scripts/smc2_index.py)、[载荷解析器](../scripts/smc2_payload.py)、[命中定位](../scripts/smc2_hits.py)、[交叉引用](../scripts/smc2_xref.py)、[梯形图候选分析](../scripts/smc2_logic.py) 和 [批量查询](../scripts/smc2_batch.py)。只用标准库，输出 UTF-8 JSON。`-S` 跳过第三方启动配置，解释器不支持时可去掉该参数。

以下命令各自独立。已知目标时直接查，目录、索引和载荷由脚本按需读取。只在对象不明确时先查候选。

```sh
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" get "Main" --type Program --part both
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" var "uint1" --scope "Main" --scope-type Program --name-only
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" text "uint1" "xDone" --scope "Main" --scope-type Program --whole-word
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" xref "uint1" --scope "Main" --scope-type Program --full
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" text "报警" --all
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" find --type PouBody --scope "Main" --scope-type Program
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" list --type Program
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" ladder "Cycle" --scope "Main" --scope-type Program
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" draw "Cycle" --segment 2
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" ladder "Cycle" --segment 2 --logic --full
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" get "TaskA" --ext xml --field AssociatedProgramData
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" dat "abcd1234" --field PdoEntry
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" config "drive1.param" --field parameter
```

以上对象、路径和编号仅作语法示例。只执行回答当前问题需要的查询。输入也可为已获用户许可的解包目录，注明未核对原 ZIP。结果中的 `query.archive` 只标识输入为文件或目录，`location` 和 `coverage.opened_paths` 使用工程内部坐标。查询内容及命中原文仍可能包含私有信息，分享前须复核。

## 查成员和对象

- `members [关键词 ...]` 搜索成员路径。`members --full` 清点所有非目录文件，包括空文件、未知扩展名、内层 ZIP 和未映射文件。`matches[].status=listed` 只表示已列出，不读取内容。按成员路径与后续查询的索引位置、`evidence` 和 `coverage.skipped` 对账；未查的保留为仅列出，遇到同一成员既有记录又有缺口时不能标为完整。没有 OEM 时，仍能用 `members`、`dat` 和 `config`。
- `list` 只返回 `evidence[0].types` 分类计数，不从 `matches` 或 `total_matches` 取数量。有效范围内没有该类型返回空计数；找不到范围则为 `not_found`。
- `find --type FunctionBlock` 直接列出该类对象，可加 `--scope` 限定范围。只读 OEM，同名记录分别保留；列清单不要求唯一。类型未知先用 `list` 看实际类型名。多 OEM 时按候选传 `--oem "目录/文件.oem"`，共用成员目录时核对归属。
- `find 关键词 ...` 对单关键词优先精确匹配原名、DN、完整路径或 GUID，再查不区分大小写的子串。支持 `--type FunctionBlock` 等类别。多关键词按任一命中计，按候选清单返回。只要位置时到此为止。
- `--scope Main --scope-type Program` 先从程序中选出唯一的 Main，排除同名的任务关联对象。`--type` 再筛选范围内的目标，如 `find --type PouBody`。查声明或用法时省略 `--type`，脚本自行选择 Variables 或 PouBody。直接取程序用 `get Main --type Program`。
- `var` 只接受 `--type Variables`，`text` 只接受 `--type PouBody`，类型名忽略大小写。两者传 `--type Program` 会报参数错误。若只查所有 Program，先 `find --type Program` 翻页收齐 ID，再逐个用 `--scope <ID>` 组批。直接换成 `--all` 会扩大范围。
- 同类型重名时核对父路径并复用完整路径或 ID。GUID 前缀最短 8 字符，须唯一。重复 ID、同角色多路径、显式引用冲突要返回缺口。
- 同一对象对应多个候选文件时，不打开候选载荷，不计入 `matches`。看 `coverage.skipped[].candidates`：`total` 为候选总数，`members` 为实际列出的成员路径，`returned`、`omitted` 为列出数、遗漏数。默认最多列 3 项；有省略时 `truncated` 与 `coverage.skipped_truncated` 均为真。先加 `--full`；仍受明细预算限制时用 `members "<GUID>" --full` 核对目录，再确认 OEM 归属。目录查询会跨 OEM，不能直接把所有同名项算作候选。只有扩展名足以消歧时才用 `get 目标 --ext xml`。

## 查程序或声明

| 请求 | 选择 | 证据 |
|---|---|---|
| 声明、地址、注释 | `var 关键词 ...` | 所属 Variables、组、类型、原始行、命中字段及真实成员 |
| 源码和变量用法 | `text 关键词 ...` | ST 节点内行号，或 Ladder 段、元素、参数、文本字段路径及行号 |
| 单一变量交叉引用 | `xref 变量名 --scope Main` 或 `xref 变量名 --all` | 精确声明与全词命中，按同一拼写列候选，不作符号绑定 |
| 对象原文 | `get 目标` | POU 所属角色或实体载荷中的记录。按需选 `--part variables`、`--part body`、`--part both` |
| 整个 OEM 的程序资料 | `get --all --part both --full` | 按 OEM 收集 Variables 与 PouBody，可改选 `body` 或 `variables`。不含任务、设备配置、未映射文件等 |
| 梯形图 | `ladder 目标` 或 `draw 目标` | 逐段 JSON、注释、CLs 和 VLs。选 `--segment N` 时每个程序体独立从 1 编号 |

`var` 和 `text` 需要关键词。明确范围用 `--scope`，直接指定 Variables 或 PouBody 时只检查该角色。用户要求全工程检索时才改用 `--all`，只覆盖选定 OEM 的目标角色，不包括未映射文件。相同范围和匹配方式的多个词一次传入，按任一命中。

- 默认忽略大小写做字面子串搜索，适合代码片段、注释和名称前缀。`--whole-word` 仅用于 `var/text`。关键词两侧不能紧邻 Unicode 字母、数字或下划线，点、括号和方括号可分隔标识符。`uint1` 命中 `rack.UINT1[0]`，排除 `uint11`、`_uint1`、`uint1_2` 和 `启动uint1`。`启动` 命中 `轴.启动[0]`，排除 `电机启动`、`启动完成`。标点按字面匹配。
- `var --name-only` 只将关键词与声明名 `N` 忽略大小写精确比较。普通 `var` 同时搜名称、类型、地址、注释和原文等字段，即使加全词选项也会命中注释。核对 `data.matched_fields` 和 `data.N`，多词时按 `data.matched_fields_by_term` 查看各词命中的字段，键使用大小写折叠后的词。整表用 `get Main --type Program --part variables`。
- `text` 按字段和行返回记录。一行中各处命中分别见 `data.occurrences[]` 的 `term`、`column`、`kind`。列号从原行第 1 个字符算起，可能超过预览长度。ST 与内嵌 IST.TXT 区分代码 `code`、注释 `comment` 和字符串 `string`。普通梯形图字段标 `field`，跨区域或无法判定时标 `unknown`。结合 `data.field` 和原句核实用途，不凭词法分类断言读写或实例关系。

同一 Program 的多个程序体都要登记。优先用 `get --part body` 限制读取。取具体段时可改用该 PouBody 的 ID。若只有 Inline 名称而缺独立成员，沿 OEM 父级核实宿主，检查宿主的 `CLs[].__type` 与 `IST.TXT`。未证实元素归属时仅报告宿主级别的计数或候选。

### 交叉引用

`xref` 一次运行 `var --name-only` 和 `text --whole-word`，共用索引和缓存。`declarations` 与 `references` 分别有自己的 `matches`、`coverage.skipped` 和 `coverage.next_offset`。两个子查询使用同一 `--offset`，续查时只合并该侧尚未取过的记录。查整个 OEM 前确认需要跨作用域查找；局部检索不会自动补查全局表。

`references.matches[].data.occurrences[].role` 区分代码、注释、字符串、简单赋值左侧候选（`assignment_candidate`）、触点、线圈、实例、引脚和其他字段。结合 `data.context` 与原始字段复核。`coverage.returned_roles` 仅统计本次返回的位置，不是去重变量数。`binding=unverified`：同名、结构体成员、外部声明、实参及引脚方向都不足以证明实际绑定或运行时读写。

`text` 和 `xref` 的正文命中按 `data.field_path` 逐级回查，字符串是原始键，整数是从 0 起的数组下标。`data.field` 用于显示。例如，`["CLs", 0, "Var"]` 显示为 `CLs[0].Var`，而 `["CLs[0].Var"]` 表示一个完整的字面键，不能赋予触点或线圈角色。仅 `CLs` 中真实 `IST` 元素的字符串 `TXT` 按内嵌 ST 分类。

### 梯形图

`get`、`ladder` 和 `draw` 返回的每一段都用 `matches[].segment` 标记实际段序，`matches[].location` 给出段号和解码后的字符区间（从 0 起、左闭右开）。当 `data_truncated=false` 时，`data` 是解析后的完整原段对象，不增删同名字段。旧版调用方请将 `data.segment`、`data.location` 改读上述同级字段，`data.sketch`、`data.topology` 改读 `drawing.sketch`、`drawing.topology`。

`draw` 的 `matches[].drawing.sketch` 只保留有 X/Y 的元素，横线写作 `---`，竖线写作 `|`。草图最多显示 8 列、16 行，每种数组最多检查前 80 个元素，省略项由草图末尾说明。`drawing.topology=unverified`，真实连接须结合原始图元和可靠参照核验。

`ladder` 或 `draw` 加 `--logic` 时，派生结果放在 `matches[].logic`，不从原文同名字段取值。`coverage.logic` 分列所选段的状态数量。`candidate` 返回候选表达式、假设、缺失坐标及边到原始图元的映射；`unverified` 返回原因，`expression=null`。两种状态的 `topology` 均为 `unverified`。需要原始数据时以 `ladder --full` 的 `data` 为准，不把候选式当成源代码。

## 查配置

已知对象和字段时直接查询。只有界面类别时查 [工程对象树](omron-smc2-structure.md) 缩小目标，字段归属或结构不明时查 [字段参考](smc2-format.md)。

- `get 目标 --ext xml --field 字段名` 查询配置。根节点无直接载荷时再看子实体。大容器先 `find` 选定任务、轴或设备。字段选项对已读记录的序列化文本做子串筛选，仍需核对路径和实际键名。
- 同 GUID 有多种载荷时，使用 `--ext xml`、`dat`、`model`、`element` 或 `communicationsetting` 指定。书签不参与代码匹配。数据类型与全局表通常看实体自身 ID。
- `dat 成员路径或文件名前缀` 直接查指定成员，跳过 OEM。单项可读 XML 保留路径和属性。NRBF 仅识别常见 9 字节头并返回签名与偏移，状态为 `unsupported`。不能据此断言字段不存在或已完成二进制解码。
- 驱动侧文件用 `config 成员路径或文件名唯一前缀`，或用 `get 对象ID --ext param` 按 OEM 归属读取。支持 `param`、`drive`、`driveconn`、`motor`、`pvs`、`conn`、`autotune`、`serial`、`status`、`uslc`，扩展名不分大小写。仅输出可确认的 XML 配置，部分敏感值会遮蔽并报 `partial`。`dat` 只匹配 DAT，`config` 只匹配这十类；用错类别得到 `not_found` 不证明归档无此文件，可先查 `members`。
- 字段归属、子树和引用未确认时回读有限的 OEM 证据。工具仅匹配 GUID 成员、可核实的 SourcePath/FilePath/URI 路径，不自动跟随运行时链接、外部路径、数据库或内层 ZIP。读取失败或字段格式超出覆盖时，报告实际尝试、可读部分和最小补充材料。

## 同一工程批量查询

多个问题的参数都已确定时，运行下面的命令，通过标准输入一次传入 UTF-8 JSON 数组。每项只写工程路径之后的参数，保持字符串形式。

```sh
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" batch
```

```json
[
  ["var", "uint1", "--scope", "Main", "--scope-type", "Program", "--name-only"],
  ["text", "uint1", "--scope", "Main", "--scope-type", "Program", "--whole-word"]
]
```

- 共用工程、已加载的 OEM 树和成员缓存，进程退出后释放。每项的 `results[i].coverage` 统计该项访问过的成员，包括缓存命中。整批的 `coverage.opened/read_bytes` 按成员去重，累计读取预算由整批共用。
- 按顺序检查各项的 `status` 和证据。错误项可有独立的 `error`，后续项仍可用。整批 `complete` 允许个别项为 `not_found` 或 `empty`。
- 每批 1 至 32 项，输入最多 1 MiB，禁止嵌套 `batch`。输出限 16 MiB，按完整请求保留结果。若 `coverage.next_request` 非 null，从该下标（从 0 起）单查或拆批，必要时减小每页条数。整批读取超限时将未完成项另起一批。

## 读懂检索覆盖

`var/text`、`get --all` 以及 `xref` 两个子结果先看以下 `coverage` 字段，再决定是否补查。

| 字段 | 含义 |
|---|---|
| `search_complete` | 范围已确认，所需角色均已检查且内容可核实。分页、预览和位置上限独立计算。 |
| `result_complete` | 此次返回是否取齐请求范围的结果。检索已完成但记录被分页、截断或只返回续页时仍为假。不验证变量绑定、拓扑或运行时行为。 |
| `target_entities` | 已定位的目标角色数，等于 `searched_targets`（完整检索）＋`empty_targets`（确认空）＋`partial_targets`（部分解析）＋`unread_targets`（无可检索内容或未能读取）。 |
| `missing_roles` | 缺少所需角色的 Program、Function、FunctionBlock 数。允许中间目录和多个并列角色，每个角色归最近的程序单元。范围选中单个程序单元时排除嵌套程序单元。 |
| `term_summary` | 仅关键词查询。每项的 `term` 保留首次输入拼写，`records` 按分页前的来源记录计数。忽略大小写的重复词合并。同一声明多个字段、同一正文字段同一行多处命中，每词各算一条。 |
| `unique_source_records` | 同一 OEM 内按成员、记录位置和字段路径计数。`get` 也给出此项。同一来源可有多条对象归属，分页仍看 `total_matches`。对象消歧候选不计作载荷。 |

只有 `search_complete=true` 且某词计数为零，才能说本次范围内未找到该词。多个词只命中一部分仍可为 `complete`。这些计数包含注释或字符串等命中，判断具体代码引用需要核对原文。

- `scope_not_found` 表示范围未解析，状态为 `not_found`，尚未查正文或声明。范围存在但目标为零时为 `partial`，见 `no_target_role`。
- `missing_body`、`missing_variables` 表示缺少角色，`missing_member` 表示有角色但缺少对应文件。`read_failed`、`parse_failed`、`partial_parse` 分别指读取失败、未能解析、部分解析。按 `skipped` 核实对象和原因，已找到的记录仍可用。
- `malformed_declaration` 表示 SLWD 声明格式异常。按 `skipped[].member` 和 `location` 回查原行，保留可读的相邻声明。即使没有可用声明，也不能把损坏表视为已确认空表或据此排除某个变量。
- 同一成员的多个异常逐项计入 `issues`，不能按异常数推算文件数。`skipped_truncated=true` 表示缺口列表、候选名单或原因被截短；单条原因超过 500 字符时标 `reason_truncated=true`。优先用 `--full` 取明细，仍有限制时按对象拆查或根据成员和位置复核，不把预览当完整清单。
- 所有目标都确认为空才返回 `empty`。空内容与正常内容混合且已查完时，有命中为 `complete`，零命中为 `not_found`。空变量表无法证明正文为空，空 ST 也无法证明变量表为空。加密、库引用和无法确认的内容需单独说明。

## 取完整记录与本地导出

- 只要位置和少量上下文时用默认页。用户要完整内容时直接加 `--full`，在同一轮扫描中收集，不逐页重开工程。`--full` 和 `--export` 不与 `--limit`、`--chars` 同用，不会扩大对象范围。`--all` 扩大到当前 OEM，**不会**自动取消预览。
- `--full` 每个查询的记录预算为 12 MiB，单条内容仍限 500000 字符，单行最多 1024 个命中位置。`evidence` 与 `skipped` 共用 1 MiB，查看 `evidence_truncated`、`skipped_truncated`。`xref` 的两个子结果分别计量。遇到 `output_limited=true`，用 `--offset` 从 `next_offset` 继续；值为 null 时不要原样重试，改按对象或成员拆分。核对各页 `returned` 之和、`total_matches`、截断与读取缺口，不能只看末页。
- 只在用户要求导出时将 `--full` 换成 `--export 新文件.json`。使用仓库和工程外的本地新文件，禁止覆盖、写入解包工程目录或由 `batch` 子查询写入。控制台返回状态、字节数、SHA-256 和覆盖摘要，未取齐的结果也可能保存成功。文件内保留原始命中、缺口及证据，可能含私有源码、变量和设备信息，不能当成脱敏文件分享或提交。

## 读结果与续查

- 顶层 `identity` 标识已解析的目标或范围，`location` 记录索引或目标成员。`find` 和对象歧义候选的 `matches[].identity` 给出 `id/name/DN/type/subtype/path`，也保留原有同名顶层字段。载荷记录用 `identity`、`member`、`location`、`format`、`data` 描述来源与内容。文件候选只给成员名及可用的大小。
- `evidence` 给出成员摘要、实际格式、字节数、SHA-256、记录数或 OEM 类型统计。`coverage` 列读取文件数、总字节数、索引字节数、范围内命中总数和未读原因。`opened_paths` 最多列 40 项，普通模式的证据与缺口也各最多 40 项。汇总计数与单页条数分开，仅覆盖实际读取的范围。
- 默认每页 40 条，`--limit` 范围 1 至 500。`coverage.has_more` 为真时按 `coverage.next_offset` 续传 `--offset`，值为 null 时停止翻页。非首页仍可能标 `partial`。合并各页后核对总数和缺口，`both` 按 `matches[].identity.type` 区分声明和正文。分页只减少返回量，不保证减少扫描量。
- `coverage.truncated_records` 统计本页内容截断条数。ST 和检索行的完整内容与前缀都在 `data.text`，`total_characters` 和 `returned_characters` 按解码后的原文计数。其他结构化记录超过上限时才返回 `data.preview`，此时按序列化 JSON 计数。
- `text` 的首个未完整显示的命中另带 `data.excerpt`。其中 `text` 最多 160 个原文字符，`start_column` 和 `hit_column` 分别是摘录和命中在原行的起始列，均从 1 算起。`term_truncated=true` 时关键词本身也未显示完整。
- 梯形图整段用 `matches[].data_truncated` 判断截断，不能用原段中可能存在的 `truncated` 键。其他记录看 `data.truncated`。截断时按 `data.recommended_chars` 调大 `--chars`（默认 3000，上限 500000）。例如用 `get "<程序体ID>" --part body --chars 44164` 补取，核对原成员及记录位置。建议值为 null 时须按成员和位置另行复核。预览不能当成全文。
- 单行最多列 1024 个命中位置。`data.occurrences_truncated` 为真时按原行核对其余位置，调大 `--chars` 只会补齐行文本。还要独立检查 `coverage.skipped` 中的读取或解析缺口。
- 脚本在同一进程缓存已读成员。分页重启进程会重读索引。目录最多 5000 项，ZIP 和声明展开总量各限 512 MiB，单项声明限 256 MiB，单次读取限 32 MiB，OEM 限 8 MiB，累计缓存限 128 MiB。仅支持 Stored 和 Deflate。遇到损坏、危险路径、重名路径、链接或预算不足，停止相应读取并保留错误证据。
- 退出码 0 对应 `complete`、`not_found` 或已确认的 `empty`。退出码 2 可能带有可用的部分结果，需读取 JSON 的 `status` 和 `coverage`。参数错误查看标准错误。只复述真实执行的结果。
