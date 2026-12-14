# 按范围查询 SMC2

入口为 [smc2_query.py](../scripts/smc2_query.py)。将入口、[目录和 OEM 索引](../scripts/smc2_index.py) 与 [载荷解析器](../scripts/smc2_payload.py) 留在同一目录。Python 3.9+，只用标准库。命令从技能目录运行，其它目录传脚本绝对路径。Windows 和 Linux 均输出 UTF-8 JSON。

```sh
python -B -X utf8 scripts/smc2_query.py "demo.smc2" members ".oem"
python -B -X utf8 scripts/smc2_query.py "demo.smc2" list
python -B -X utf8 scripts/smc2_query.py "demo.smc2" find "循环" --type PouBody
python -B -X utf8 scripts/smc2_query.py "demo.smc2" get "Main" --part both
python -B -X utf8 scripts/smc2_query.py "demo.smc2" var "xRecord" "%I0.00" --scope "Main"
python -B -X utf8 scripts/smc2_query.py "demo.smc2" text "xRecord" --all
python -B -X utf8 scripts/smc2_query.py "demo.smc2" ladder "Cycle" --scope "Main"
python -B -X utf8 scripts/smc2_query.py "demo.smc2" draw "Cycle" --segment 2
python -B -X utf8 scripts/smc2_query.py "demo.smc2" get "TaskA" --ext xml --field AssociatedProgramData
python -B -X utf8 scripts/smc2_query.py "demo.smc2" dat "abcd1234" --field PdoEntry
```

以上对象、路径和编号仅作语法示例。只执行回答当前问题需要的查询。输入也可为已获用户许可的解包目录，注明未核对原 ZIP。结果中的 `query.archive` 只标识输入为文件或目录，`location` 和 `coverage.opened_paths` 使用工程内部坐标。查询内容及命中原文仍可能包含私有信息，分享前须复核。

## 查成员和对象

- `members [关键词 ...]` 在目录路径中搜索，省略关键词才列全部文件。包含未知扩展名和辅助文件。查成员位置、大小时无需加载 OEM。没有 OEM 时，仍能用 `members` 和 `dat`。
- `list` 返回所选范围和类型的实体计数。范围内只读一次 OEM。多个 OEM 时先列候选，选定后用 `--oem "目录/文件.oem"`。多个 OEM 共用成员目录时，先核对来源和显式引用。
- `find 关键词 ...` 对单关键词优先精确匹配原名、DN、完整路径或 GUID，再查不区分大小写的子串。支持 `--type FunctionBlock` 等类别。多关键词按任一命中计，按候选清单返回。只要位置时到此为止。
- `--scope` 以唯一实体为起点，`--type` 筛选目标类别。名称重复时对照完整 ID、类型、父路径及作用域。选择目标可用带连字符的 GUID 前缀，最短 8 字符，须唯一。重复 ID、同角色多路径、显式引用冲突要返回缺口。

## 查程序或声明

| 请求 | 选择 | 证据 |
|---|---|---|
| 声明、地址、注释 | `var 关键词 ...` | 所属 Variables、组、类型、原始行、命中字段及真实成员 |
| 源码和变量用法 | `text 关键词 ...` | ST 节点内行号，或 Ladder 段、元素、参数、文本字段路径及行号 |
| 对象原文 | `get 目标` | POU 所属角色或实体载荷中的记录。按需选 `--part variables`、`--part body`、`--part both` |
| 梯形图 | `ladder 目标` 或 `draw 目标` | 逐段 JSON、注释、CLs 和 VLs。选 `--segment N` 时每个程序体独立从 1 编号 |

`var` 和 `text` 必须明确范围。只查局部时用 `--scope`，用户明确要求全工程检索时才用 `--all`。多关键词合并到一次调用中。用法按字符串搜索，可能包含注释、字符串、名称前缀相同的变量。核实引用时必须回读对应声明、实例和语句。查 `--all` 仅覆盖所选 OEM 的目标角色，不包括未映射文件。

同一 Program 的多个程序体都要登记。优先用 `get --part body` 限制读取。取具体段时可改用该 PouBody 的 ID。若只有 Inline 名称而缺独立成员，沿 OEM 父级核实宿主，检查宿主的 `CLs[].__type` 与 `IST.TXT`。未证实元素归属时仅报告宿主级别的计数或候选。

`draw` 的坐标草图只保留有 X/Y 的元素，横线写作 `---`，竖线写作 `|`。草图最多显示 8 列、16 行，每种数组最多检查前 80 个元素，省略项由草图末尾说明。原始记录仍按页输出。真实连接须结合原始图元和可靠参照核验。

## 查配置

按 [工程对象树](omron-smc2-structure.md) 从界面类别缩小目标，再按 [字段参考](smc2-format.md) 确认相应节点。

- `get 目标 --ext xml --field 字段名` 查询配置。根节点无直接载荷时再看子实体。大容器先 `find` 选定任务、轴或设备。字段选项对已读记录的序列化文本做子串筛选，仍需核对路径和实际键名。
- 同 GUID 有多种载荷时，使用 `--ext xml`、`dat`、`model`、`element` 或 `communicationsetting` 指定。书签不参与代码匹配。数据类型与全局表通常看实体自身 ID。
- `dat 成员路径或文件名前缀` 直接查指定成员，跳过 OEM。单项可读 XML 保留路径和属性。NRBF 仅识别常见 9 字节头并返回签名与偏移，状态为 `unsupported`。不能据此断言字段不存在或已完成二进制解码。
- 字段归属、子树和引用未确认时回读有限的 OEM 证据。工具仅匹配 GUID 成员、可核实的 SourcePath/FilePath/URI 路径，不自动跟随运行时链接、外部路径、数据库或内层 ZIP。读取失败或字段格式超出覆盖时，报告实际尝试、可读部分和最小补充材料。

## 读结果与续查

- `matches` 中每条记录保留身份、成员和内容坐标。对象身份可在 `identity`，索引或目标在 `location`。文件名搜索只返回成员与大小。未知项可为 null。
- `evidence` 给出成员摘要、实际格式、字节数、SHA-256、记录数或 OEM 类型统计。`coverage` 列读取文件数、总字节数、索引字节数、范围内命中总数和未读原因。打开的路径、证据与缺口列表各最多 40 项，汇总计数与单页条数分开。仅覆盖实际读取的范围。
- 默认每页 40 条。用 `--offset` 接续 `next_offset`，`--limit` 范围 1 至 500。默认每条载荷记录预览 3000 字符，按需调整 `--chars`，上限 500000。预览被截断时按成员和区间继续，不能直接把 JSON 预览作为完整源码。需要逐字原文时，按原成员复核并另行交付。
- 脚本在同一进程缓存已读成员。分页重启进程会重读索引。目录最多 5000 项，ZIP 和声明展开总量各限 512 MiB，单项声明限 256 MiB，单次读取限 32 MiB，OEM 限 8 MiB，累计缓存限 128 MiB。仅支持 Stored 和 Deflate。遇到损坏、危险路径、重名路径、链接或预算不足，停止相应读取并保留错误证据。
- 退出码 0 对应 `complete`、`not_found` 或已确认的 `empty`。退出码 2 可能带有可用的部分结果，需读取 JSON 的 `status` 和 `coverage`。参数错误查看标准错误。只复述真实执行的结果。
