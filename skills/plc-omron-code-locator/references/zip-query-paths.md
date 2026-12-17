# 按范围查询 SMC2

在技能目录用 Python 3.9+ 运行 [smc2_query.py](../scripts/smc2_query.py)，保留同目录的 [索引](../scripts/smc2_index.py) 和 [载荷解析器](../scripts/smc2_payload.py)。只用标准库，输出 UTF-8 JSON。`-S` 跳过第三方启动配置；解释器不支持时可去掉该参数。

以下命令各自独立。已知目标时直接查，目录、索引和载荷由脚本按需读取。只在对象不明确时先查候选。

```sh
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" get "Main" --part both
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" var "uint1" --scope "Main" --whole-word
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" text "uint1" "xDone" --scope "Main" --whole-word
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" text "报警" --all
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" find --type PouBody --scope "Main"
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" list --type Program
python -B -S -X utf8 scripts/smc2_query.py "demo.smc2" ladder "Cycle" --scope "Main"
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
- `--scope` 以唯一实体为起点，`--type` 筛选目标类别。名称重复时对照完整 ID、类型、父路径及作用域。选择目标可用带连字符的 GUID 前缀，最短 8 字符，须唯一。重复 ID、同角色多路径、显式引用冲突要返回缺口。

## 查程序或声明

| 请求 | 选择 | 证据 |
|---|---|---|
| 声明、地址、注释 | `var 关键词 ...` | 所属 Variables、组、类型、原始行、命中字段及真实成员 |
| 源码和变量用法 | `text 关键词 ...` | ST 节点内行号，或 Ladder 段、元素、参数、文本字段路径及行号 |
| 对象原文 | `get 目标` | POU 所属角色或实体载荷中的记录。按需选 `--part variables`、`--part body`、`--part both` |
| 梯形图 | `ladder 目标` 或 `draw 目标` | 逐段 JSON、注释、CLs 和 VLs。选 `--segment N` 时每个程序体独立从 1 编号 |

`var` 和 `text` 需要关键词。明确范围用 `--scope`，用户要求全工程检索时才改用 `--all`。后者只覆盖选定 OEM 的目标角色，不包括未映射文件。相同范围和匹配方式的多个词一次传入，按任一命中。

- 默认忽略大小写做字面子串搜索，适合代码片段、注释和名称前缀。精确查标识符时加 `--whole-word`，仅适用于 `var` 和 `text`。关键词两侧不能紧邻 ASCII 字母、数字或下划线；点、括号和方括号可分隔标识符。`uint1` 命中 `rack.UINT1[0]`，不命中 `uint11`、`_uint1`、`uint1_2`。`rack.uint1[0]` 中的标点按字面匹配。中文等非 ASCII 字符不在该边界集合内。
- `var` 检索多个字段。用 `data.matched_fields` 和 `data.N` 核对声明名；只有注释、原始行或地址命中时，不认定为同名声明。`text` 可能命中 ST、梯形图字段、内嵌 ST、注释和字符串。用 `data.field`、原行和坐标辨别用途，证据不够时才定向补读声明、实例或语句。

同一 Program 的多个程序体都要登记。优先用 `get --part body` 限制读取。取具体段时可改用该 PouBody 的 ID。若只有 Inline 名称而缺独立成员，沿 OEM 父级核实宿主，检查宿主的 `CLs[].__type` 与 `IST.TXT`。未证实元素归属时仅报告宿主级别的计数或候选。

`draw` 的坐标草图只保留有 X/Y 的元素，横线写作 `---`，竖线写作 `|`。草图最多显示 8 列、16 行，每种数组最多检查前 80 个元素，省略项由草图末尾说明。原始记录仍按页输出。真实连接须结合原始图元和可靠参照核验。

## 查配置

已知对象和字段时直接查询。只有界面类别时查 [工程对象树](omron-smc2-structure.md) 缩小目标，字段归属或结构不明时查 [字段参考](smc2-format.md)。

- `get 目标 --ext xml --field 字段名` 查询配置。根节点无直接载荷时再看子实体。大容器先 `find` 选定任务、轴或设备。字段选项对已读记录的序列化文本做子串筛选，仍需核对路径和实际键名。
- 同 GUID 有多种载荷时，使用 `--ext xml`、`dat`、`model`、`element` 或 `communicationsetting` 指定。书签不参与代码匹配。数据类型与全局表通常看实体自身 ID。
- `dat 成员路径或文件名前缀` 直接查指定成员，跳过 OEM。单项可读 XML 保留路径和属性。NRBF 仅识别常见 9 字节头并返回签名与偏移，状态为 `unsupported`。不能据此断言字段不存在或已完成二进制解码。
- 字段归属、子树和引用未确认时回读有限的 OEM 证据。工具仅匹配 GUID 成员、可核实的 SourcePath/FilePath/URI 路径，不自动跟随运行时链接、外部路径、数据库或内层 ZIP。读取失败或字段格式超出覆盖时，报告实际尝试、可读部分和最小补充材料。

## 读结果与续查

- 顶层 `identity` 标识已解析的目标或范围，`location` 记录索引或目标成员。`find` 和对象歧义候选的 `matches[].identity` 给出 `id/name/DN/type/subtype/path`，也保留原有同名顶层字段。载荷记录用 `identity`、`member`、`location`、`format`、`data` 描述来源与内容。文件候选只给成员名及可用的大小。
- `evidence` 给出成员摘要、实际格式、字节数、SHA-256、记录数或 OEM 类型统计。`coverage` 列读取文件数、总字节数、索引字节数、范围内命中总数和未读原因。打开的路径、证据与缺口列表各最多 40 项，汇总计数与单页条数分开。仅覆盖实际读取的范围。
- 默认每页 40 条，`--limit` 范围 1 至 500。需要完整清单时按 `coverage.next_offset` 续传 `--offset`，值为 null 时停止翻页。非首页也会标 `partial`，须合并各页后核对总数和缺口。分页只减少返回量，不保证减少扫描量。
- 单条 `data.truncated` 是内容预览，翻页无法补齐。在同一页按需调大 `--chars`（默认 3000，上限 500000）。仍截断时按原成员复核并另行交付，不能把预览当成完整原文。
- 脚本在同一进程缓存已读成员。分页重启进程会重读索引。目录最多 5000 项，ZIP 和声明展开总量各限 512 MiB，单项声明限 256 MiB，单次读取限 32 MiB，OEM 限 8 MiB，累计缓存限 128 MiB。仅支持 Stored 和 Deflate。遇到损坏、危险路径、重名路径、链接或预算不足，停止相应读取并保留错误证据。
- 退出码 0 对应 `complete`、`not_found` 或已确认的 `empty`。退出码 2 可能带有可用的部分结果，需读取 JSON 的 `status` 和 `coverage`。参数错误查看标准错误。只复述真实执行的结果。
