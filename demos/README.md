# Phase 3 演示场景（ChainMaker Performance Doctor）

两个场景都通过 Agent Skill 的标准入口调用，**规则引擎产生事实，报告只解释事实**。

| 场景 | 数据性质 | 证明的能力 | 一键命令（在 `cm-profiler-poc/` 下执行） |
|---|---|---|---|
| A. compute.bigNumCal WASM/VM 分析 | **REAL**（真实采集，插桩已披露） | 静态 WABT/Twiggy + 真实 VM 生命周期测量 + 正确性校验 + 规则判定 | `python3 demos/scenario_a/run.py --reuse` |
| B. 多节点共识/执行日志诊断 | **SIMULATED**（脚本确定性生成） | 日志语义解析 + 五类规则库 + 缺失证据报告 + 跨节点偏差降级为假设 | `python demos/scenario_b/run.py` |

> **禁止**对正在使用的四节点网络做压测或写操作。两个场景都不连接任何运行中的链：
> A 只调用本机只读 Go 测试，B 只读本地 fixture 日志。

---

## 场景 A：真实 compute.bigNumCal 的 WASM 性能分析与 AI 优化建议

### 输入

| 项 | 值 |
|---|---|
| WASM | `data/compute-go-cvw.wasm`（SHA256 `e8b1fe36…2507`） |
| 方法 / 模式 | `bigNumCal` / `runtime` |
| 动态 Adapter | `chainmaker-vm-wasmer v2.4.0 :: TestInstanceLifecycleMinimal` |
| 采样 | `--samples 30 --warmup 3 --trace-mode audit` |

### 命令

```powershell
python demos/scenario_a/run.py                     # 完整运行（analyze + diagnose + 校验）
python demos/scenario_a/run.py --samples 10        # 更短
python demos/scenario_a/run.py --reuse             # 复用已有 analysis.json
```

前置条件：WSL `Ubuntu-24.04`、`go1.25.0`、已构建 `libwasmer.so`、WABT 1.0.34
（见 [动态 harness 配置](../README.md#动态-harness-配置)）。

### 原始证据与产物

```
reports/phase3/demo_a/
├── analysis.json                        ← 归一化证据 + 派生指标（cm-doctor/analysis-v1）
├── diagnosis.json                       ← 规则求值结果（cm-doctor/diagnosis-v1）
├── report.md                            ← 固定 8 节报告
└── raw_analysis/
    ├── profile.json                     ← cm_profiler.py 统一 profile（静态/实测/不支持分块）
    ├── opcode_distribution.json         ← 静态 opcode 分布 + 三方对账
    ├── function_inventory.json          ← 函数级静态指令数 / body 字节
    ├── wasm_size_report.json            ← section / Twiggy
    ├── timeline.json                    ← 阶段级事件时间线（仅 audit 模式）
    └── summary.md
```

### 预期结果（`expected_result.json`）

- `dynamic.status == "MEASURED"`，`correctness.ok == true`（10 项检查全 PASS）
- `timeline.json` 存在（audit 模式），扰动级别 `TRACE_INSTRUMENTED_NOT_BASELINE`
- 触发规则集合 **恰好** `{EX-003}`（Fresh VM 实例创建/初始化成本与单次调用耗时同量级）
- `EX-001/002/004` 属于「已测且未超标」，不是缺失证据
- 报告 8 节齐全，无规则求值 ERROR
- 报告明确声明：`instance_to_call_p50_ratio` 只是两个阶段 P50 的比值，**不是交易总耗时占比**；
  插桩数据只能支持阶段开销观察，不能断定无扰动瓶颈

参考观测值（P50，含插桩；运行值随机器负载小幅浮动）：

| 阶段 | P50 |
|---|---:|
| new_instance_instantiate | 2.675 ms |
| wasi_start | 3.756 ms |
| new_instance_total | 8.342 ms |
| call_method | 14.743 ms |
| guest_business_call | 4.882 ms |
| close_total | 9.502 ms |

派生：`vm.instance_to_call_p50_ratio = 0.5658`（阈值 ≥ 0.5，仅表示两个阶段 P50 同量级）、
`vm.guest_business_share = 0.3311`。
`instrumentation_reference_ms` 为当次同机 8 MiB SHA-256 参考耗时（本次 2.1 ms，仅披露，**不**从任何测量值中扣除）。

---

## 场景 B：多节点共识/执行瓶颈的日志分析与规则诊断

> ⚠️ **SIMULATED**：`demos/scenario_b/logs/system.log.1..4` 由
> `generate_simulated_logs.py` 确定性生成，模仿 ChainMaker v2.3.5 TBFT 日志字段。
> **不是任何真实网络的采集结果**，禁止用于真实容量结论。文件首行亦带
> `# SIMULATED FIXTURE - NOT REAL CHAINMAKER DATA`。

### 输入

| 项 | 值 |
|---|---|
| 日志 | `demos/scenario_b/logs/system.log.1..4`（4 节点，高度 101–112） |
| 配置 | `demos/scenario_b/config/chainmaker.yml`（TBFT、pool_size=20000、leveldb） |
| 标记 | `--simulated`（所有事实 `evidence_class=SIMULATED`） |

### 命令

```powershell
python demos/scenario_b/run.py                          # 重新生成 fixture + 诊断
python demos/scenario_b/run.py --no-regen               # 复用现有 logs/
python demos/scenario_b/run.py --force-fallback-yaml    # 无 PyYAML 环境回归
```

### 原始证据与产物

```
demos/scenario_b/logs/system.log.1..4     ← 输入 fixture（模拟，带首行声明）
reports/phase3/demo_b/
├── diagnosis.json                        ← metrics / facts / missing_evidence / rule_results
└── report.md                             ← 固定 8 节报告（标题与第 1 节标注 SIMULATED）
```

### 预期结果（`expected_result.json`）

- 触发 11 条：`TP-001 TP-002 EX-005 CS-001 CS-003 CS-004 NW-001 NW-002 ST-001 ST-002 ST-003`
- 缺失证据：`EX-001..EX-004`（场景 B 没有 WASM/VM 证据 → MISSING_EVIDENCE，**不判为正常**）
- 未触发（指标齐全但未超标）：`TP-003 CS-002 NW-003`
- `NW-001` 为 `HYPOTHESIS`（跨节点提交偏差需先验证 NTP 同步）
- 报告 8 节齐全，无规则求值 ERROR

关键指标（P50）：`txpool.fetch_share=0.7918`、`consensus.proposal=1470 ms`、
`core.commit_interval=7200 ms`、`network.block_interval_cv=0.547`、
`network.commit_skew=650 ms`、`storage.put_block_writekvdb_share=0.7952`。

---

## 复现判定

两个 runner 都会打印逐项 `[PASS]/[FAIL]` 与最终 `RESULT: PASS`，并以退出码 0/1 表示成败。
`expected_result.json` 同时记录 `expected`（判定条件）与 `observed`（本次实测值），
便于对比漂移。

## 相关文档

- Skill 定义：[../skills/chainmaker-performance-doctor/SKILL.md](../skills/chainmaker-performance-doctor/SKILL.md)
- 规则库：[../skills/chainmaker-performance-doctor/rules/bottlenecks.yaml](../skills/chainmaker-performance-doctor/rules/bottlenecks.yaml)
- 日志语义：[../skills/chainmaker-performance-doctor/references/chainmaker_metrics.md](../skills/chainmaker-performance-doctor/references/chainmaker_metrics.md)
- WASM 诊断边界：[../skills/chainmaker-performance-doctor/references/wasm_diagnostics.md](../skills/chainmaker-performance-doctor/references/wasm_diagnostics.md)
