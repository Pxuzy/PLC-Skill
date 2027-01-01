# 定时与状态片段 📘

> 工程：虚构教学片段，非现场工程
> 讲解深度：零基础局部深讲
> 讲解版式：块级
> 模块编号：M01 起按源码逻辑顺序

## 整体功能与关键变量 🧭

**控制目标与范围**：可见代码先调用实例，再按故障优先选择是否写状态，最后刷新就绪值。真实工艺目的未知。

| 变量 | 数据类型 | 方向 | 含义 | 谁写谁读 | 证据等级 |
|---|---|---|---|---|---|
| `tonStable` | 未知；下文仅假设标准非保持 TON | 本段调用并读 Q | 在该教学假设下记录输入持续时间 | 调用写实例、分支读 Q；实际库待查 | 未知 |
| `xRequest` | BOOL；题设声明 | 读 | 调用输入表达式的第一个操作数 | 外部写方未知、本段读 | 已确认 |
| `xPermit` | BOOL；题设声明 | 读 | 调用输入表达式的第二个操作数 | 外部写方未知、本段读 | 已确认 |
| `xFault` | BOOL；题设声明 | 读 | 第一分支条件 | 外部写方未知、本段读 | 已确认 |
| `xRun` | BOOL；题设声明 | 写 | 两个分支的赋值目标；跨调用保持仅作假设 | 本段写、消费者未知 | 已确认 |
| `xReady` | BOOL；题设声明 | 写 | 每次写入许可与非故障的合取结果 | 本段写、消费者未知 | 已确认 |

<a id="m01"></a>

### M01 调用与故障优先选择 🧩

**一句话说清**：故障解除后要再等 200 ms 吗？假设同一个标准非保持 TON 持续被调用，请求和许可在故障期间一直为真且已满 200 ms，解除故障的这次执行就能把 `xRun` 写成 TRUE。

#### 1. 功能定位与执行条件 🎯

**功能定位**：每次执行到此处先调用、再选择分支、最后赋值；在上面的教学假设下才把调用解释为持续计时，不承诺真实调用周期。

**代码职责**：调用 tonStable，按 xFault 或 tonStable.Q AND xPermit 选择是否写 xRun，随后写 xReady。

| 进入条件 | 成立时 | 不成立时 | 依据 |
|---|---|---|---|
| 执行到本片段 | 调用实例并执行后续选择和赋值 | 不执行本片段；外部路径未知 | 可见 L1–7，调用者未提供 |
| `xFault` | L3 写 FALSE | 判断 L4；L4 也假则本次不写 xRun | L2–6 |

**设计依据**：仅看 `xRun=FALSE`，分不出请求刚到，还是已经等够了却被故障挡住。因为故障分支只清 xRun，不会清除定时器已经累计的时间，所以要预测故障解除时能否立即置位，还需要看 L1 的输入持续了多久。

#### 2. 源码 💻

**来源定位**：下方虚构的七行 ST 教学片段（按代码块从 L1 起计），题设 BOOL 声明不在这七行中，实际库及调用者未知。

<!-- src: none；来源/对象：虚构七行 ST 教学片段 -->

```st
tonStable(IN := xRequest AND xPermit, PT := T#200MS); // AI: 按请求与许可的合取结果更新 200 ms 延时
IF xFault THEN // AI: 故障有效时优先处理复位
    xRun := FALSE; // AI: 即使定时到期也要清除运行状态
ELSIF tonStable.Q AND xPermit THEN // AI: 没有故障时才检查到期和当前许可
    xRun := TRUE; // AI: 条件同时成立，记录运行状态
END_IF; // AI: 两条路径都未选中时不改运行状态
xReady := xPermit AND NOT xFault; // AI: 就绪只取决于许可与故障，每次执行都会刷新
```

#### 3. 代码块整体讲解 ⚙️

**处理过程**：

<!-- explanation: L1-L1 -->
L1 把两个 BOOL 的 AND（同时为真）送到 IN 输入使能，把 200ms 时长送到 PT 预设时间，再执行实例调用。在上述标准 TON 假设下，IN 为假清零、重新为真时从零计时，Q 表示持续时间是否到期；本次调用更新的 Q 供 L4 使用。

<!-- explanation: L2-L3 -->
L2–3 的 IF 是分支选择：xFault 为 TRUE 就执行 L3。`:=` 是把右侧值写入左侧目标，故障路径把 xRun 写成 FALSE。

<!-- explanation: L4-L6 -->
L4–6 的 ELSIF 只有前面的 IF 不成立才判断；Q 和 xPermit 同时为 TRUE 才在 L5 写 TRUE，END_IF 关闭选择结构。两条件均不成立时此选择不写 xRun；在已声明的存储假设下才承接前值。

<!-- explanation: L7-L7 -->
L7 在选择结构之后，每次执行到此处都把 xPermit AND NOT xFault 写入 xReady；NOT 取反。它不读取 xRun，因此不能把 xReady 与 xRun 当成同一状态。

**关键逻辑**：请求、许可已连续为真 250 ms，故障仍在。L1 先算出 Q=TRUE，L2 却选中故障分支，L3 写 `xRun=FALSE`，L4 根本不判断。若只把“到期且有许可”的分支排在故障前，两者同真时就会改走置位分支，写出 TRUE。

标准 TON 本次更新后，Q 为真已意味着 IN 为真。若两次读取的许可值一致，仅删掉 L4 的 xPermit 不改变这一局部结果，不能据此推断它能防止故障解除后重启。

**写法好处**：故障优先决定本次写什么，计时则独立更新。这样能沿用故障期间已累计的时间；如果要求解除故障后重新等满 200 ms，当前代码并不保证这一点。实际需求未提供。

**状态变化**：xRun 在故障时写 FALSE、非故障且到期/许可同时为真时写 TRUE、其余本次不写；跨调用保持只在上述假设下成立。xReady 每次更新，不以 xRun 为条件。故障不在 TON 的 IN 表达式中，因此不等于定时清零。

#### 4. 形象示例 🧪

**场景设定**：故障刚解除时，请求和许可都为真。轨迹 A 在故障期间还中断过请求，轨迹 B 只发生故障。对照两次恢复时的 Q 与 Run。表中省去变量前缀 x，均为纸面推演。

**初始状态**：两轨迹各自假设同实例普通存储、无其他写入/初始化、标准非保持 TON，起点前 ET=0、Q=FALSE、xRun=FALSE、xReady=FALSE；仅列本片段执行时刻，输入在注明区间持续不变。

| 阶段/执行 | 输入与原状态 | 本段处理 | 执行结果 |
|---|---|---|---|
| A 第1次 t=0ms | Request=TRUE, Permit=TRUE, Fault=FALSE；前 ET=0,Q=FALSE,Run=FALSE,Ready=FALSE | 建立计时起点；均不命中 | ET=0,Q=FALSE,Run=FALSE,Ready=TRUE |
| A 第2次 t=250ms | 输入持续不变；前 ET=0,Q=FALSE,Run=FALSE,Ready=TRUE | 已持续250ms，到期分支写 TRUE | ET=200ms,Q=TRUE,Run=TRUE,Ready=TRUE |
| A 第3次 t=260ms | Request=FALSE,Permit=TRUE,Fault=TRUE；前 ET=200ms,Q=TRUE,Run=TRUE,Ready=TRUE | IN 假清零，故障清状态 | ET=0,Q=FALSE,Run=FALSE,Ready=FALSE |
| A 第4次 t=270ms | Request=TRUE,Permit=TRUE,Fault=FALSE；前 ET=0,Q=FALSE,Run=FALSE,Ready=FALSE | 重新建立计时起点 | ET=0,Q=FALSE,Run=FALSE,Ready=TRUE |
| A 第5次 t=370ms | 输入自270ms持续不变；前 ET=0,Q=FALSE,Run=FALSE,Ready=TRUE | 重新累计100ms，未到期；本次不写 Run | ET=100ms,Q=FALSE,Run=FALSE,Ready=TRUE |
| B 第1次 t=0ms | 独立起点 Request=TRUE,Permit=TRUE,Fault=TRUE；前 ET=0,Q=FALSE,Run=FALSE,Ready=FALSE | 建立计时起点，故障写 FALSE | ET=0,Q=FALSE,Run=FALSE,Ready=FALSE |
| B 第2次 t=250ms | 输入持续不变；前 ET=0,Q=FALSE,Run=FALSE,Ready=FALSE | 定时已满，仍由故障优先写 FALSE | ET=200ms,Q=TRUE,Run=FALSE,Ready=FALSE |
| B 第3次 t=260ms | 仅 Fault=FALSE，其余持续；前 ET=200ms,Q=TRUE,Run=FALSE,Ready=FALSE | 不需重新计时，到期分支立即写 TRUE | ET=200ms,Q=TRUE,Run=TRUE,Ready=TRUE |
| B 第4次 t=460ms | 输入自 260ms 持续不变；前 ET=200ms,Q=TRUE,Run=TRUE,Ready=TRUE | 到期分支再次写 TRUE | ET=200ms,Q=TRUE,Run=TRUE,Ready=TRUE |
| B 第5次 t=470ms | 仅撤销 Request；前 ET=200ms,Q=TRUE,Run=TRUE,Ready=TRUE | IN 变假，Q 复位；两条分支都不写 Run | ET=0,Q=FALSE,Run=TRUE,Ready=TRUE |

**理解要点**：A 第 4 次和 B 第 3 次都读到“请求真、许可真、故障假”。A 的计时刚从零开始，只有 Ready 真；B 在故障期间就已到期，Run 也变真。B 第 5 次再撤销请求，清掉的是 Q，Run 没有新的写入。

只作纸面对照：保留故障优先分支，假如 L1 的 IN 还要求 `NOT xFault`，B 在 250 ms 时的 Q 就是 FALSE。到 260 ms 故障解除才开始计时。若从此请求、许可持续为真且无故障，最早要等到 460 ms 或之后的首次调用才可置位；原码在 260 ms 已置位。

到表中 460 ms 时两者的 Run 又相同，只看这一刻就看不出差别。读同类代码时，先找必须持续满足的输入，再找使用 Q 时才检查的条件。

#### 5. 程序交互与段间交接 🔗

| 关系 | 来源 | 目标 | 关联变量 | 实际作用 |
|---|---|---|---|---|
| 输入/输出 | 输入写方未知；本段调用和赋值 | 实际消费者未知 | `tonStable.Q`、`xRun`、`xReady` | 调用结果先供本段分支读取；外部消费时机待查 |

**交接要点**：已确认同段先调用后读 Q、随后写 xReady；Task、实例声明、外部写方及消费者均待查，不承诺机械动作。

**批判性审查**：

- **已证实问题**：L3 是明确的复位点。若只撤销请求而没有故障，定时器会复位，已置位的 xRun 却不会随之清除。是否应在请求撤销时停止，取决于未给出的工艺要求。
- **条件风险**：`xRun` 的前值能否延续取决于存储和其他写者。若每次调用都重建定时器实例，轨迹中的连续计时也不成立。
- **待补证问题**：`tonStable` 的库实现、`xRun` 是否还有其他复位方、谁读取它、任务周期均未提供。

**验证状态**：已按表中输入作纸面推演；未执行 PLC 编译、仿真或实机验证，语义审查待人工确认。

<!-- 本段已完 -->
