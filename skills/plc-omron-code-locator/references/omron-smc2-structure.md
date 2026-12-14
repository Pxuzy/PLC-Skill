# Omron SMC2 工程结构与对象定位

先用 ZIP 目录确定有哪些成员，再用 `.oem` 核对对象归属。下列布局和类型来自 Sysmac Studio 工程资料，按当前归档验证。最小读取范围见 [查询路径](zip-query-paths.md)，具体字段见 [载荷格式](smc2-format.md)。

## 物理目录

常见布局如下。尖括号表示占位符，同一行列出同类文件。多个成员可以共用一个 GUID。

```text
<工程>.smc2
└── <Solution GUID>/
    ├── <Solution GUID>.oem
    ├── <Device GUID>.xml  <Device GUID>.CommunicationSetting  <Device GUID>.zip
    ├── <GUID>.xml  <GUID>.dat  <GUID>.BookmarkGroup
    ├── <GUID>.model  <GUID>.element
    ├── <GUID>.manifest  <GUID>.log
    ├── <GUID>.NexBreakpointGroup  <GUID>.ValidationResults
    ├── <GUID>.NexBuildResults  <GUID>.NexBuildVerifierGroup  <GUID>.NexTransferInformation
    └── StorageData/SysmacStudio.stsdb4
```

- 从中央目录枚举全部 `.oem`，用其实际父路径、Solution 和 Device 身份确定范围。首条目录记录不能确定根。允许额外目录、非 GUID 名、无扩展名和多个 OEM。无 OEM 时仍可查成员，标注对象归属未知。
- `.xml` 可装 XML、SLWD 或拼接 JSON。`.dat` 可装 XML、NRBF 或未知格式。两者同名时分开登记，按目标字段打开相应成员。硬件和通信问题另查 `.model`、`.element`、`.CommunicationSetting`。
- `.BookmarkGroup` 和 `.NexBreakpointGroup` 多为书签与断点。清点时保留，源码查询默认跳过。版本和环境信息按需查 manifest、log、StorageData。构建、校验与传输记录只在相关问题中读取。
- 内层 ZIP 可能含无扩展名或十六进制命名的私有流。只有明确查询内层或外层证据不足且有相关线索时，才在预算内只读检查。

## OEM 对象树

按命名空间安全解析 XML。遍历自闭合和成对的 `Entity`，跨 `ChildEntities` 等包装节点保留最近的 Entity 父级。保留 `Group`、未命名节点和未知类别。不要依赖属性顺序、标签前缀、树深或显示语言。

| 线索 | 用法 |
|---|---|
| `name`、`DN` | 分别查原名和显示名。先精确再模糊，返回同名候选的完整父路径。 |
| `id`、`type`、`subtype` | 在所选 OEM、设备及父级范围内核实身份。GUID 只在规范比较时转换，保留原值。重复 ID 分开登记。 |
| `version`、`dateCreated`、`dateLastModified`、`trackingId` | 对象版本与跟踪线索。区分对象、控制器、工程和 IDE 版本。 |
| `Members`、角色子实体、显式路径或 ID 引用 | 记录来源节点、目标、关系及冲突。只在已核实的归档范围内匹配引用，禁止访问外部 URI。 |

归档成员的同名匹配、OEM 的父子关系和逻辑中的调用或调度分别取证。只有目标角色、成员和引用一致且唯一时才能自动读取。重复路径、跨设备重名或引用冲突须列出候选与原因，禁止静默取首项。

## 界面类别到载荷

按对象类型和实际子树查找，表中箭头表示检索方向，可能跨多层。若根节点无同名文件，继续沿子实体和显式引用查目标。只有对象树信息时保留该层证据。

| 界面目标 | OEM 入口与角色 | 优先核对的载荷 |
|---|---|---|
| 配置和设置、控制器型号 | `Solution` → `Device` | 设备 ID 的 XML 与通信设置分开查。 |
| 编程、POU | `Program`、`Function`、`FunctionBlock` → `Variables`、`PouBody` | 按所属角色 ID 找声明和程序体。整个程序须枚举全部并列程序体，每体再区分 JSON 段，遇嵌套定义核实作用域。 |
| 数据、全局变量、类型 | `Variables`、`DataType` | 全局表按父级和作用域确认，查自身 ID 的 SLWD 或类型 XML。 |
| 任务设置 | `TaskConfiguration` → `NexTask`、`NexAssociatedProgram` | 查任务 XML 和显式关联。另核 `DebugProgramSetting`，调试列表不能代替任务配置。 |
| 运动控制、轴和轴组 | `MotionSettingEntity` → `AxesRootEntity`、`AxesGroupsRootEntity`、`AxisSettingEntity` | 单轴通常各有 XML。分别查 `AxesSettingTableEntity`、`AxesMonitorTableEntity`、`AxesTestEntity`，区分设置、监视、测试。 |
| Cam、事件、数据跟踪、监视 | `CamEditor`、`EventTable`、`DataTraces`、`Watch` | 事件先查直连 XML。其余按目标查子项、引用和相关资源。 |
| EtherCAT、MDP、PDO | `NexEcatConfiguration`、`NexEcatMdp`、`NexMdpConfiguration` | 查主从站和模块各自的 `.dat` 或 `.xml`，按内容区分网络记录和映射表。 |
| CPU/扩展机架、X 总线、NX 总线 | `NxCpuRack`、`LeftSideBusConfiguration`、`NexNXBusConfiguration` | 机架和主站 XML、X 总线 `.model`、NX 端子 `.element`，核对网络 ID。 |
| I/O 映射 | `IOMap` | 查自身、引用、变量地址与端口标识。零字节成员仅证明该成员为空，内层 ZIP 的归属仍需验证。 |
| 控制器设置 | `NexControllerSetup` → `NexControllerSetupActionSetting`、`NexControllerSetupEipSetting`、`NexControllerSetupMemorySetting` | 分别查操作、内置 EtherNet/IP、内存设置的子项 XML。 |
| OPC UA | `OpcUaSetting` → `OpcUaServerSetting`、`OpcUaClientSetting` | 分查服务端与客户端。状态、证书、签发者见 `OpcUaServerStatus`、`OpcUaServerCertificateSetting`、`OpcUaIssuerSetting`，仅记录必要元数据。 |
| 主机连接、数据库、EtherNet/IP | `HostConnections`、`DbConnection` → `DbServiceSetting`、`DbConnectionSettingRoot`，另查 `EipConnectionSetting` | 区分服务 XML、连接参数和 `DbServiceMonitor`、`DbConnectionMonitor` 监视项。 |

## 链接和占位

- `SourceHolder`、`PouBodySourceHolder` 可含链接信息。检查 `data/SectionUsingMCOrMcr` 和 `data/CxilLinkInformationListTable/CxilLinkInformationList` 的 `@Offset`、`@FileNameWithoutExtension`。用显式引用回查实际 `PouBody`，链接本身不能算源码。
- `PouIFLibraryHolder`、`PouIFLibrary` 按库引用处理，查 `ReferredLibraries/Library` 的可见库名。对 `Inline` 先核实独立成员，再沿父级找宿主，详见载荷格式。
- 根无成员时核对下级与引用。确认空容器才记 `empty`，明确未配置或仅在线可用才记 `not_configured`。未解析、超出预算和关联未明各自说明。
