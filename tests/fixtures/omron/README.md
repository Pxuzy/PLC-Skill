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
| `work/01-Factory/` | [ProjetoFinal.smc2](https://github.com/Ballordin/AUTOMATION-Automated-Integration_Expedition-Factory/blob/e9ce945667d1ff674e6cceab5be580669aff696a/plc_programming/ProjetoFinal.smc2) · [LICENSE](https://github.com/Ballordin/AUTOMATION-Automated-Integration_Expedition-Factory/blob/e9ce945667d1ff674e6cceab5be580669aff696a/LICENSE) | 21 个梯形图正文、487 段、12 个 ST 正文，核对原始段、草图、候选逻辑、声明与引用 | 26 |
| `work/02-MultiTask/` | [ModeManagerLib.smc2](https://github.com/kmu2030/ModeManagerLib/blob/bd13a2fb6e323fc8de9a0f3704328e521ca3af1d/ModeManagerLib.smc2) · [LICENSE](https://github.com/kmu2030/ModeManagerLib/blob/bd13a2fb6e323fc8de9a0f3704328e521ca3af1d/LICENSE) | 3 个任务、23 条关联；225 个正文中 171 个受保护，全量查询保留完整缺口清单 | 14 |
| `work/03-Motion/` | [Simumatik_Introduction_to_Motion_Control.smc2](https://github.com/kmu2030/Motion-control-on-Simumatik-with-Sysmac-Studio/blob/b1763ed8ad0ac13928b3166a0c34ed19a7c17bef/Simumatik_Introduction_to_Motion_Control.smc2) · [LICENSE](https://github.com/kmu2030/Motion-control-on-Simumatik-with-Sysmac-Studio/blob/b1763ed8ad0ac13928b3166a0c34ed19a7c17bef/LICENSE) | 2 个轴，核对设定、变量 AT 绑定、驱动和电机参数 | 19 |

在新环境中，按需创建相应目录，下载表中的原文件及同版本的 `LICENSE`（使用 Download raw file，不要保存网页），再将原件复制为同目录、同名的 `.zip`。缺少整个案例目录时测试会显示 `skipped`；已建目录但文件不全、版本不符或另套一层 ZIP 时测试失败。运行不联网。

在仓库根目录执行：

```sh
python -B -m unittest discover -s tests -p test_omron_public_samples.py -v
python -B -X utf8 skills/plc-omron-code-locator/scripts/smc2_query.py tests/fixtures/omron/work/01-Factory/ProjetoFinal.zip text Botao_START --all --whole-word
```

第二条命令应定位到 5 条记录：`Main_Etapas` 第 1、2、11 段，以及 `Input_Fisico`、`Input_Dig` 各第 1 段。用 `var Botao_START --all --name-only` 则应区分外部声明与全局声明。

三组共 59 对查询。按[五项验收标准](../../../docs/maintenance/locator-evaluation.md)独立核对归档目录、OEM 对象和原始载荷：共 1079 个非目录文件，`get --all --part both --full` 中的 2571 条声明原行、72 份 ST 正文、487 段梯形图逐条回查，并核实 171 个受保护程序体的缺口。未纳入本次正文与声明查询的文件只计清点，不计解码成功。

用 `ladder Program0 --type Program --logic --full` 可取工厂样本的 487 段。146 段符合候选分析条件，341 段不推断。该计数用于检测解析行为变化，不是正确率，也不代表拓扑已经过 Sysmac Studio 核验。

[自动化测试](../../test_omron_public_samples.py) 校验固定 SHA-256、归档结构、两种扩展名的批查结果和关键业务字段，不验证实机运行。第三方工程可能包含日志、通信配置和原作者元数据；原件、ZIP 和许可仅在本地被忽略的 `work/` 目录保存，不要强制暂存，不随 Skill 分发。
