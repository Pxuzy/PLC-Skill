# 按范围查询 SMC2

在技能目录用 Python 3.9+ 运行 [smc2_query.py](../scripts/smc2_query.py)，保留整个 `scripts/` 目录。只用标准库，输出 UTF-8 JSON。`-S` 跳过第三方启动配置，解释器不支持时可去掉该参数。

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
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" draw "Cycle" --type Program --segment 2
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" ladder "Cycle" --type Program --segment 2 --logic --full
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

被任务调度的梯形图程序通常另有同名 `NexAssociatedProgram` 镜像。`ladder`/`draw` 按名查且未给 `--type` 时默认限定 `Program`，无 `Program` 候选时回退全池并保持原有 `ambiguous`/`not_found` 语义；显式 `--type`、完整 ID 或完整路径不受影响，镜像本身不保证有独立梯形图载荷。同名 `Program` 之间仍为 `ambiguous`。

`get`、`ladder` 和 `draw` 返回的每一段都用 `matches[].segment` 标记实际段序，`matches[].location` 给出段号和解码后的字符区间（从 0 起、左闭右开）。当 `data_truncated=false` 时，`data` 是解析后的完整原段对象，不增删同名字段。旧版调用方请将 `data.segment`、`data.location` 改读上述同级字段，`data.sketch`、`data.topology` 改读 `drawing.sketch`、`drawing.topology`。

`draw` 的 `matches[].drawing.sketch` 只保留有 X/Y 的元素，横线写作 `---`，竖线写作 `|`。草图最多显示 8 列、16 行，每种数组最多检查前 80 个元素，省略项由草图末尾说明。`drawing.topology=unverified`，真实连接须结合原始图元和可靠参照核验。

只查原段无需 `--logic`。要追踪某个输出，优先 `ladder "<程序体ID>" --segment 2 --logic --full`。`ladder` 和 `draw` 的派生结果都在 `matches[].logic`。整段原文被截短时不返回网络或草图，先补取原段。

| 检查项 | 含义 |
|---|---|
| `logic.network.status` | `candidate` 表示在列明的假设下能构建通流关系；`unverified` 时看 `reason`，不补连线。 |
| `logic.status` | 仅表示是否有普通单线圈的候选 ST 表达式。即使 `expression=null`，仍可能有候选网络。 |
| `coverage.network`、`coverage.logic` | 分别统计符合筛选的全部段在上述两类分析中的状态，分页前计数；不是正确率。`logic.topology` 始终为 `unverified`。 |

候选网络先看 `terminals`（末端线圈或指令），按 `nodes[].field` 找到对应 `CLs` 项，再沿 `inputs` 逆查直接上游。`condition` 是进入该节点的候选通流条件，左母线起点用 `TRUE` 表示假设供电，不是在线状态。`signal` 表示流向下游的候选信号。`edges` 指回横向图元与竖线；`assumptions` 和 `missing_coordinates` 必须随结论说明。

例如“比较 → TON → MOVE”中，沿 MOVE 的 `condition` 找到 `@CLs[1].Out[0]`，按 TON 节点 `pins` 核实这是 Q，再看 `instance`、PT 和 TON 的输入条件。不能把比较为真直接说成 MOVE 已执行，也不能把 ET 的空值说成零。`@` 是脚本的端子引用，不是工程源码。比较项 `predicate` 的左右操作数指向原始输入引脚，不执行运算。

### 与原始梯形图逐段核对

只在有同版 Sysmac Studio 图纸、完整截图或独立基准时验证。用户允许导出后，把下例 JSON 路径换成仓库和工程之外的本地新文件。输出模板到标准输出，请将其另存为 UTF-8 的 `reference.json`。

```sh
python -B -S -X utf8 scripts/smc2_query.py demo.smc2 ladder Cycle --type Program --logic --export actual.json
python -B -S -X utf8 scripts/verify_omron_ladder.py actual.json --template
python -B -S -X utf8 scripts/verify_omron_ladder.py actual.json reference.json
```

1. 模板顺序对应 `actual.json` 的 `matches`，保留成员摘要、程序体内段号和原段摘要。用原始 `data.CLs` 对应图元，核实界面段号起点，不能把跨程序体的序号当段号。
2. 按图独立填写 `source` 为 `sysmac-studio`。每段的 `inputs[i]` 是第 i 个图元的直接上游下标列表，左母线用空列表；`terminals` 是末端下标列表。下标从 0 起，包含横线。例如触点 0 直连线圈 1 时填 `"inputs":[[],[0]],"terminals":[1]`。不要从脚本的 `logic` 或草图反填。缺图保留两个 null。
3. [核对脚本](../scripts/verify_omron_ladder.py) 用 `actual`、`reference` 给出从 1 起的结果和基准序号。退出码 0 表示请求范围逐段相符；1 表示存在缺图、待填、版本变化、无法推断、差异或额外基准；2 表示输入无效（包括分页、截断、缺件或单文件超过 20 MiB）。差异看 `inputs_differ` 和 `terminals_differ`。核验不证明基准来源、引脚值、指令内部语义或在线状态。

## 查配置

已知对象和字段时直接查询。只有界面类别时查 [工程对象树](omron-smc2-structure.md) 缩小目标，字段归属或结构不明时查 [字段参考](smc2-format.md)。

- `get 目标 --ext xml --field 字段名` 查询配置。配置容器（`TaskConfiguration`、`MotionSettingEntity` 等）直接 `get <ID>` 一步取：无直接载荷时技能自动展开关联实体（如同设备 `NexTask` 的周期/优先级字段）或子对象载荷，空配置回 `empty` 并列子对象，展开说明看 `coverage.auto_expanded`，下一步命令看 `next_steps`。字段选项对已读记录的序列化文本做子串筛选，仍需核对路径和实际键名。XML 载荷的 `evidence[].structured_text` 为字段大纲（标签/属性/文本值），可直接引用参数。
- 同 GUID 有多种载荷时默认取主配置 XML，其余成员按 `next_steps` 现成命令取；也可显式用 `--ext xml`、`dat`、`model`、`element` 或 `communicationsetting` 指定。书签不参与代码匹配。数据类型与全局表通常看实体自身 ID。
- 任意文本/XML 成员用 `raw 成员名或路径` 一步取原文：`data.structured_text` 为结构化大纲，`data.text` 为原文分页（字符偏移续查，`--export` 写完整 JSON）。BookmarkGroup、log、ValidationResults、CommunicationSetting、manifest、element、NexBuild* 等均可。内嵌编译产物包、`.stsdb4`、用户管理/凭据数据按设计不解析，`raw` 回 `unsupported` 并明示原因，不是漏查。
- `dat 成员路径或文件名唯一前缀` 跳过 OEM。可读 XML 保留路径和属性。NRBF 默认返回结构；查值用 `dat module.dat --field StationAddress --full` 或 `get 对象ID --ext dat --field CycleUnit_`。NRBF 按类名或字段名做不区分大小写的子串筛选，不搜索值；附加 XML 匹配标签名或属性名。类名命中不展开整个对象，头部只作证据，不计作字段命中。
- 核对 `object_id`、`field`、`location` 及引用值的 `value_location`。值被遮蔽看 `redacted`。查看 `evidence[].nrbf` 中的对象数、流末端、附加 XML 和未解析字节；仅识别签名是 `unsupported`，已读部分有缺口是 `partial`。详见 [二进制支持范围](smc2-format.md#nrbf内层-zip-和私有数据)。
- 驱动侧文件用 `config 成员路径或文件名唯一前缀`，或用 `get 对象ID --ext param` 按 OEM 归属读取。支持 `param`、`drive`、`driveconn`、`motor`、`pvs`、`conn`、`autotune`、`serial`、`status`、`uslc`，扩展名不分大小写。仅输出可确认的 XML 配置，部分敏感值会遮蔽并报 `partial`。`dat` 只匹配 DAT，`config` 只匹配这十类；用错类别得到 `not_found` 不证明归档无此文件，可先查 `members`。
- 字段归属、子树和引用未确认时回读有限的 OEM 证据。工具仅匹配 GUID 成员、可核实的 SourcePath/FilePath/URI 路径，不自动跟随运行时链接、外部路径、数据库或内层 ZIP。读取失败或字段格式超出覆盖时，报告实际尝试、可读部分和最小补充材料。

## 受保护工程：先区分保护层

[欧姆龙规格](https://www.ia.omron.com/products/family/3077/specification.html) 与 [Sysmac Studio 操作手册 W504](https://edata.omron.com.au/eData/NJ/W504-E1-35.pdf) 分别说明工程文件保护与程序、函数、功能块的数据保护。两层可用不同密码。只让用户在本机官方软件中输入对应密码，不把密码发给模型、放入命令行或写到文件。

- `EncryptedFile` 是 Sysmac 数据保护，不是 ZIP 加密。只报告受保护位置和缺口。用户有相应授权且允许导出时，在工作副本上通过 Sysmac Studio 的正式功能另存可读工程，保留原件。临时允许显示不保证另存后可读；库或受限对象可能仍不能导出。不能导出时只核实可读内容。

| 保护层 | 形态 | 给密码本技能能否解 | 正确路径 |
|---|---|---|---|
| 工程文件密码 | 整个 `.smc2` 受保护 | 不能。Sysmac 私有格式，官方未公开算法，不接收密码 | 用户在 Sysmac Studio 输入密码后另存可读副本，再查副本 |
| POU 数据保护 | 包内 `EncryptedFile`（`EncryptionLock`/`Body`/`Checksum`） | 不能。同上；库导入体多为厂商保护，用户通常无密码 | 同上；或只查接口与变量声明 |
| 无源码库 | 不含还原信息 | 不能，源码不在包内 | 向库提供方索取带源码版本 |
| 传统 ZIP 加密 | ZipCrypto 成员加密 | 能，仅本机交互终端 `--ask-zip-password` 隐藏输入 | 密码不进命令行、回执、日志；AES/强加密不支持 |

不要采用未经官方证实的第三方解密算法声称：无真实受保护样本验证前，实现只会把不可靠的解密结果当源码交付。密码若未来确需支持，只能走本机交互隐藏输入（同 `--ask-zip-password`），绝不走命令行参数、环境变量明文落盘、回执或日志。
- 有原件与可读副本时可用下面的单查命令。脚本校验两边选定的 OEM 成员名、对象顺序、标识、层级及程序体 ID 唯一性，只从副本取数据。`source.kind` 为 `authorized_copy`；`content_equivalence` 仍为 `unverified`。不把副本内容当成原件已解密。若原件索引不可读或另存改变了标识，配对失败，可直接把可读副本作为独立输入。

```sh
python -B -S -X utf8 scripts/smc2_query.py original.smc2 get Main --part body --authorized-copy readable.smc2 --full
```

- 仅传统 ZIP 成员加密（ZipCrypto，Stored 或 Deflate）可在本机交互终端的单查命令末尾加 `--ask-zip-password`。首次需要时隐藏提示一次，按 UTF-8 输入，取消或失败不重试；不接受管道输入，不支持 AES 或强加密 ZIP。ZIP 授权不能解除 Sysmac 保护。
- 两个开关互斥且不能用于 `batch`。`--authorized-copy` 只适用于 `get/var/text/xref/ladder/draw`。可读副本和导出内容视为私有工程数据，不上传、不入库。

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
- 按顺序检查各项的 `status` 和证据。错误项可有独立的 `error`，后续项仍可用。子查询参数校验失败时 `error` 指向具体选项；未知参数、缺值等解析错误只提示单独运行该子查询核对参数，不回显输入；只有真嵌套 `batch` 才报子查询不能为 `batch`。整批 `complete` 允许个别项为 `not_found` 或 `empty`。
- 每批最多执行 32 项，输入最多 1 MiB，禁止嵌套 `batch`。超过 32 项时执行前 32 项，`coverage.next_request=32`、`status=partial`，把剩余项另起一批续传。输出限 500 KB，按完整请求保留结果；若 `coverage.next_request` 非 null，从该下标（从 0 起）续传剩余查询，必要时减小每页条数。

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

## 局部查询

只看少量证据时选用下表，不与 `--full`、`--export` 或 `--export-st` 同用。仍需检查各页的 `coverage`、`skipped` 和截断标记。局部结果完整不代表整个程序已返回。

| 示例 | 返回范围 |
|---|---|
| `xref xReady --scope Main --compact` | `var/text/xref` 省略成员摘要和重复来源，保留缺口。用 `matches[i].source` 作为本页 `sources` 的零基下标，查 `identity/member/format`。声明只显示常用字段，分组用 `group`；命中省略字段时去掉 `--compact` 核对原文。 |
| `get ServoControl --lines 320:380` | 单目标 ST 正文，含首尾，从 1 开始，最多 500 行。每个节点独立给出 `start_line/end_line/total_lines`，保留区间内部换行，不含末行行尾。越界报 `line_range_clipped` 或 `line_range_missing`。 |
| `text MC_Home --scope ServoControl --compact --context 8` | `text/xref` 本页命中前后各 0 至 50 行，仅合并同一成员、节点和字段的相交窗口。`contexts[].match_indices` 为本页 `matches` 的零基下标，`hit_lines` 为原文行号。`xref` 的窗口在 `references` 内。 |

`--compact` 或 `--context` 默认每页 5 条，`xref` 两侧分别分页，`returned_roles` 只统计返回的命中位置。单条和单个窗口均受 `--chars` 限制；所有窗口共用 500000 字符预算。`contexts_truncated` 时缩短窗口、减小页长或调整 `--chars`，不要把窗口预览当作完整证据。

## 取完整记录与本地导出

- 只要位置和少量上下文时用默认页。需要完整查询记录时直接加 `--full`，在同一轮扫描中收集，不逐页重开工程。`--full` 和 `--export` 不与 `--limit`、`--chars` 同用，不会扩大对象范围。`--all` 扩大到当前 OEM，**不会**自动取消预览。
- stdout 回执总预算 500 KB（含 `--full` 与大页查询），单条内容仍限 500000 字符，单行最多 1024 个命中位置；`--export`/`--export-st` 写文件时记录预算为 12 MiB、`evidence` 与 `skipped` 共用 1 MiB。stdout 下明细预算更小，查看 `evidence_truncated`、`skipped_truncated`。`xref` 的两个子结果分别计量。遇到 `output_limited=true`，用 `--offset` 从 `next_offset` 继续；值为 null 时不要原样重试，改按对象或成员拆分。核对各页 `returned` 之和、`total_matches`、截断与读取缺口，不能只看末页。
- 只在用户要求 JSON 证据时将 `--full` 换成 `--export 新文件.json`。使用仓库和工程外的本地新文件，禁止覆盖、写入解包工程目录或由 `batch` 子查询写入；与 `--export-st` 一样，目标在 Git 仓库内时拒绝（`code=export_refused`，回执说明原因与建议目录）。控制台返回状态、字节数、SHA-256、覆盖摘要和 `landing` 落点标志（父目录是否经符号链接解析，不回显本机路径），未取齐的结果也可能保存成功。文件内保留原始命中、缺口及证据，可能含私有源码、变量和设备信息，不能当成脱敏文件分享或提交。

### 导出单个 ST 功能块

保存完整源码时用 `get 目标 --export-st 新文件.st --fallback-raw 新文件.source.zip`。用户明确只要 ST 时只用 `get 目标 --export-st 新文件.st`。两者均自动限定 `--type FunctionBlock --part both --full`。[导出器](../scripts/smc2_export.py)使用本次读取的内容，不生成中间 JSON 或报告。可用完整路径、ID、`--oem` 和已核对的 `--authorized-copy`。不接受 `batch`、`--all`、筛选载荷、分页、局部查询或同时写 JSON。上面的资源上限仍然有效。

- **适用范围**：唯一 FB、一个非空 SLWD 表、一个非空 ST 正文节点。按 OEM 对象归属核对成员和记录数，不以行号拼接。遇到混合语言、多正文、缺件、受保护、截断或声明损坏时拒绝导出，不猜测执行顺序。
- **重建规则**：用 FB 的原名包裹 `FUNCTION_BLOCK … END_FUNCTION_BLOCK`，按原行序用 `group` 开块，仅合并相邻的同组、同常量属性声明。支持 `VAR_INPUT/VAR_OUTPUT/VAR_IN_OUT/VAR/VAR_TEMP/VAR_EXTERNAL`，保留名称、类型、数组、初值、标准百分号地址和注释。按 `Const` 区分 `CONSTANT`，`Ord/R/RO/A/NTP` 原值在行尾标为 `[SLWD …]`。每个 `EC` 值单独保存为 `// [SLWD EC] ` 后的 JSON 字符串，不推断平台语义。
- **保真边界**：UTF-8 无 BOM，新增包装和声明用 LF，正文逐字保留 XML 解析后的 `data.text`（包括前后空白和换行），在正文外加分隔换行。不是归档原字节副本，也不证明依赖、平台属性、编译或运行行为等价。
- **交付**：两个路径都必须是已存在、支持硬链接的本地目录中的新文件，不能在 Git 仓库或解包工程内。临时文件回读一致后独占发布，只写一个文件，不覆盖。文件可能包含私有源码，不上传、不入库。退出码 0 且 `exported`、`verified` 均为真时，读取 `format`、`variables`、`body_characters` 和成品 `sha256`。授权副本另含 `source`，不代表正文相同。

| 结果 | 处理 |
|---|---|
| `format=st` | 交付重建的 ST，分组计数看 `groups`。即使指定了备用路径也不创建 ZIP。 |
| `format=source_zip` | 仅当来源完整、启用 `--fallback-raw` 且声明转换受限时交付原文包。`reason` 为 `unsupported_attribute`、`unsupported_type` 或 `unsupported_address`。严格模式下同一原因以错误 `code` 返回，不写文件。 |
| `code=encrypted` | 正文受库保护，`.st` 与原文包都不生成是预期结果。变量声明可另用 `get 目标 --type FunctionBlock --part variables` 单查，不要重试绕过。 |
| 退出码 2 | 不交付，按错误或 `code` 核对。歧义、加密、截断、声明重名、分组不明、来源校验或发布失败均不能改用备用路径绕过。失败文案按 `code` 区分原因。 |

全量结构化导出用 `export-all 新目录`（可选 `--oem`）：一条命令把全部可取数据分文件导出到仓库和工程外的新目录，先读 `manifest.json` 的 `categories`/`gaps`/`member_index` 再按需读文件。`pou/` 每文件一个程序/函数/功能块（声明、正文、梯形图 logic），`config/` 按实体类型分文件（任务/设备/IO/EtherCAT/事件表/数据类型/库引用），`members/` 为文本/XML/DAT 成员大纲加原文，`entities.json` 为全部实体清单；单文件超限自动分片，入口文件为索引。每个成员在 `member_index` 恰好一条处置记录，加密/遮蔽/不解析/超限在 `gaps` 逐条说明。目标目录已存在或在 Git 仓库（含裸仓库）内时拒绝且不生成；`batch` 子查询不能调用。导出含源码与配置，不入库。

批量导出多个 FB 没有批处理入口：`batch` 子查询禁止写文件，用外部循环逐个调用单 FB 导出命令，每目标使用新文件名，按每条回执的 `exported`、`verified`、`format`、`code` 汇总。受保护 FB 以 `code=encrypted` 拒绝且不生成 `.st` 或原文包，计入汇总即可。

原文包不是可编译的 FB。`variables.slwd` 是校验过大小和 SHA-256 的原始成员字节，包含原有表头、分组、编码和行尾；`body.st` 是解码后正文的 UTF-8 字节，不加包装或换行；`manifest.json` 记录工程内 OEM、对象身份、原因、成员位置及校验值。`files` 里的 `sha256` 对应包内文件，正文的 `member_sha256` 对应源 XML。

## 读结果与续查

- 顶层 `partial_reasons` 摘要说明未取齐的原因：`pagination`、`truncated_records` 及其他截断、预算类取值只表示分页、显示或预算限制，按 `next_offset` 续查或加 `--full`，不要报告为工程缺口；`encrypted`、`missing_member` 等与 `coverage.skipped[].code` 对应的取值才是真实缺口。`status` 枚举不变，`complete` 时为空数组。
- 顶层 `identity` 标识已解析的目标或范围，`location` 记录索引或目标成员。`find` 和对象歧义候选的 `matches[].identity` 给出 `id/name/DN/type/subtype/path`，也保留原有同名顶层字段。载荷记录用 `identity`、`member`、`location`、`format`、`data` 描述来源与内容。文件候选只给成员名及可用的大小。
- `evidence` 给出成员摘要、实际格式、字节数、SHA-256、记录数或 OEM 类型统计。`coverage` 列读取文件数、总字节数、索引字节数、范围内命中总数和未读原因。`opened_paths` 最多列 40 项，普通模式的证据与缺口也各最多 40 项。汇总计数与单页条数分开，仅覆盖实际读取的范围。
- 默认每页 40 条，`--limit` 范围 1 至 500。`coverage.has_more` 为真时按 `coverage.next_offset` 续传 `--offset`，值为 null 时停止翻页。非首页仍可能标 `partial`。合并各页后核对总数和缺口，`both` 按 `matches[].identity.type` 区分声明和正文。分页只减少返回量，不保证减少扫描量。
- `coverage.truncated_records` 统计本页内容截断条数。ST 和检索行的完整内容与前缀都在 `data.text`，`total_characters` 和 `returned_characters` 按解码后的原文计数。其他结构化记录超过上限时才返回 `data.preview`，此时按序列化 JSON 计数。
- `text` 的首个未完整显示的命中另带 `data.excerpt`。其中 `text` 最多 160 个原文字符，`start_column` 和 `hit_column` 分别是摘录和命中在原行的起始列，均从 1 算起。`term_truncated=true` 时关键词本身也未显示完整。
- 梯形图整段用 `matches[].data_truncated` 判断截断，不能用原段中可能存在的 `truncated` 键。其他记录看 `data.truncated`。截断时按 `data.recommended_chars` 调大 `--chars`（默认 3000，上限 500000）。例如用 `get "<程序体ID>" --part body --chars 44164` 补取，核对原成员及记录位置。建议值为 null 时须按成员和位置另行复核。预览不能当成全文。
- 单行最多列 1024 个命中位置。`data.occurrences_truncated` 为真时按原行核对其余位置，调大 `--chars` 只会补齐行文本。还要独立检查 `coverage.skipped` 中的读取或解析缺口。
- 脚本在同一进程缓存已读成员（缓存上限 128 MiB，超限淘汰旧成员而非拒绝后续读取）。分页重启进程会重读索引。目录最多 50000 项且成员名总长限 16M 字符，ZIP 和声明展开总量各限 512 MiB，单项声明限 256 MiB，单成员全量读取限 64 MiB，OEM 限 32 MiB；超过全量上限的文本成员用 `raw` 流式分片取原文（无结构化大纲，敏感键值行遮蔽，偏移按遮蔽后文本计）。仍超限的回执给出拆分工程或提供子集目录的指引。仅支持 Stored 和 Deflate。遇到损坏、危险路径、重名路径、链接或预算不足，停止相应读取并保留错误证据。
- 退出码 0 对应 `complete`、`not_found` 或已确认的 `empty`。退出码 2 可能带有可用的部分结果，需读取 JSON 的 `status` 和 `coverage`。参数错误也是 stdout 的 JSON 回执（`status=error`，原因在 `error`，不回显输入值）。名字记不准的 `not_found` 回执带 `suggestions` 近似候选。只复述真实执行的结果。
