# PLC 厂商官方资料与适用范围

## 厂商资料入口

| 厂商/资料 | 可支持的结论范围 | 限制 |
|---|---|---|
| [Siemens Diagnostics Overview for S7-1200/S7-1500](https://support.industry.siemens.com/cs/attachments/109752283/109752283_Diagnostic_Overview_DOC_V10_en.pdf) | 官方 V1.0 文档（2018-09）按系统/设备诊断、程序错误和过程诊断等场景整理诊断入口，包括 TIA Portal 在线功能、Trace、错误 OB、诊断指令及 HMI 报警。 | 仅是 S7-1200/S7-1500 诊断概览，文中以 S7-1500 CPU/Comfort Panel 举例；不能外推到所有 Siemens 产品/版本，具体方言和工程结构须另行核对。 |
| [Omron Sysmac Studio 产品规格](https://www.ia.omron.com/products/family/3077/specification.html) | 面向 NJ/NX/NY 控制器的 Sysmac Studio Ver.1 规格页（页面标注更新于 2026-10-01）说明 Cross Reference 可列出变量、数据类型、I/O 端口、函数和功能块的使用位置。 | 这是软件规格，不是某个工程的交叉引用结果；使用时仍需核对控制器、软件版本及目标对象。 |
| [Beckhoff TwinCAT PLC Intro: GVL](https://infosys.beckhoff.com/content/1033/tc3_plc_intro/2530218891.html)、[I/O 配置概览](https://infosys.beckhoff.com/content/1033/tc3_io_intro/1094759563.html)、[EventLogger](https://infosys.beckhoff.com/content/1033/tceventlogger/12332564491.html) | 官方页说明 GVL 用于声明/编辑/显示全局变量；I/O 配置包含设备、过程映像和映射；TcEventLogger 消息使用 Source ID/Event ID 并由客户端呈现。 | 页面是术语和证据入口，不代表目标工程有这些配置；EventLogger 组件、TwinCAT/运行时版本须与实际项目匹配。 |
| [Delta ISPSoft 产品页](https://www.deltaww.com/en-US/products/PLC-Programmable-Logic-Controllers/3598?categoryCode=060301) | Delta 官方产品页将 ISPSoft 标为 Programming Software 并链接 Download Center。 | 须核对 PLC 系列、ISPSoft 版本和相应的 ST 手册章节，不能仅凭产品页确定某条指令的行为。 |

厂商专属问题须先确认品牌、产品线、软件/固件版本和工程对象，再引用匹配资料的具体章节。资料只用于支持其明确陈述的窄事实；项目结构、调用关系、I/O 连线、事件记录和运行结果仍须工程或运行时证据。
