---
name: chainmaker-performance-doctor
description: 长安链（ChainMaker）性能瓶颈诊断。基于节点日志/指标、节点配置、WASM 合约与 Profile JSON，用固定规则库判定交易池拥塞、交易执行瓶颈、共识延迟、网络通信、状态数据库五类问题，输出带证据编号的优化建议报告。当用户提到长安链/ChainMaker 性能、出块慢、交易上链慢、TPS 低、共识超时、交易池排队、WASM 合约执行慢、bigNumCal/hashCal 性能、节点日志分析、性能瓶颈分析、优化建议时使用。
version: 1.0.0
---

# ChainMaker Performance Doctor

面向长安链（ChainMaker v2.4.x / TBFT 4 节点典型部署）的性能瓶颈诊断 Skill。
核心原则：**规则程序产生事实，LLM 只做解释与建议；绝不编造测量值，绝不声称优化已经生效。**

## 1. 何时触发

用户提出以下任一诉求时使用本 Skill：

- 长安链出块变慢、交易上链慢、TPS 低、区块间隔抖动、共识超时/视图切换增多
- 交易池排队、pending 交易堆积、`FetchTxs` 耗时高
- WASM 合约（Go/WASM）执行慢，需要判断是合约逻辑、实例创建、还是 VM/宿主开销
- 提供节点 `system.log`、节点配置（`chainmaker.yml`）、WASM 合约或已生成的 Profile JSON，要求定位瓶颈
- 要求对已采集的性能数据给出「优化措施 + 风险 + 验证实验方案」

不适用：链码业务逻辑正确性排错、合约源码漏洞审计、与性能无关的功能故障（请转普通排查）。

## 2. 支持的输入（全部可降级，不要求同时存在）

| 输入 | 参数 | 缺失时的行为 |
|---|---|---|
| 节点日志（`system.log.N`） | `--logs <dir\|file> [...]` | 跳过日志类规则，输出 MISSING_EVIDENCE，并在报告第 8 节列出需补数据 |
| 节点配置（`chainmaker.yml`） | `--config <file>` | 仅作为背景信息缺失，不推断配置值 |
| WASM 合约 | `--wasm <file>`（`analyze.py`） | 跳过静态分析；动态分析必须有 WASM |
| 合约方法与执行测试配置 | `--method <name>`、`--samples`、`--warmup` | 无 method 时只做静态分析，动态证据标 UNSUPPORTED |
| 已有 Profile JSON | `--profile <profile.json>` 或 `--analysis <analysis.json>` | 直接复用，不重复跑 VM |

**动态执行当前只支持 `bigNumCal`**（只读适配器复用 `TestInstanceLifecycleMinimal`）。
其它方法会明确返回 `UNSUPPORTED` 并列出支持列表，不会伪造耗时。

## 3. 工具调用流程

```
[可选] wasm 合约 ──► scripts/analyze.py
                       └─ 调用项目根目录的 cm_profiler.py（WABT/Twiggy 静态 + VM 生命周期动态）
                       └─ 产出 analysis.json（归一化证据 + 派生指标）
[可选] 日志/配置 ─────► scripts/diagnose.py ──► diagnosis.json + report.md
[可选] profile.json ──┘        （rules/bottlenecks.yaml 规则求值）
```

发布包内的可独立复现命令（从项目根目录运行）：

```bash
# 复用真实历史 VM 分析产物，输出独立诊断
python3 skills/chainmaker-performance-doctor/scripts/diagnose.py \
  --analysis reports/phase3/demo_a/analysis.json --output out/history-diagnosis

# 模拟日志诊断，保留 SIMULATED 标记
python3 skills/chainmaker-performance-doctor/scripts/diagnose.py \
  --logs demos/scenario_b/logs --config demos/scenario_b/config/chainmaker.yml \
  --simulated --output out/simulated-diagnosis
```

从 WASM 重跑静态分析需要 WABT。重新采集 VM 动态阶段需要 README 中列明的外部 harness。
HTML 和专用测试网适配器使用根目录 `doctor.py`。真实专用链 live 联调待验收。

退出码约定（两个脚本一致）：

| 码 | 含义 |
|---|---|
| 0 | 规则求值完成，个别规则可缺少证据 |
| 1 | 输入非法（WASM 校验失败、规则文件错误） |
| 2 | 用法错误（缺参数） |
| 3 | 外部工具失败 |
| 5 | 动态测量 FAILED |
| 6 | 请求的能力 UNSUPPORTED（如非 bigNumCal 方法） |
| 7 | 动态测量结果正确性校验失败 |
| 8 | 无任何可用证据（只写了 MISSING_EVIDENCE 报告） |

## 4. 规则库（rules/bottlenecks.yaml）

覆盖官方五类问题，每条规则必须包含：`requires`（所需指标）、`condition`（判断条件）、`bottleneck_type`、`evidence_source`、`on_missing`（缺失指标处理）、`probable_causes`、`recommendations`、`verification_steps`、`fact_class`（`CONFIRMED_FACT` / `HYPOTHESIS`）。

求值语义：

- `requires` 中任一指标缺失 → 该规则 `MISSING_EVIDENCE`，而不是判为「正常」。
- 条件为受限表达式（数字、指标名、`+ - * /`、比较、`and/or/not`、`min/max/abs`）。
- 规则只消费**已测量或已从日志解析**的数值；**禁止**用静态指令数推断动态 CPU 热点。
- 跨节点时间戳类规则（如 commit skew）默认 `HYPOTHESIS`：未验证 NTP 同步前不能当事实。

## 5. 证据分级（报告必须显式标注）

| 级别 | 含义 | 来源 |
|---|---|---|
| `MEASURED` | 真实墙钟测量 | VM 生命周期 harness |
| `MEASURED_INSTRUMENTED` | 真实测量但含插桩扰动 | 同上（trace 每个标记点对整个 linear memory 做 SHA-256） |
| `LOG_PARSED` | 从链自身日志内嵌耗时字段解析 | `FetchTxs`/`proposer success`/`consensus cost` 等 |
| `STATIC` | 静态结构与体积，非耗时 | WABT / Twiggy |
| `NATIVE_PROXY` | 纯 Go 算法基准，非 WASM 运行时间 | poc-go-bench |
| `SIMULATED` | 人工构造的演示数据，非真实采集 | demo B fixture |
| `MISSING_EVIDENCE` | 缺少判断所需数据 | — |

`MEASURED_INSTRUMENTED` 不得表述为「无扰动基线」；报告必须披露插桩成本参考值（同一台机器上一块 8 MiB 内存做 SHA-256 的实测毫秒数）。

## 6. 报告格式（report.md 固定 8 节）

1. **分析对象与环境** — 合约 SHA256、方法、模式、VM/libwasmer 版本、trace 模式、日志范围、是否模拟
2. **性能瓶颈及优先级** — 按优先级排序的瓶颈清单（含规则 ID、类别、严重度）
3. **对应证据、指标、日志或函数** — 每条结论的证据编号 `EV-xxx`、指标值、日志行号/函数名
4. **已确认事实与根因假设** — 严格分开：`CONFIRMED_FACT` 与 `HYPOTHESIS`
5. **具体优化措施** — 针对瓶颈的可执行动作（合约/VM/参数/部署层面）
6. **优化风险** — 每项措施的副作用与回滚代价
7. **验证实验方案** — 可复现命令、对照组、判定阈值
8. **尚需补充的数据** — `MISSING_EVIDENCE` 清单与采集方式

写报告时：

- 所有数字必须来自 `diagnosis.json` 的 `metrics` / `facts`，并带证据编号。
- 不得把 `MISSING_EVIDENCE` 写成「没有问题」。
- 不得声称任何优化「已生效」；只能写「预期改善」与验证方案。
- 模拟数据必须在标题、第 1 节、以及每条事实的 `evidence_class` 中标注 `SIMULATED`。

## 7. 目录结构

```
skills/chainmaker-performance-doctor/
├── SKILL.md
├── scripts/
│   ├── analyze.py        # WASM/VM 证据采集 Adapter -> analysis.json
│   └── diagnose.py       # 日志/配置/分析结果 -> 规则求值 -> diagnosis.json + report.md
├── rules/
│   └── bottlenecks.yaml  # 五类问题规则库
└── references/
    ├── chainmaker_metrics.md
    └── wasm_diagnostics.md
```

## 8. 明确不支持（不得假装支持）

- Wasmer 函数级动态 CPU 采样/指令插桩（需要修改 VM 或重编译 fork）
- 无扰动（trace-free）VM 阶段基线
- 非 `bigNumCal` 方法的动态测量（需要新增 Go 测试）
- 真实四节点网络的压测：**禁止**对正在使用的四节点网络做压测或写操作；只读日志除外
- MaxBFT/Raft/Solo 共识的规则判定（现有日志语义来自 TBFT 源码核对）
