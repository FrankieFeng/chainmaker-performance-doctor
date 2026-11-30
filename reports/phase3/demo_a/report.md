# ChainMaker 性能诊断报告 — compute-go-cvw.wasm · bigNumCal

> 本报告由规则引擎生成（`rules/bottlenecks.yaml`）。所有数值均来自 `diagnosis.json` 的 `metrics`/`facts`；LLM 只能解释与组织文字，**不得改写数值、不得宣称优化已生效**。

## 1. 分析对象与环境

| 项目 | 值 |
|---|---|
| 合约 | `<POC_ROOT>\data\compute-go-cvw.wasm` |
| WASM SHA256 | `e8b1fe3648b9f731f90352aff1796195f9f1efd1c4043bafec966fac53952507` |
| 方法 / 模式 | bigNumCal / runtime |
| 动态状态 | MEASURED |
| VM 模块 | chainmaker.org/chainmaker/vm-wasmer/v2 @ v2.4.0 |
| libwasmer | dcdfa7164c58856f6e0c01597fd52c9a4c5f7da772751e3a874f7333612c3db9 |
| trace 模式 | audit |
| 数据性质 | 真实采集/解析 |

**测量口径**：本报告中的动态阶段耗时来自 `MEASURED_INSTRUMENTED`（trace 插桩）证据。此类数据只能支持阶段开销观察，**不能**据此确定无扰动（trace-free）性能瓶颈；阶段 P50 之间的比值也不是交易端到端耗时的占比。

**测量扰动披露**：instance_lifecycle_trace.go computes SHA-256 over the entire linear memory on every marker and prints JSON to stdout under a mutex. Timestamps are taken before that work, so every measured interval includes at least one full-memory SHA-256 plus JSON/stdout cost.
同机 8 MiB SHA-256 参考耗时：**2.1 ms**（独立实测，仅作参考下限，未从任何测量值中扣除）。

## 2. 性能瓶颈及优先级

| 优先级 | 事实 | 规则 | 类别 | 严重度 | 事实等级 | 关键指标 |
|---:|---|---|---|---|---|---|
| 1 | FACT-01 | EX-003 | 交易执行瓶颈 | high | CONFIRMED_FACT | vm.instance_to_call_p50_ratio=0.5658, vm.new_instance_total_p50_ms=8.342 |

## 3. 对应证据、指标、日志或函数

### FACT-01 · Fresh VM 实例创建/初始化成本与单次调用耗时处于同一量级 (EX-003)

- 证据类别：`MEASURED_INSTRUMENTED`
- 规则条件：`vm.instance_to_call_p50_ratio >= 0.5 and vm.new_instance_total_p50_ms >= 3`
- 证据来源：VM harness: new_instance_total(T0->T3) 与 call_method(T6->T7) 的 P50 之比；两者均含 trace 插桩成本
- 口径与边界：该比值只是两个阶段 P50 的比值（实例创建 / 单次调用），不是单笔交易端到端耗时占比；两侧样本口径可能不同（实例侧含池填充，调用侧含 fresh+reuse），只能作量级对比。证据为 MEASURED_INSTRUMENTED（trace 插桩），只能支持阶段开销观察，不能直接断定无扰动性能瓶颈。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `vm.instance_to_call_p50_ratio` | 0.5658 | ratio | MEASURED_INSTRUMENTED | EV-VM-INSTANCE-TO-CALL-RATIO |
| `vm.new_instance_total_p50_ms` | 8.342 | ms | MEASURED_INSTRUMENTED | EV-VM-INSTANCE-TOTAL |

## 4. 已确认事实与根因假设

### 4.1 已确认事实（CONFIRMED_FACT）

- **FACT-01 Fresh VM 实例创建/初始化成本与单次调用耗时处于同一量级**：条件成立，指标来自`MEASURED_INSTRUMENTED` 证据（见第 3 节）。　该证据为插桩测量，只能支持阶段开销观察，不能据此确定无扰动性能瓶颈。
  - 口径说明：该比值只是两个阶段 P50 的比值（实例创建 / 单次调用），不是单笔交易端到端耗时占比；两侧样本口径可能不同（实例侧含池填充，调用侧含 fresh+reuse），只能作量级对比。证据为 MEASURED_INSTRUMENTED（trace 插桩），只能支持阶段开销观察，不能直接断定无扰动性能瓶颈。

### 4.2 根因假设（HYPOTHESIS）


以下根因候选**尚未经实验验证**，不得当作已确认结论：

- `FACT-01`（EX-003）：实例池未命中或每次交易都走 fresh 实例（需池命中率/复用路径日志确认）
- `FACT-01`（EX-003）：WASI _start 或 Store/Instance 初始化成本偏高（需拆分 instantiate 与 _start 确认）
- `FACT-01`（EX-003）：实例创建位于交易关键路径且串行执行（需线程/队列证据确认）

### 4.3 未触发的可测规则

以下规则指标齐全且条件不成立（属于「已测且未超标」，不是缺失证据）：

- `EX-001` 合约方法单次执行（CallMethod）绝对耗时过高：`vm.call_method_p50_ms >= 50` → 未触发
- `EX-002` 执行时间主要消耗在合约业务体（guest business）：`vm.guest_business_share >= 0.6 and vm.guest_business_p50_ms >= 2` → 未触发
- `EX-004` 插桩成本在测量区间中占比过高，动态结论受限：`vm.trace_overhead_floor_ratio >= 0.25` → 未触发

## 5. 具体优化措施

### FACT-01 · 交易执行瓶颈（阶段开销，不是交易总耗时占比）

1. 优先降低 fresh 实例的创建与初始化成本：复用已编译模块/预热 Store、精简 _start 初始化工作，并用同输入 A/B 复测
2. 确认实例创建是否位于交易关键路径并串行执行；若是，评估并发创建或启动期预热
3. （备选对照方案，不是默认建议）实例复用：仅先在只读方法上验证状态隔离、gas 与返回值一致后，才可作为对照实验比较 fresh/reuse

## 6. 优化风险

| 事实 | 风险 | 回滚/缓解 |
|---|---|---|
| FACT-01 | 合约算法改写可能改变计算结果或状态布局 | 优化前后必须保持 correctness.ok=true、gas/结果一致，并用同一输入回归 |
| FACT-01 | 把两个阶段的 P50 比值误读为交易总耗时占比，会高估实例创建优化的收益 | 报告中明确标注比值口径；收益以端到端与多阶段复测为准，不以单一比值定容 |
| FACT-01 | 实例池复用可能引入状态串扰 | 复用不作为默认方案；仅在证明状态隔离与结果一致后作为对照实验 |

## 7. 验证实验方案

### FACT-01 · EX-003

1. 保持 correctness.ok=true，对比优化 fresh 创建/初始化前后 new_instance_total_p50、wasi_start_p50
2. 分离 instantiate 与 _start 两个阶段，确认成本落点（本 harness 已有分阶段数据）
3. 判定阈值：instance_to_call_p50_ratio < 0.3 且 correctness.ok 保持 true；注意该阈值只针对阶段比值
4. 实例复用只作为对照实验：必须同时验证状态隔离、gas 与返回值一致，不得默认启用

### 复现命令

```bash
python skills/chainmaker-performance-doctor/scripts/diagnose.py --analysis reports/phase3/demo_a/analysis.json --output reports/phase3/demo_a
```

## 8. 尚需补充的数据

| 规则 | 缺失指标 | 缺失处理 | 采集方式 |
|---|---|---|---|
| TP-001 | txpool.fetch_p50_ms, txpool.total_p50_ms, txpool.fetch_share | 缺少 FetchTxs/FetchTxBatches 行 → MISSING_EVIDENCE；不得用 TPS 或区块高度自行反推 | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| TP-002 | txpool.total_p50_ms | 缺少 txpool total 字段 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| TP-003 | txpool.prune_p50_ms, txpool.total_p50_ms | 缺 prune 字段 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| EX-005 | core.proposer_vm_p50_ms, core.proposer_total_p50_ms | 缺 proposer success 行 → MISSING_EVIDENCE | 运行 analyze.py --mode runtime --method bigNumCal |
| CS-001 | consensus.proposal_p50_ms | 缺 consensus cost 行 → MISSING_EVIDENCE；注意不能用旧脚本的整数截断解析 | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| CS-002 | consensus.prevote_p50_ms, consensus.precommit_p50_ms | 缺 consensus cost 行 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| CS-003 | consensus.wal_save_p50_ms | 缺 consensus save wal 行 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| CS-004 | core.commit_interval_p50_ms | 缺 commit block 行 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| NW-001 | network.commit_skew_p50_ms, network.nodes_observed | 只有单节点日志 → MISSING_EVIDENCE（单节点无法计算跨节点偏差） | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| NW-002 | network.block_interval_cv, core.commit_interval_p50_ms | 缺 commit interval 序列 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| NW-003 | network.commit_skew_p95_ms, network.nodes_observed | 只有单节点日志 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| ST-001 | storage.put_block_total_p50_ms | 缺 put block 行 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| ST-002 | storage.put_block_writekvdb_p50_ms, storage.put_block_total_p50_ms, storage.put_block_writekvdb_share | 缺 writeKvDB/writeBatchChan 字段 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| ST-003 | core.commit_db_p50_ms, core.commit_total_p50_ms | 缺 commit block 行 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |

### 明确不支持的能力

- Per-function dynamic CPU hotspots (no perf / Wasmer jitdump in this build).
- Host->Guest function-level call stacks.
- Unperturbed (trace-free) stage baseline: the read-only trace helper hashes the full linear memory at every marker and cannot be switched off without modifying the Go diagnostic code.

### 分析告警

- All VM stage timings are TRACE_INSTRUMENTED_NOT_BASELINE (the trace helper SHA-256 hashes the whole linear memory at every marker).

