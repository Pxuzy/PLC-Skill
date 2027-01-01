# PLC-Skill

两个独立的 PLC 技能。可以只安装其中一个，也可以同时安装，由模型根据请求选择。

| 技能 | 适用材料与用途 | 示例 |
|---|---|---|
| [plc-code-explainer](skills/plc-code-explainer/SKILL.md) | 多品牌可读源码、导出和梯形图，讲解执行条件、读写关系和扫描周期，生成学习手册 | 这段 ST 中条件变假后，为什么输出仍保持上次的值？ |
| [plc-omron-code-locator](skills/plc-omron-code-locator/SKILL.md) | 欧姆龙 Sysmac Studio SMC2 工程，定位对象、声明、正文和配置，导出单个 ST 功能块 | 把这个 SMC2 中的 FB_Count 导出为 .st 文件。 |

## 安装

将 `skills/` 中所需的整个技能文件夹复制到所用工具的技能目录，或在那里解压对应的 ZIP。确认目录结构为 `<技能目录>/<技能名>/SKILL.md`。更新前先备份旧目录，避免同时启用同一技能的新旧入口。

- 两个入口均只声明 `name` 和 `description`，独立保留 MIT 许可。无需配置特定模型、账号或安装路径。
- 讲解技能的脚本使用 Python 3.9+。严格 Markdown 校验还需安装 [渲染依赖](skills/plc-code-explainer/scripts/requirements-markdown.txt)。
- 定位技能自带离线查询脚本，使用 Python 3.9+ 标准库。两个技能都只读用户的原始材料。

## 查询欧姆龙工程

从仓库根目录运行以下示例，把示例路径、对象名和变量名换成实际值。

**要完整 FB 源码文件时只需一条命令**。把输出路径换成仓库和工程外、已有本地目录中的新文件：

```sh
python -B -S -X utf8 skills/plc-omron-code-locator/scripts/smc2_query.py "sample.smc2" get "ServoControl" --export-st "../exports/ServoControl.st" --fallback-raw "../exports/ServoControl.source.zip"
```

脚本校验后只返回短回执，不需要模型解析大 JSON。正常只生成 `.st`（`format=st`）：按变量表重建声明，保留正文，`EC` 作为可逆注释。仅当来源完整但属性、类型或地址无法转换时，改为生成原文包（`format=source_zip`），包含原始变量表、独立正文和校验清单。**只接受 ST 时省略 `--fallback-raw` 和备用路径**。

遇到截断、歧义、受保护、来源损坏或目标已存在时停止，不覆盖文件。重建结果未经 Sysmac Studio 导入或编译验证。导出物包含源码，请勿入库。只查询位置或分析局部逻辑时用下面的命令，不写文件。

```sh
python -B -X utf8 skills/plc-omron-code-locator/scripts/smc2_query.py "sample.smc2" find "Main"
python -B -X utf8 skills/plc-omron-code-locator/scripts/smc2_query.py "sample.smc2" get "ServoControl" --lines 320:380
python -B -X utf8 skills/plc-omron-code-locator/scripts/smc2_query.py "sample.smc2" text "xReady" --scope "Main" --scope-type Program --whole-word --compact --context 8
python -B -X utf8 skills/plc-omron-code-locator/scripts/smc2_query.py "sample.smc2" xref "xReady" --scope "Main" --scope-type Program --compact
python -B -X utf8 skills/plc-omron-code-locator/scripts/smc2_query.py "sample.smc2" ladder "Cycle" --type Program --segment 2 --logic --full
```

同一工程的多项独立查询可以通过 `batch` 共用一次启动。取完整记录时移除局部选项（`--compact`、`--context`、`--lines`），加 `--full` 并核对 `coverage.result_complete`。按需导出、驱动参数和续查方法见 [按范围查询 SMC2](skills/plc-omron-code-locator/references/zip-query-paths.md)。梯形图的原始字段与候选逻辑分开返回，后者不代表已验证的连线。NRBF 二进制仅识别签名，私有流和受保护的程序体不作解码。

## 验证与打包

在仓库根目录执行。以下命令重新生成 `dist/` 中的两个同名 ZIP。

```sh
python -m pip install -r skills/plc-code-explainer/scripts/requirements-markdown.txt
python -B -m unittest discover -s tests
python -B skills/plc-code-explainer/scripts/validate_skill.py skills/plc-code-explainer --strict --runtime
python -B skills/plc-code-explainer/scripts/validate_skill.py skills/plc-omron-code-locator --runtime
python -B skills/plc-code-explainer/scripts/validate_template_index.py skills/plc-code-explainer/references/template-index.md
python -B skills/plc-code-explainer/scripts/validate_template_format.py skills/plc-code-explainer
python -B tools/package_skills.py
```

每个 ZIP 只包含一个技能目录。仓库维护文档、评测、测试工程和本地配置均留在包外。定位技能按[五项验收标准与对照测试](docs/maintenance/locator-evaluation.md)核查工程成员清点、数据追溯、缺口披露、原文与推断分离、按需读取。清点完整不等于所有内容都已解码。

## 分支维护

本分支的两个技能分别从 `skills/` 下的同名目录安装。用 `tests/` 验证双技能版本，用 `tools/package_skills.py` 分别打包。Git 只跟踪源码，生成的 ZIP 留在本地。

原单技能版本的维护资料和回归用例保留在 `docs/` 和 `evals/`。其中依赖根目录 `SKILL.md` 的用例适用于 `main` 的单技能布局。Git 隐私检查仍使用 [仓库维护门禁](docs/maintenance/governance.md)。

## 可选命令行工具

[欧姆龙工具](tools/omron/omron-smc2-xml-workflow.md) 保留原仓库的归档清点和特定布局下单个 ST 功能块查询能力。它们留在仓库中，两个技能可单独使用。显式导出 Markdown 时，工具会使用仓库内的讲解文档校验器。
