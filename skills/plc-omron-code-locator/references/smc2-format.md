# SMC2 字段定位与载荷判别

先按 [工程结构](omron-smc2-structure.md) 核实对象、角色和成员，再按实际内容识别格式。以下路径是样本线索，`/` 表示层级，`@` 表示 XML 属性，`[]` 表示数组或下标。记录实际命名空间、重复项序号和完整路径。区分字段缺失、空值、禁用、未读与解析失败。

可直接查阅 [编程](#编程)、[配置 XML](#配置-xml-路径)、[私有数据](#nrbf内层-zip-和私有数据) 和 [覆盖统计](#对账覆盖与回查)。

## 识别格式

| 线索 | 确认方法 |
|---|---|
| 以 `<` 开始的 XML 候选 | 识别 BOM 和编码声明。UTF-8 探测先去 BOM 再跳过前导空白，保留原字节供 XML 解析。按根元素、节名和实际字段分派。禁用 DTD、外部实体和外部资源。 |
| `[SLWD version=...]` | 按行查组和声明，扩展名可以是 `.xml`。 |
| `{` 开始的 JSON 候选 | 查实际对象和 `CLs`、`__type` 等字段，兼容单文档与连续多文档。 |
| 二进制或未知 | 在原字节上查 NRBF 和 ZIP 特征。同名 `.xml`、`.dat` 独立判别。无法确认时保留成员、长度、偏移和状态。 |

SLWD 和 JSON 优先严格按 `utf-8-sig` 解码。出现坏字节时记录偏移和受影响范围。只有另有编码依据才重新解码，替换字符预览须标注，不能当作保真原文。

## 编程

### ST、加密与库

- 按顺序取全部 `StructuredTextModel/Text` 节点，记录节点序号、节点内行号和源成员。由 XML 解析器解码一次。`&#xD;` 对应 CR，保留换行，显示副本可统一 CRLF、CR 和 LF。`&amp;lt;` 解析一次得到字面 `&lt;`，再次反转义会改变源码。
- 逐个检查 `StructuredTextModel`。同一成员可能交替包含 `Text` 子节点和类型属性（常写作 `i:type`）指向字符串的直接正文。核实字符串是否为内层 XML，按相同安全和尺寸限制检查根元素。普通字符串需有源码证据才能作为 ST 返回。能读取的模型按原顺序保留；另有未知或受保护模型时报告缺口，不以某一处读到正文代表整份文件完整。
- 仅有 `EncryptedFile` 时标 `encrypted`，证据中 `protection=sysmac_data`；与可读正文混合则报告部分读取。只记对象、成员与必要的保护标记。禁止输出密文或绕过保护。工程、程序单元和 ZIP 的保护互不等价，见 [授权副本查询](zip-query-paths.md#受保护工程先区分保护层)。库占位标 `library_reference`，附可见引用路径。两类都不计入源码读取成功数。

### SLWD 变量声明

1. 保留版本头、`_EN=` 表名和作用域。资料另见 `/SLWD version=...` 写法，应结合实际行结构确认。缺头时另查空表证据，无法判断则报告未识别。`+GN=` 更新当前组，首个 TAB 后可能有 `GVT=` 等属性。
2. 每条 `++D=` 后到首个真实 TAB 的内容是完整类型，如 `ARRAY[0..9] OF INT`。其后按 TAB 分列，每列只按首个 `=` 拆分。空字段、未知键和重复键可回查原行。遇到少写 `+` 的 `+D=` 或疑似残缺的新声明，停止拼接上一条，按 `malformed_declaration` 核对行号；不要猜补前缀或把残行的地址归给上一条。
3. 查 `N` 名称、`G` 显式组、`Com` 注释、`AT` 地址、`IV` 初值、`RO` 只读、`Const` 常量及 `Ord/A/NTP` 等原始字段。`group` 优先取非空 `G`，缺省时继承最近的 `GN`。保留原始字段与原行。两组值不同本身不触发告警，缺名称、缺类型或重复键仍须核对。`$t` 仅在搜索或显示副本中转换。初值只代表工程声明。
4. 续行中只有真实 TAB 后的已知列（如 `AT=`、`IV=`）才补入结构化字段。保留首个字段值，重复键和疑似字段缺少分隔符时查看提示与 `raw`。注释里的地址或字面 `$tAT=` 不能证明地址绑定。`Com` 与 `comment` 保留首行值，多行续文按 `raw` 和起止行核对。
5. `EC` 按不透明字符串保留，直到下一个实际 TAB 或记录末尾，不展开 XML 或替换 `$t`。导出 ST 时读取 `// [SLWD EC] ` 后的 JSON 字符串可还原原值，不能由此断言 HMI 配置。声明后的孤立 `+` 或归属不明的加号续行不能当作表头略过。
6. 用作用域、变量表、组、名称和原始行区间消歧。按需导出序号、作用域、组、名称、类型、注释、地址及其他属性。需要保留原始变量表时使用[原文包](zip-query-paths.md#导出单个-st-功能块)，不可从记录的 `raw` 拼回原文件。

### Ladder 与 MultipartLadder

一个 Program 可有多个并列 `PouBody`，每个成员又可含多个 JSON 文档。逐体记录段号、原始字符区间和字段路径。跳过文档边界的空白和 BOM，用 `JSONDecoder.raw_decode` 从当前位置读取并推进到返回的末尾。禁止按行、`\n{` 或简单计数大括号切分。

整段 `data` 只存源对象；源中自带的 `segment`、`location`、`drawing`、`logic` 等仍是原字段，不作脚本判定。段序和字符区间取记录外层，坏段保留序号。核对 `text/xref` 命中时，在对应成员和段内沿 `data.field_path` 逐级取值，不能按点拆分显示名。

字符串中的转义换行、引号和花括号按 JSON 语法处理。原始字符串内未转义的换行会导致严格解码失败。恢复时可用识别字符串和反斜杠转义的括号配平扫描寻找下一处可信边界，再逐段严格验证。保留坏段、非预期类型、尾部残片的偏移和失败原因，无法重新同步时标明剩余未读范围。

| 字段或 `CLs[].__type` | 提取与核对 |
|---|---|
| 段头 | `CMT` 是注释，单列命中。`LRI/RRI` 是母线线索，保存原值。 |
| `LD` | 触点取 `Var`，核实 `Not` 取反标志。 |
| `F`、`FB` | 取 `Name` 和实例 `Var`，遍历 `In[]`、`Out[]`。逐引脚查 `PF/PRM`、`Arg`、`Var`、`Type`、`Ix`。区分形参名与实际引用。 |
| `ST` | 核实 `Var`、`S`、`RS` 和可能的 `Text`，区分线圈、赋值与置复位。此类型名不能单独证明有 ST 源码。 |
| `IST` | `IST.TXT` 指该元素的 `TXT` 字段。内嵌 ST 按源码保留和搜索，记录节点内行号。仅凭 `IST` 标签无法判定具体逻辑。 |
| `JMP` | 查目标 `Label`，另核对实际标签。 |
| `HL`、段级 `VLs[]` | 保留水平线和垂直线各自的 `X/Y/Ix` 及原始顺序。 |

- 拓扑核对时，按 `X` 列、`Y` 行放置元素，结合母线、引脚、横线和竖线端点逐条核实分支、汇合及输出。相邻坐标、同行、同列或处于末列都不足以判定连接。缺失坐标和未知指令须注明。未经 Sysmac Studio 或可靠基准核验，只报字段或候选图。
- `--logic` 最多分析 80 个横向图元和竖线条目（合计）。按单位网格、横向从左至右和同列连续竖线合并节点的假设生成 `logic.network`。支持普通及取反触点、分支汇合、多输出和 S/RS 标记；置位、复位只报候选条件，不推断保持值或写入优先级。普通单线圈给出单条候选式；含调用、IST、置位/复位或多输出时给出带假设标注的多行候选说明（调用引脚条件、IST 位置行数），语义均未核实。
- 缺失坐标不是已知的零。只在已观察到的紧凑布局下作零值假设：无索引时限有母线约束的单列一至三触点和普通线圈；有索引时核对非横线图元和 PRM 的 `Ix` 连续性、紧随的 `LRI/RRI` 以及连续竖线的分组索引。标出缺失项，绝不改写原始 `data`。索引冲突、悬空、坐标重叠、未知签名、超限或解析有缺口时停止推断。
- 已知调用布局严格区分首个通流端 `PF` 与数据参数 `PRM`。比较、MOVE、ADD/SUB、WORD 与 INT/REAL 双向转换、TON/TOF/TP、R_TRIG/F_TRIG 按指令名和引脚签名共同判别。`flow_in/flow_out` 指通流端，`pins` 保留各端的路径、方向和原有参数值；保留 `PL` 标记而不推断其行为。不能将 ENO 当数据结果，将 Q 等同于输入，或据此确认符号绑定、扫描顺序或运行时状态。
- 对 `UD=true` 的用户功能块，[引脚检查](../scripts/smc2_calls.py) 接受命名空间名与普通标识符名两种形态：首个引脚为通流端 `PF`（名称不限于 Enable/Status）、其余为 `PRM`，双向 `IO` 参数若出现须逐一同名同型同值配对。块可位于左母线、段中或末列，通流输出可继续驱动线圈。只给出候选连接和引脚证据，`semantics=unverified`，不推断块内逻辑或输出值。IST 内联 ST 只标注位置与行数，不复述正文。
- 按实际元素的 `__type` 计数。分别列段数、LD、ST 指令、IST 段与字符数、首段预览，`VLs` 条目另计。完整提取时保留 LD 列表、IST 正文和位置，大正文分批交付。用法搜索同时核查 `LD.Var`、`ST.Var`、实例与实参，不把注释命中计为引用。
- 对 `Inline` 先核实其 `name` 中的 GUID 是否对应独立成员。否则沿 OEM 父级定位宿主 `PouBody`，仅查该 LadderBody，并标明统计来源。缺显式映射时，多个 Inline 共享的宿主只统计一次。宿主不明或无法解码时记录未覆盖。

## 配置 XML 路径

配置节常在 `data` 下。对存在的参数分别读取 `CurrentValue`、`IsEnabled`、`IsVisible`、`DefaultValue` 与 `Options/Option`。保留原枚举值，只按实际选项解析含义。缺当前值时不可用默认值替代。任务、PDO 等参数还需检查属性。

### 类型、任务和运动

| 目标 | 节点与字段 |
|---|---|
| `DataType` | 从 `data/DataType` 递归进入嵌套 `DataType`，逐级取 `@Name`、`@BaseType`、`@Comment`、`@OffsetType` 和扩展属性。保留外层容器、结构体成员路径、数组边界和元素类型。 |
| `NexTask` 执行条件 | `data/GeneralSettingsData` 的 `@TaskExecutionCondition`、`@ExecutionPriority`、`@CycleTimeOverDetection`、`@TimeOutValue`、`@VariableAccessTimeRatio`，下查 `ExecutionConditionVariable/@VariableName`。周期与超时保留原值，单位需有依据。 |
| 关联程序 | `data/Programs/AssociatedProgramData` 的 `@ProgramName`、`@InstanceName`、`@StartupSetting`、`@SequenceNumber`。对照 `NexAssociatedProgram` 和同设备的 `Program` 身份。 |
| 刷新单元、任务接口 | `data/RefreshUnitIds` 中的 `RefreshUnitId` 或实际子值逐条回查目标 ID。另查 `data/TaskInterfaceVariables` 与 `@version`。 |
| `AxisSettingEntity` | 轴号查 `data/NexAxisGeneralSetting/NexAxisAxisNumber/CurrentValue`。单位、齿轮比、软限位和原点参数，按该轴 XML 的实际节名与字段逐项取值。 |
| 多语言事件 | `data/MultiLanguage/Language/ImportanceType` 的 `@Code`、`@Importance`，保留对应语言和事件层级。 |

任务内仅按有效的数值 `SequenceNumber` 报告配置顺序。缺失、重复或无效的序号单列。跨任务不能拼成全局次序，OEM 排列、调试列表和启动设置都不足以证明实际执行。

查轴别名时，在该控制器的全局 SLWD 中核对 `AT=MC://_MC_AX[n]` 与实际轴号，再查 `N` 对应的用法。不能用列表下标、轴名中的数字或设备名称推断从站归属。

### 驱动侧文件

按 [配置查询](zip-query-paths.md#查配置) 定位 `.param`、`.drive`、`.motor` 等成员。扩展名只用于缩小候选范围，实际按内容判别。可读 XML 按节点路径保留原值，例如 `parameter/@index` 与 `@value`。不能把缺失参数当作零或默认值，不能把驱动文件当成同 ID 的程序正文或变量表。设备标识、连接地址等若显示 `[redacted]`，须注明已遮蔽，不能据此还原实际配置。

### 控制器、通信和服务

| 目标 | 节点与字段 |
|---|---|
| 设备标识与版本 | Device XML 的 `data/ControllerId`、`data/Category`、`data/Family`、`data/ModelName`、`data/MajorVersion` 及实际包版本字段。 |
| 工程连接 | `.CommunicationSetting` 的 `data/StartupMode`、`data/CommsType`、`data/CommsRemortIPAddress`。保留原拼写。 |
| 内置 EtherNet/IP | `data/NexCpuEipTcpIp/NexCpuEipTcpIpIPAddressSettingPort1/CurrentValue`，其他端口按实际节点查。区分连接目标和控制器端口配置。 |
| 操作与内存设置 | 操作设置检查 `NexControllerSetupActionSetting` 对应 XML 的实际子节。内存设置查 `data/NexCpuCjMemorySetting/NexCpuCjMemorySettingTable` 的各项。 |
| EtherNet/IP 连接 | `EipConnectionSetting` 载荷内查 `OriginatorSetting` 和相应 `Address` 字段，核实连接方向及实际父路径。 |
| OPC UA 服务 | `data/Opcua.Section.ServerSetting/Opcua.Field.AutoStartup/CurrentValue`。另按实际字段查 `EndPoint`。字段名内的点是字面字符。 |
| DB 服务 | `data/Db.Section.ServiceSetting/Db.Field.AutoStartup/CurrentValue`，区分服务启动设置和单独的连接配置。 |

只返回查询所需的配置字段。地址与端点按需脱敏，排除凭据、证书正文、密钥和完整连接串。离线配置不能证明在线状态。

### 机架、EtherCAT、PDO 与 I/O

| 目标 | 根或相对路径、属性 |
|---|---|
| CPU/扩展机架 | XML 中核实 `CpuRack/@NetworkId`。X 总线 `.model` 查 `LeftSideBusMaster/Type`、`LeftSideBusMaster/Id`、`LeftSideBusMaster/DeviceName` 与关联网络。 |
| NX 总线 | 主站 XML 查 `CpuRackNXBusMaster/CpuRackNXBusMaster/@VenderID`，端子 `.element` 查 `NXBusSlaveTerminal/@IONetworkID`。 |
| EtherCAT 网络与站 | `NexEcatConfiguration` 相关 XML 或 NRBF 数据记录中查 `DeviceName`、`Profile`、`GUID`、`Discription`，保留原键名及层级。 |
| MDP 模块与端子 | 在 `.dat` 或 `.xml` 中识别 `MdpModule` 或 `MdpSlaveTerminal`。模块查 `@ModelType`、`@EcatNetworkId`、`@ProfileId`、`@IONodeId`、`@DeviceName`、`@SlotIdentifyString`。 |
| PDO 映射 | `MdpModule/PdoMapping` 查 `@Index`、`@BitLength`。相对路径 `PdoMapping/PdoEntry` 查 `@IOPortID`、`@Index`、`@SubIndex`、`@BitOffset`。保留父映射和条目各自的索引与原始进制。 |

按同设备范围核对网络、节点、端口的显式 ID，分别记录各端字段。变量 `AT`、`IOMap`、PDO 条目和轴关联需要逐段证据。缺少连接字段时返回已证实的对应关系和断点，不以同名、槽位顺序或相同位偏移拼接整个拓扑。

## NRBF、内层 ZIP 和私有数据

1. `.dat` 先识别 XML。NRBF 常见前缀是 **9 字节** `00 01 00 00 00 FF FF FF FF`。用 `raw.startswith(b'\x00\x01\x00\x00\x00\xff\xff\xff\xff')` 检查原字节，8 字节切片会漏判。前缀仅用于筛选，须验证记录结构。
2. [只读 NRBF 解析器](../scripts/smc2_nrbf.py) 支持部分 MS-NRBF 1.0 记录：带类型的类、复用元数据、常见基元、字符串、一维零基数组、空值及对象引用。检查根对象、引用目标、可达性和 `MessageEnd`。限 8 MiB、12,000 对象、32,000 条记录、32,000 个成员或数组元素、嵌套深度 32。超限、不支持或记录损坏时仅保留头部证据并报 `unsupported`。禁止调用 BinaryFormatter、加载工程指定的类、执行回调或联网下载。
3. 默认只列结构，明确 `--field` 才尝试输出匹配的值。交叉引用看 `object_id/ref_id`；`location/value_location` 为原字节从 0 起的左闭右开区间。只有结构和类型均匹配的 `System.Guid` 才按混合小端还原。敏感字段、共享敏感引用、部分数组和异常长值会被遮蔽；不能据此保证导出已脱敏。
4. `evidence[].nrbf.stream_end` 是主流末端，`tail_bytes` 是其后总字节数，不等于未解析数。仅支持已观察到的连续 EtherCAT 附加布局：两段带 UTF-8 BOM 的 `EcatProjectEsiData`、`EcatModelSourceExtData`，以及长度和 UTF-16LE 尾标。检查节点结构及两段独立字节长度，位置见 `xml_sections`、`ecat_footer`。未知尾部、缺尾标或长度不符报 `partial`，还要检查 `unparsed_bytes` 与缺口，不能仅凭流结束断言完整。
5. `PK` 只提示 ZIP 候选。验证目录与成员路径，限制嵌套层数、成员数、压缩比、单项与累计解压量。不解压落盘。内层按需验证 XML、JSON 或文本，未识别的私有流标 `private`。对 `StorageData/SysmacStudio.stsdb4` 仅查元数据和有界头部特征。

## 对账、覆盖与回查

- 声明对账按作用域比较 SLWD 与 ST、IST 有效词元。排除注释和字符串，区分成员访问、命名实参、隐式引脚和库调用。只有核实系统身份后才排除 `ENO`、`LOWER_BOUND`、`UPPER_BOUND`、`Clear` 等。列出变量名、类型、引用数、使用状态和备注。用法未覆盖时不能判断未使用。
- 批量按请求筛选 OEM 对象。按需用 `--export` 保存 JSON，核对名称、类型、subtype、GUID、成员路径、字节数、来源、状态和失败原因。记录 XML 路径、JSON 段及字段、文本行或字节偏移。默认每页 40 条、单条内容 3000 字符，注明截断和续查位置。
- 分开统计 ZIP 成员、实体、关联到载荷的唯一实体、打开成员与成功解码成员。查 `.dat` 时另列范围内总数、XML、NRBF 候选及解码成功、失败和未检查数。抽取少量命中回查身份、位置与字段。混合成功与缺口报 `partial`，仅在已声明的检索范围内使用 `not_found`。
- 资料中同一份样本记录了 999 个成员、2118 个 Entity、202 个程序体、71 张变量表、589 个 `.xml` 和 115 个 `.dat`（55 份 XML、60 份 NRBF）。另有 1559 个梯形图段、386 个 IST 和 747 条竖线的统计。仅可在确认同一原件和计数口径时作复测参照。成员匹配数不能直接换算为去重实体数或解码成功数。
