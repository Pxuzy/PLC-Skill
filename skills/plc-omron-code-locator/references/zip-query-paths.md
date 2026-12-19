# 按范围查询 SMC2

在技能目录用 Python 3.9+ 运行 [smc2_query.py](../scripts/smc2_query.py)，保留同目录的 [索引](../scripts/smc2_index.py)、[载荷解析器](../scripts/smc2_payload.py)、[命中定位](../scripts/smc2_hits.py) 和 [批量查询](../scripts/smc2_batch.py)。只用标准库，输出 UTF-8 JSON。`-S` 跳过第三方启动配置，解释器不支持时可去掉该参数。

以下命令各自独立。已知目标时直接查，目录、索引和载荷由脚本按需读取。只在对象不明确时先查候选。

```sh
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" get "Main" --type Program --part both
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" var "uint1" --scope "Main" --scope-type Program --name-only
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" text "uint1" "xDone" --scope "Main" --scope-type Program --whole-word
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" text "报警" --all
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" find --type PouBody --scope "Main" --scope-type Program
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" list --type Program
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" ladder "Cycle" --scope "Main" --scope-type Program
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" draw "Cycle" --segment 2
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" get "TaskA" --ext xml --field AssociatedProgramData
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" dat "abcd1234" --field PdoEntry
```

以上对象、路径和编号仅作语法示例。只执行回答当前问题需要的查询。输入也可为已获用户许可的解包目录，注明未核对原 ZIP。结果中的 `query.archive` 只标识输入为文件或目录，`location` 和 `coverage.opened_paths` 使用工程内部坐标。查询内容及命中原文仍可能包含私有信息，分享前须复核。

## 查成员和对象

- `members [关键词 ...]` 在目录路径中搜索，省略关键词才列全部文件。包含未知扩展名和辅助文件。查成员位置、大小时无需加载 OEM。没有 OEM 时，仍能用 `members` 和 `dat`。
- `list` 只返回 `evidence[0].types` 分类计数，不从 `matches` 或 `total_matches` 取数量。有效范围内没有该类型返回空计数；找不到范围则为 `not_found`。
- `find --type FunctionBlock` 直接列出该类对象，可加 `--scope` 限定范围。只读 OEM，同名记录分别保留；列清单不要求唯一。类型未知先用 `list` 看实际类型名。多 OEM 时按候选传 `--oem "目录/文件.oem"`，共用成员目录时核对归属。
- `find 关键词 ...` 对单关键词优先精确匹配原名、DN、完整路径或 GUID，再查不区分大小写的子串。支持 `--type FunctionBlock` 等类别。多关键词按任一命中计，按候选清单返回。只要位置时到此为止。
- `--scope Main --scope-type Program` 先从程序中选出唯一的 Main，排除同名的任务关联对象。`--type` 再筛选范围内的目标，如 `find --type PouBody`。查声明或用法时省略 `--type`，脚本自行选择 Variables 或 PouBody。直接取程序用 `get Main --type Program`。
- `var` 只接受 `--type Variables`，`text` 只接受 `--type PouBody`，类型名忽略大小写。两者传 `--type Program` 会报参数错误。若只查所有 Program，先 `find --type Program` 翻页收齐 ID，再逐个用 `--scope <ID>` 组批。直接换成 `--all` 会扩大范围。
- 同类型重名时核对父路径并复用完整路径或 ID。GUID 前缀最短 8 字符，须唯一。重复 ID、同角色多路径、显式引用冲突要返回缺口。

## 查程序或声明

| 请求 | 选择 | 证据 |
|---|---|---|
| 声明、地址、注释 | `var 关键词 ...` | 所属 Variables、组、类型、原始行、命中字段及真实成员 |
| 源码和变量用法 | `text 关键词 ...` | ST 节点内行号，或 Ladder 段、元素、参数、文本字段路径及行号 |
| 对象原文 | `get 目标` | POU 所属角色或实体载荷中的记录。按需选 `--part variables`、`--part body`、`--part both` |
| 梯形图 | `ladder 目标` 或 `draw 目标` | 逐段 JSON、注释、CLs 和 VLs。选 `--segment N` 时每个程序体独立从 1 编号 |

`var` 和 `text` 需要关键词。明确范围用 `--scope`，直接指定 Variables 或 PouBody 时只检查该角色。用户要求全工程检索时才改用 `--all`，只覆盖选定 OEM 的目标角色，不包括未映射文件。相同范围和匹配方式的多个词一次传入，按任一命中。

- 默认忽略大小写做字面子串搜索，适合代码片段、注释和名称前缀。`--whole-word` 仅用于 `var/text`。关键词两侧不能紧邻 Unicode 字母、数字或下划线，点、括号和方括号可分隔标识符。`uint1` 命中 `rack.UINT1[0]`，排除 `uint11`、`_uint1`、`uint1_2` 和 `启动uint1`。`启动` 命中 `轴.启动[0]`，排除 `电机启动`、`启动完成`。标点按字面匹配。
- `var --name-only` 只将关键词与声明名 `N` 忽略大小写精确比较。普通 `var` 同时搜名称、类型、地址、注释和原文等字段，即使加全词选项也会命中注释。核对 `data.matched_fields` 和 `data.N`，多词时按 `data.matched_fields_by_term` 查看各词命中的字段，键使用大小写折叠后的词。整表用 `get Main --type Program --part variables`。
- `text` 按字段和行返回记录。一行中各处命中分别见 `data.occurrences[]` 的 `term`、`column`、`kind`。列号从原行第 1 个字符算起，可能超过预览长度。ST 与内嵌 IST.TXT 区分代码 `code`、注释 `comment` 和字符串 `string`。普通梯形图字段标 `field`，跨区域或无法判定时标 `unknown`。结合 `data.field` 和原句核实用途，不凭词法分类断言读写或实例关系。

同一 Program 的多个程序体都要登记。优先用 `get --part body` 限制读取。取具体段时可改用该 PouBody 的 ID。若只有 Inline 名称而缺独立成员，沿 OEM 父级核实宿主，检查宿主的 `CLs[].__type` 与 `IST.TXT`。未证实元素归属时仅报告宿主级别的计数或候选。

`draw` 的坐标草图只保留有 X/Y 的元素，横线写作 `---`，竖线写作 `|`。草图最多显示 8 列、16 行，每种数组最多检查前 80 个元素，省略项由草图末尾说明。原始记录仍按页输出。真实连接须结合原始图元和可靠参照核验。

## 查配置

已知对象和字段时直接查询。只有界面类别时查 [工程对象树](omron-smc2-structure.md) 缩小目标，字段归属或结构不明时查 [字段参考](smc2-format.md)。

- `get 目标 --ext xml --field 字段名` 查询配置。根节点无直接载荷时再看子实体。大容器先 `find` 选定任务、轴或设备。字段选项对已读记录的序列化文本做子串筛选，仍需核对路径和实际键名。
- 同 GUID 有多种载荷时，使用 `--ext xml`、`dat`、`model`、`element` 或 `communicationsetting` 指定。书签不参与代码匹配。数据类型与全局表通常看实体自身 ID。
- `dat 成员路径或文件名前缀` 直接查指定成员，跳过 OEM。单项可读 XML 保留路径和属性。NRBF 仅识别常见 9 字节头并返回签名与偏移，状态为 `unsupported`。不能据此断言字段不存在或已完成二进制解码。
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

`var/text` 先看以下 `coverage` 字段，再决定是否补查。

| 字段 | 含义 |
|---|---|
| `search_complete` | 范围已确认，所需角色均已检查且内容可核实。分页、预览和位置上限独立计算。 |
| `target_entities` | 已定位的目标角色数，等于 `searched_targets`（完整检索）＋`empty_targets`（确认空）＋`partial_targets`（部分解析）＋`unread_targets`（无可检索内容或未能读取）。 |
| `missing_roles` | 缺少所需角色的 Program、Function、FunctionBlock 数。允许中间目录和多个并列角色，每个角色归最近的程序单元。范围选中单个程序单元时排除嵌套程序单元。 |
| `term_summary` | 每项的 `term` 保留首次输入拼写，`records` 按分页前的来源记录计数。忽略大小写的重复词合并。同一声明多个字段、同一正文字段同一行多处命中，每词各算一条。 |
| `unique_source_records` | 同一 OEM 内按成员、记录位置和字段路径计数。`get` 也给出此项。同一来源可有多条对象归属，分页仍看 `total_matches`。对象消歧候选不计作载荷。 |

只有 `search_complete=true` 且某词计数为零，才能说本次范围内未找到该词。多个词只命中一部分仍可为 `complete`。这些计数包含注释或字符串等命中，判断具体代码引用需要核对原文。

- `scope_not_found` 表示范围未解析，状态为 `not_found`，尚未查正文或声明。范围存在但目标为零时为 `partial`，见 `no_target_role`。
- `missing_body`、`missing_variables` 表示缺少角色，`missing_member` 表示有角色但缺少对应文件。`read_failed`、`parse_failed`、`partial_parse` 分别指读取失败、未能解析、部分解析。按 `skipped` 核实对象和原因，已找到的记录仍可用。
- 所有目标都确认为空才返回 `empty`。空内容与正常内容混合且已查完时，有命中为 `complete`，零命中为 `not_found`。空变量表无法证明正文为空，空 ST 也无法证明变量表为空。加密、库引用和无法确认的内容需单独说明。

## 读结果与续查

- 顶层 `identity` 标识已解析的目标或范围，`location` 记录索引或目标成员。`find` 和对象歧义候选的 `matches[].identity` 给出 `id/name/DN/type/subtype/path`，也保留原有同名顶层字段。载荷记录用 `identity`、`member`、`location`、`format`、`data` 描述来源与内容。文件候选只给成员名及可用的大小。
- `evidence` 给出成员摘要、实际格式、字节数、SHA-256、记录数或 OEM 类型统计。`coverage` 列读取文件数、总字节数、索引字节数、范围内命中总数和未读原因。打开的路径、证据与缺口列表各最多 40 项，汇总计数与单页条数分开。仅覆盖实际读取的范围。
- 默认每页 40 条，`--limit` 范围 1 至 500。`coverage.has_more` 为真时按 `coverage.next_offset` 续传 `--offset`，值为 null 时停止翻页。非首页仍可能标 `partial`。合并各页后核对总数和缺口，`both` 按 `matches[].identity.type` 区分声明和正文。分页只减少返回量，不保证减少扫描量。
- `coverage.truncated_records` 统计本页内容截断条数。ST 和检索行的完整内容与前缀都在 `data.text`，`total_characters` 和 `returned_characters` 按解码后的原文计数。其他结构化记录超过上限时才返回 `data.preview`，此时按序列化 JSON 计数。
- `text` 的首个未完整显示的命中另带 `data.excerpt`。其中 `text` 最多 160 个原文字符，`start_column` 和 `hit_column` 分别是摘录和命中在原行的起始列，均从 1 算起。`term_truncated=true` 时关键词本身也未显示完整。
- 单条 `data.truncated` 为真时，按 `data.recommended_chars` 调大 `--chars`（默认 3000，上限 500000）。例如用 `get "<程序体ID>" --part body --chars 44164` 补取，核对原成员及记录位置。建议值为 null 时须按成员和位置另行复核。预览不能当成全文。
- 单行最多列 1024 个命中位置。`data.occurrences_truncated` 为真时按原行核对其余位置，调大 `--chars` 只会补齐行文本。还要独立检查 `coverage.skipped` 中的读取或解析缺口。
- 脚本在同一进程缓存已读成员。分页重启进程会重读索引。目录最多 5000 项，ZIP 和声明展开总量各限 512 MiB，单项声明限 256 MiB，单次读取限 32 MiB，OEM 限 8 MiB，累计缓存限 128 MiB。仅支持 Stored 和 Deflate。遇到损坏、危险路径、重名路径、链接或预算不足，停止相应读取并保留错误证据。
- 退出码 0 对应 `complete`、`not_found` 或已确认的 `empty`。退出码 2 可能带有可用的部分结果，需读取 JSON 的 `status` 和 `coverage`。参数错误查看标准错误。只复述真实执行的结果。
