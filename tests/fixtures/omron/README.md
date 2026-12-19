# 欧姆龙真实工程测试案例

这三份样本是公开项目里原有的 Sysmac Studio 工程，并非合成数据。**每个 ZIP 都是对应 SMC2 的逐字节副本，只改扩展名。** 不要把 `.smc2` 拖进新建的压缩包，也不要解压后重新压缩。

## 打开 ZIP 后是什么样

以 `01-Factory/ProjetoFinal.zip` 为例，共 160 个文件，另有 2 个目录。以下是实际结构节选，GUID 只显示前 8 位，右侧为核对 OEM 后补充的说明。

```text
ProjetoFinal.zip
└── 68ca3270…/
    ├── 68ca3270….oem                    工程对象树
    ├── 68ca3270….manifest               清单
    ├── 5e18bb1f….xml                    控制器配置（ModelName = NX1P2）
    ├── 5e18bb1f….CommunicationSetting   通信设置
    ├── 5e18bb1f….zip                    工程原有的内部成员
    ├── 34093a1d….xml                    PrimaryTask 任务配置
    ├── 990695f8….xml                    全局声明（SLWD）
    ├── a3d3ee98….xml                    Program0 的变量表（SLWD）
    ├── d7ef5012….xml                    Main_Etapas 梯形图（拼接 JSON）
    ├── f1c207a1….xml                    Input_Dig 梯形图（拼接 JSON）
    ├── cf9bdba6….xml                    NodeDatRead 的 ST 正文
    ├── 14e3d9da….dat                    数据成员之一
    └── StorageData/
        └── SysmacStudio.stsdb4
```

第一层不是一个名为 `ProjetoFinal.smc2` 的文件。程序名也不是文件夹名：先在 `.oem` 找到 `Program0` 定义，再用其 `Variables`、`PouBody` 子对象的 ID 匹配文件。这里的 116 个 `.xml` 并非都使用 XML 语法。不要把该项目中的 GUID 当成其他工程的固定路径。

## 本地装入与复测

| 目录（相对本页） | 固定版本的原始文件及许可 | 检查内容 | 查询对数 |
|---|---|---|---:|
| `work/01-Factory/` | [ProjetoFinal.smc2](https://github.com/Ballordin/AUTOMATION-Automated-Integration_Expedition-Factory/blob/e9ce945667d1ff674e6cceab5be580669aff696a/plc_programming/ProjetoFinal.smc2) · [LICENSE](https://github.com/Ballordin/AUTOMATION-Automated-Integration_Expedition-Factory/blob/e9ce945667d1ff674e6cceab5be580669aff696a/LICENSE) | 21 个梯形图正文、487 段、12 个 ST 正文，核对原始段、草图、候选逻辑、声明与引用 | 33 |
| `work/02-MultiTask/` | [ModeManagerLib.smc2](https://github.com/kmu2030/ModeManagerLib/blob/bd13a2fb6e323fc8de9a0f3704328e521ca3af1d/ModeManagerLib.smc2) · [LICENSE](https://github.com/kmu2030/ModeManagerLib/blob/bd13a2fb6e323fc8de9a0f3704328e521ca3af1d/LICENSE) | 3 个任务、23 条关联；225 个正文中 171 个受保护，全量查询保留完整缺口清单 | 21 |
| `work/03-Motion/` | [Simumatik_Introduction_to_Motion_Control.smc2](https://github.com/kmu2030/Motion-control-on-Simumatik-with-Sysmac-Studio/blob/b1763ed8ad0ac13928b3166a0c34ed19a7c17bef/Simumatik_Introduction_to_Motion_Control.smc2) · [LICENSE](https://github.com/kmu2030/Motion-control-on-Simumatik-with-Sysmac-Studio/blob/b1763ed8ad0ac13928b3166a0c34ed19a7c17bef/LICENSE) | 2 个轴，核对设定、变量 AT 绑定、驱动和电机参数 | 26 |

在新环境中，按需创建相应目录，下载表中的原文件及同版本的 `LICENSE`（使用 Download raw file，不要保存网页），再将原件复制为同目录、同名的 `.zip`。缺少整个案例目录时测试会显示 `skipped`；已建目录但文件不全、版本不符或另套一层 ZIP 时测试失败。运行不联网。

在仓库根目录执行：

```sh
python -B -m unittest discover -s tests -p test_omron_public_samples.py -v
python -B -X utf8 skills/plc-omron-code-locator/scripts/smc2_query.py tests/fixtures/omron/work/01-Factory/ProjetoFinal.zip text Botao_START --all --whole-word
```

第二条命令应定位到 5 条记录：`Main_Etapas` 第 1、2、11 段，以及 `Input_Fisico`、`Input_Dig` 各第 1 段。用 `var Botao_START --all --name-only` 则应区分外部声明与全局声明。

三组共 80 对查询（原 59 对，每个工程另加 7 对 DAT 查询），每对比较同一工程的 `.smc2` 与同字节 `.zip`。按[五项验收标准](../../../docs/maintenance/locator-evaluation.md)独立核对归档目录、OEM 对象和原始载荷：共 1079 个非目录文件，`get --all --part both --full` 中的 2571 条声明原行、72 份 ST 正文、487 段梯形图逐条回查，并核实 171 个受保护程序体的缺口。未纳入具体解析查询的文件只计清点，不计解码成功。

## 原图连接核对

用 `ladder Program0 --type Program --logic --full` 可取工厂样本的 487 段。486 段给出候选通流网络，其中 146 段另有普通单线圈候选式。余下 1 段有 187 个横向图元及 43 条竖线，超过合计 80 项的限制，只返回原段和原因。按归档字段回查 1,548 个候选节点、1,083 条直接上游关系及 793 个调用的 3,174 个引脚。此项检查内部一致性，不验证实际接线。

[连接基准](factory-ld-reference.json) 来自同一固定版本的[项目报告中的 Sysmac Studio 截图](https://github.com/Ballordin/AUTOMATION-Automated-Integration_Expedition-Factory/blob/e9ce945667d1ff674e6cceab5be580669aff696a/docs/25547_EEC2_TP.pdf)（PDF SHA-256：`8b4f5a657c41ae2dc0a3ab850f9fdb425c3bf6dd0a756972ff525c9013ac539d`）。按图抄录直接上游与末端，只保存索引、段号和摘要。基准顺序对应 PDF 页码与界面段号如下：

| 基准序号 | PDF 页 | 界面段号（从 0 起） |
|---|---:|---|
| 1 | 31 | 0 |
| 2–3 | 15 | 1、2 |
| 4–5 | 18 | 15、22 |
| 6 | 17 | 23 |
| 7 | 20 | 8 |
| 8–9 | 21 | 0、1 |
| 10–12 | 22 | 0、1、2 |
| 13–15 | 24 | 9、10、11 |

脚本的段号在每个程序体内从 1 起。按[逐段核对方法](../../../skills/plc-omron-code-locator/references/zip-query-paths.md#与原始梯形图逐段核对)，这 15 段（78 个图元、67 条直接上游、23 个末端）与图相符。其余 472 段缺完整对应原图，整体预期 `incomplete`。这是定向回归，不是盲测，不外推全工程准确率，不代表在本机打开过 Sysmac Studio。

## 非加密 DAT 核对

三份工程共 14 个 DAT（8 个 XML，6 个 NRBF）。每份对两个 NRBF 成员查结构，并对较大的成员查 5 个字段。6 个流共有 1,102 个对象，3 个带 EtherCAT 双 XML 和尾标。用原始字节独立核对 `CycleUnit_` 18 项、`StationAddress` 2 项、`PdoMapping1600/` 12 项；从尾标反向取两段 XML 核对长度和 3 个 `Size` 属性。另核对两处序号值被遮蔽。不按此结果推断其他私有格式或受保护程序可读。

[自动化测试](../../test_omron_public_samples.py) 校验固定 SHA-256、归档结构、两种扩展名的批查结果和关键业务字段，不验证实机运行。第三方工程可能包含日志、通信配置和原作者元数据；原件、ZIP 和许可仅在本地被忽略的 `work/` 目录保存，不要强制暂存，不随 Skill 分发。
