# WASM 诊断口径（静态 vs 动态）

本 Skill 复用 Phase 2 的 `cm_profiler.py`。**静态信息与动态证据严格分开**，
任何把静态指令数换算成 CPU 耗时的做法都被禁止。

## 1. 静态分析（STATIC）

| 工具 | 输出 | 语义 |
|---|---|---|
| `wasm-validate` | PASS/FAIL | 模块二进制合法性 |
| `wasm-stats` | opcode 出现次数 | **模块内静态出现次数**，不是运行时执行次数 |
| `wasm-objdump -x/-h` | 段表、函数清单、导入/导出 | 结构信息 |
| `wasm-objdump -d` | 每函数 opcode 计数 | 函数体静态规模 |
| `twiggy`（可选） | 体积构成 | 代码/数据体积归因（不是时间） |

### 能得出什么

- 模块总体积、代码段体积、函数数量、导出方法列表
- 每个函数的静态指令数与分类（control/numeric/memory/call/variable）
- 静态代码归属：Go runtime/stdlib vs 合约用户代码（名称前缀启发式，已标注 estimate）
- 两套计数口径的交叉校验（`reconciliation_ok`，按 opcode 三方比对，不是差值反推）

### 不能得出什么

- **函数级 CPU 热点**：静态指令数 ≠ 执行次数 ≠ 耗时。
- **算法复杂度**：需要动态测量或原生 benchmark。
- **内存/GC 行为**：需要运行时数据。

### 真实样例（`data/compute-go-cvw.wasm`）

| 指标 | 值 |
|---|---|
| 静态 opcode 总数（wasm-stats） | 1,537,384（113 种） |
| 代码段 opcode | 1,432,632（2,819 个函数） |
| 结构/初始化表达式 opcode | 104,752 |
| 导出方法 `bigNumCal` 函数体 | **51 字节 / 23 条静态指令**（thin wrapper） |
| `bigNumCal` 分类 | variable 4、numeric 8、control 7、call 3、memory 1 |

> 关键结论：`bigNumCal` 导出函数只有 23 条指令，算法在它的被调用者（`math/big` 等）里。
> 因此「函数体大小」不能用来判断该方法慢不慢；必须看动态阶段耗时。

## 2. 动态测量（MEASURED_INSTRUMENTED）

只读适配器 `harness/lifecycle_harness.py` 复用
`chainmaker-vm-wasmer v2.4.0 :: TestInstanceLifecycleMinimal`，驱动生产实例池：

```
T0 create_begin ──► T1 instantiate_done      new_instance_instantiate
T2 start_before ──► T3 start_return          wasi_start（_start）
T0 ───────────────► T3                       new_instance_total
T6 call_before  ──► T7 call_return           call_method
     business_before ──► business_return     guest_business_call
T8 close_begin  ──► deallocate_done/close_done  close_total
```

未测量的阶段：`T4/T5`（池获取/复用）不打印标记，因此 **acquire 时间不可得**。

### 插桩扰动（必须披露）

`instance_lifecycle_trace.go` 在**每个标记点**：

1. 取当前时间字符串（时间戳在哈希之前）；
2. 对**整块 linear memory**（实测 8 MiB）做 SHA-256；
3. 持锁把 JSON 打印到 stdout。

因此每个被测区间至少包含一次整块内存 SHA-256 + JSON/stdout 成本。
本机独立实测 8 MiB SHA-256 ≈ **2.69 ms**（Python `hashlib`，与 Go `crypto/sha256`
同数量级）。这意味着：

- 所有阶段耗时分类为 `TRACE_INSTRUMENTED_NOT_BASELINE`；
- 低于 ~2.7 ms 的区间基本被插桩成本主导（例如 `new_instance_instantiate` P50 2.66 ms）；
- **禁止**把该参考值从测量值里扣除后当作“修正后的真实耗时”；
- “无扰动基线”标记为 UNSUPPORTED（需要修改 Go trace 助手，超出只读适配器范围）。

### 样本口径

| 概念 | 含义 |
|---|---|
| `requested_samples` | 用户请求的 fresh CallMethod 样本数（`--samples`） |
| `go_test_iterations` | `ceil(requested / 5)`，每个 iteration 是独立进程 |
| `calls_observed` | 实际合约调用数 = fresh 5/轮 + reuse 5/轮（约 2×requested） |
| `instances_observed` | 从 trace 统计的真实实例数（每轮约 17） |
| `warmup` | 每个 iteration、每个阶段丢弃的前 N 个样本（至少保留 1 个） |

### 正确性校验（不是只看 result_code + gas）

`diagnose.py` 上游的 `analysis.json.dynamic.correctness.checks` 包含：

- `result_code_all_zero`
- `gas_deterministic`（所有调用 gas 完全一致）
- `parameter_bytes_consistent`
- `no_call_errors`
- `wasi_start_normal`（只接受 `ExitCode::0`）
- `memory_size_unchanged`（CallMethod 前后内存页数不变，无异常增长）
- `callmethod_memory_delta_nonzero`（确实执行了业务逻辑）
- `fresh_summary_present`（每轮 10 个 fresh 实例的日志证据）
- `all_stages_measured`
- `ctx_ptr_unique_per_call`（信息性）

任一关键项失败 → CLI 退出码 7，测量值保留但标记 `FAILED`。

> 注意：fresh 实例的内存摘要互不相同（`distinct_hashes=10`），这是运行时初始化差异，
> **不是**正确性失败；报告里作为信息记录，不参与判定。

## 3. 静态与动态的合并规则

| 允许 | 禁止 |
|---|---|
| 同一报告内并列展示静态体积与实测阶段耗时，并标注各自证据等级 | 用静态指令数乘以系数推断 CPU 耗时 |
| 用实测阶段占比（guest/total、instance/call）判断瓶颈位置 | 用原生 Go benchmark 直接替换 WASM 运行时间 |
| 用 native benchmark 作为“算法成本代理”，明确标注 `NATIVE_PROXY` | 把 profile 里的阶段耗时当作无扰动基线 |

## 4. 明确不支持

- 函数级动态 CPU 采样、指令插桩（需修改 Wasmer/VM）
- 无扰动 trace-free 基线
- 非 `bigNumCal` 方法的动态测量（Go 测试硬编码该方法）
- Host API 调用次数统计（当前测试构建无逐 import 计数器）
- 生产四节点网络压测（禁止；只允许只读日志）
