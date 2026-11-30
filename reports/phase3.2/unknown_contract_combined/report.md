# ChainMaker 性能诊断报告 — bigInput.ioHeavy · 静态证据 + 四节点真实日志

> 本报告由规则引擎生成（`rules/bottlenecks.yaml`）。所有数值均来自 `diagnosis.json` 的 `metrics`/`facts`；LLM 只能解释与组织文字，**不得改写数值、不得宣称优化已生效**。

## 1. 分析对象与环境

| 项目 | 值 |
|---|---|
| 合约 | `<POC_ROOT>/data/bigInput-go-cvw.wasm` |
| WASM SHA256 | `61a6142dbac50b3b10afdb4d16fb40217b9acbb4d02567aa5fc441eafad8ed65` |
| 方法 / 模式 | — / static |
| 动态状态 | SKIPPED |
| VM 模块 | — |
| libwasmer | — |
| trace 模式 | — |
| 日志文件 | 4 个 |
| 节点数 | 4 |
| 进入高度范围 | 1 – 4 |
| 已提交区块 | 3 个（高度 1–3） |
| 时间窗口 | 2026-11-26 09:03:27.969 → 2026-11-26 09:26:47.495（各节点本地时钟） |
| TBFT 轮次（非 0） | 0 |
| 配置文件 | `<CVW_RUN>/strategy-1/network/node1/config/wx-org1.chainmaker.org/chainmaker.yml` |
| 链配置（bc1.yml） | `<CVW_RUN>/strategy-1/network/node1/config/wx-org1.chainmaker.org/chainconfig/bc1.yml` |
| chain_id | `chain1` |
| 数据性质 | 真实采集/解析 |

### 1.1 每节点指标（同一次运行，链自身计时）

| 节点 | Proposal P50 | Prevote P50 | Precommit P50 | proposer vm max | verify vm P50 | put block P50 | commit db P50 | 单笔执行 P50 / max (n, ≥60s) |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| node1 | 8,613 | 337.96 | 39.80 | 667.00 | 6,184 | 155.00 | 156.00 | 4,872 / 8,435 (391, 0) |
| node2 | 5,585 | 0.1984 | 35.93 | 1,374,669 | 2,134 | 151.00 | 151.00 | 2,553 / 1,373,495 (401, 88) |
| node3 | 2,944 | 1,982 | 32.58 | 4,439 | 4,628 | 155.00 | 155.00 | 5,336 / 8,894 (396, 0) |
| node4 | 8,638 | 4.64 | 38.31 | — | 3,918 | 151.00 | 151.00 | 5,025 / 8,755 (393, 0) |

单位：ms。`proposer vm max` 只出现在当轮 proposer 节点；`verify vm` 是从节点校验区块时的 VM 阶段。

### 1.2 区块哈希与高度关联

| 高度 | 哈希 | 覆盖节点数 | 一致 |
|---:|---|---:|---|
| 1 | `33bfbdac7085305eec76eeb2…` | 3 | 是 |
| 2 | `adbdc0a00cf056a3b8343069…` | 3 | 是 |
| 3 | `10b14ac3f5c30ab8e7027020…` | 3 | 是 |

注：proposer 不校验自己出的块，因此每个高度的哈希覆盖节点数为 N-1 属正常；覆盖数为 N-2 或哈希不一致才是数据缺口/分叉信号。

### 1.3 共识轮次分类（正常轮 vs 超时重提轮）

| 高度 | proposer | 各节点最大轮次 | 分类 |
|---:|---|---|---|
| 1 | node3 | node1=0, node2=0, node3=0, node4=0 | 正常轮（round 0） |
| 2 | node1 | node1=0, node2=0, node3=0, node4=0 | 正常轮（round 0） |
| 3 | node2 | node1=0, node2=0, node4=0 | 正常轮（round 0） |

超时重提 (height,node) 对数：0 / 11。超过 0 时 consensus 阶段 P50 会混合两类轮次，不能当作单轮延迟基线。

注：表中缺少的节点表示该高度没有 `consensus cost` 行（降级为未观测，不推断其轮次耗时）。

### 1.4 配置值与实测对照（配置本身不是测量）

| 项目 | 配置值 | 实测值 | 说明 |
|---|---:|---:|---|
| 出块间隔 | 200 ms | 1,384,276 ms（最大） | 比值 6,921 |
| 单块交易上限 | 1000 | 339（单块最大） | 占用 0.339 |
| 交易池类型 / 上限 | normal / 50,000 | 取交易 P50 1.00 ms | 取交易耗时不等于池内排队深度 |
| 状态库 | leveldb | put block P50 153.00 ms | 落盘耗时占比见 ST-* 规则 |
| 共识类型 id | 1 | 轮次结构 TBFT（consensus cost） | 类型 id 与日志语义需人工核对 |

### 1.5 日志连续性与全节点静默

| 节点 | 最长无日志间隔 | 起 | 止 |
|---|---:|---|---|
| node1 | 1,369,451 ms | 2026-11-26 09:03:45.159 | 2026-11-26 09:26:34.610 |
| node2 | 1,369,307 ms | 2026-11-26 09:03:45.280 | 2026-11-26 09:26:34.587 |
| node3 | 1,370,299 ms | 2026-11-26 09:03:44.312 | 2026-11-26 09:26:34.611 |
| node4 | 1,370,299 ms | 2026-11-26 09:03:44.295 | 2026-11-26 09:26:34.594 |

全节点同时静默的最长窗口：**1,369,300 ms**（2026-11-26 09:03:45.284 @node2 → 2026-11-26 09:26:34.584 @node2）。
静默窗口 / 最大出块间隔 = 0.9892。

说明：静默窗口只说明这段时间没有任何节点写日志——既可能是进程/主机卡住，也可能是四个节点都在等同一个提案者（此时只有提案者无输出）。**但任何跨越该窗口的链侧计时（vm / executionTime / interval）都包含这段等待**，不能用于估算合约 CPU 成本；是否为主机级停顿需主机监控或外部心跳确认。

## 2. 性能瓶颈及优先级

| 优先级 | 事实 | 规则 | 类别 | 严重度 | 事实等级 | 关键指标 |
|---:|---|---|---|---|---|---|
| 1 | FACT-01 | CS-001 | 共识延迟 | critical | CONFIRMED_FACT | consensus.proposal_p50_ms=5,585 |
| 2 | FACT-02 | CS-004 | 共识延迟 | critical | CONFIRMED_FACT | core.commit_interval_p50_ms=692,788 |
| 3 | FACT-03 | EX-006 | 交易执行瓶颈 | critical | CONFIRMED_FACT | vm.tx_exec_p95_ms=1,371,413, vm.tx_exec_max_ms=1,373,495 |
| 4 | FACT-04 | EX-007 | 交易执行瓶颈 | critical | CONFIRMED_FACT | core.proposer_vm_max_ms=1,374,669, core.commit_interval_max_ms=1,384,276 |
| 5 | FACT-05 | EX-008 | 交易执行瓶颈 | high | HYPOTHESIS | vm.tx_exec_over_60s=88.00, vm.tx_exec_over_60s_ratio=0.0557 |
| 6 | FACT-06 | CS-005 | 共识延迟 | high | CONFIRMED_FACT | core.commit_interval_max_ms=1,384,276, config.block_interval_ms=200.00 |
| 7 | FACT-07 | EX-009 | 交易执行瓶颈 | high | HYPOTHESIS | log.all_node_silence_ms=1,369,300, core.commit_interval_max_ms=1,384,276 |
| 8 | FACT-08 | ST-001 | 状态数据库性能问题 | high | CONFIRMED_FACT | storage.put_block_total_p50_ms=153.00 |
| 9 | FACT-09 | ST-003 | 状态数据库性能问题 | high | CONFIRMED_FACT | core.commit_db_p50_ms=153.00, core.commit_total_p50_ms=153.50 |
| 10 | FACT-10 | EX-005 | 交易执行瓶颈 | medium | CONFIRMED_FACT | core.proposer_vm_p50_ms=4,439, core.proposer_total_p50_ms=4,458 |
| 11 | FACT-11 | NW-002 | 网络通信问题 | medium | HYPOTHESIS | network.block_interval_cv=0.998, network.block_interval_samples=8.00, core.commit_interval_p50_ms=692,788 |

## 3. 对应证据、指标、日志或函数

### FACT-01 · Proposal 阶段耗时过长 (CS-001)

- 证据类别：`LOG_PARSED`
- 规则条件：`consensus.proposal_p50_ms >= 1000`
- 证据来源：system.log: 'consensus cost: {"Height":H,...}' 的 Proposal 字段（Go Duration 字符串，需正确解析）
- 口径与边界：Proposal 是共识轮内的阶段计时。当区块构造/交易执行在提案之前完成时，Proposal 阶段可能只是下游等待，不能据此把根因归给共识算法本身；需与 proposer vm、txpool 字段按高度对齐后再归因。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `consensus.proposal_p50_ms` | 5,585 | ms | LOG_PARSED | n=11; first=<CVW_RUN>/strategy-1/network/node1/log/system.log.2026112609:320 |

### FACT-02 · 出块间隔过长 (CS-004)

- 证据类别：`LOG_PARSED`
- 规则条件：`core.commit_interval_p50_ms >= 3000`
- 证据来源：system.log: 'commit block [H' 的 interval 字段（节点两次提交间隔）
- 口径与边界：interval 是节点本地两次提交的墙钟差，含区块构造、执行、共识与落盘的全过程，不能直接归因于共识算法。间隔样本呈双峰（多数正常块 + 个别超长块）时 P50 落在两峰之间，必须同时看 max 与单块交易数。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `core.commit_interval_p50_ms` | 692,788 | ms | LOG_PARSED | n=8; first=<CVW_RUN>/strategy-1/network/node1/log/system.log.2026112609:38094 |

### FACT-03 · 链内单笔合约调用执行耗时（executionTime）过高或存在超长尾 (EX-006)

- 证据类别：`LOG_PARSED`
- 规则条件：`vm.tx_exec_p95_ms >= 1000 or vm.tx_exec_max_ms >= 10000`
- 证据来源：system.log: 'invoke vm, tx id:..., contractName:..., contractMethod:..., runtime type:WASMER, ... executionTime:<Go Duration>'（链自身计时，每笔一条）
- 口径与边界：executionTime 是链侧对整次 VM 调用的计时，包含等待可用实例/调度排队的时间，不等于 guest 合约 CPU 时间。最大值与 P95 只能说明「调用层」出现超长耗时，不能定位到具体函数，也不能据此判定是算法、实例创建还是排队。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `vm.tx_exec_p95_ms` | 1,371,413 | ms | LOG_PARSED | n=1581 |
| `vm.tx_exec_max_ms` | 1,373,495 | ms | LOG_PARSED | n=1581 |

### FACT-04 · 最慢区块的出块间隔几乎全部由 proposer 的 VM 阶段解释 (EX-007)

- 证据类别：`LOG_PARSED`
- 规则条件：`core.commit_interval_max_ms > 0 and core.proposer_vm_max_ms / core.commit_interval_max_ms >= 0.5`
- 证据来源：system.log: 'proposer success [H]' 的 vm 字段 与 'commit block [H' 的 interval 字段（同一节点、同一高度）
- 口径与边界：这是「最慢区块」的区间对比：proposer 的 vm 阶段（链侧计时，含 VM 调度等待）占了出块间隔的主要部分。它不能证明 guest 合约的 CPU 成本，也不能排除同批交易中的阻塞等待；需要与 executionTime 分布、CPU 使用率共同判断。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `core.proposer_vm_max_ms` | 1,374,669 | ms | LOG_PARSED | n=3 |
| `core.commit_interval_max_ms` | 1,384,276 | ms | LOG_PARSED | n=8 |

### FACT-05 · 存在超长（≥60s）合约调用，疑似等待/阻塞而非计算 (EX-008)

- 证据类别：`LOG_PARSED`
- 规则条件：`vm.tx_exec_over_60s > 0`
- 证据来源：system.log: 'invoke vm, ... executionTime:<Go Duration>' 中 ≥60s 的调用计数
- 口径与边界：只说明存在超长调用。是否属于锁/实例池/IO 等待，需要 CPU、goroutine、VM 实例数与锁竞争证据；日志本身不能区分阻塞与超长计算。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `vm.tx_exec_over_60s` | 88.00 | count | LOG_PARSED | — |
| `vm.tx_exec_over_60s_ratio` | 0.0557 | ratio | LOG_PARSED | — |

### FACT-06 · 出块间隔远超配置的出块间隔 (CS-005)

- 证据类别：`LOG_PARSED`
- 规则条件：`config.block_interval_ms > 0 and core.commit_interval_max_ms / config.block_interval_ms >= 20`
- 证据来源：'commit block [H' 的 interval 字段 与 bc1.yml block.block_interval
- 口径与边界：只说明实测出块间隔远大于配置值。配置的 block_interval 是最小区块间隔，不等于出块上限；当 VM 执行阶段占据主要时间时，该偏差的根因在执行侧而不是共识参数。需要用 proposer vm 与 executionTime 排除。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `core.commit_interval_max_ms` | 1,384,276 | ms | LOG_PARSED | n=8 |
| `config.block_interval_ms` | 200.00 | ms | CONFIG | 配置值（部署意图），不是测量值 |

### FACT-07 · 全节点日志同步静默：链侧计时跨越静默窗口 (EX-009)

- 证据类别：`LOG_PARSED`
- 规则条件：`log.all_node_silence_ms >= 60000`
- 证据来源：多节点 system.log 时间戳并集中的最大空档（该窗口内没有任何节点输出过一行日志）
- 口径与边界：只证明该窗口内日志完全静默、且 vm / executionTime / interval 等链侧计时跨越了该窗口。不能证明是主机级停顿、GC、日志 IO 还是等待提名者：四节点同时静默既可能是主机/磁盘整体卡住，也可能是四个节点都在等同一个提案者。必须用主机 CPU/IO 监控或外部心跳确认，不能把日志静默直接等同于网络故障或主机故障。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `log.all_node_silence_ms` | 1,369,300 | ms | LOG_PARSED | 2026-11-26 09:03:45.284 (node2) -> 2026-11-26 09:26:34.584 (node2) |
| `core.commit_interval_max_ms` | 1,384,276 | ms | LOG_PARSED | n=8 |

### FACT-08 · 区块落盘（put block）耗时过高 (ST-001)

- 证据类别：`LOG_PARSED`
- 规则条件：`storage.put_block_total_p50_ms >= 150`
- 证据来源：system.log: 'put block[H] quick' 或 'put block[H] common' 的 total 字段
- 口径与边界：该规则是绝对阈值，不看出块间隔。出块间隔远大于该值（例如执行阶段占主导）时，落盘耗时不是根因；必须与该轮 commit interval 对比后再排优先级。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `storage.put_block_total_p50_ms` | 153.00 | ms | LOG_PARSED | n=12; first=<CVW_RUN>/strategy-1/network/node1/log/system.log.2026112609:328 |

### FACT-09 · 区块提交的数据库阶段耗时过高 (ST-003)

- 证据类别：`LOG_PARSED`
- 规则条件：`core.commit_db_p50_ms >= 100`
- 证据来源：system.log: 'commit block [H' 的 db 与 total 字段
- 口径与边界：绝对阈值，不看出块间隔占比。若该轮出块间隔是它的数十倍（执行阶段占主导），则数据库不是根因，只作为背景耗时。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `core.commit_db_p50_ms` | 153.00 | ms | LOG_PARSED | n=12; first=<CVW_RUN>/strategy-1/network/node1/log/system.log.2026112609:334 |
| `core.commit_total_p50_ms` | 153.50 | ms | LOG_PARSED | n=12; first=<CVW_RUN>/strategy-1/network/node1/log/system.log.2026112609:334 |

### FACT-10 · 区块构造阶段 VM 执行占比过高 (EX-005)

- 证据类别：`LOG_PARSED`
- 规则条件：`core.proposer_vm_p50_ms / core.proposer_total_p50_ms >= 0.4 and core.proposer_vm_p50_ms >= 50`
- 证据来源：system.log: 'proposer success [H]' 的 vm 与 total 字段（core proposer 计时）

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `core.proposer_vm_p50_ms` | 4,439 | ms | LOG_PARSED | n=3; first=<CVW_RUN>/strategy-1/network/node1/log/system.log.2026112609:37879 |
| `core.proposer_total_p50_ms` | 4,458 | ms | LOG_PARSED | n=3; first=<CVW_RUN>/strategy-1/network/node1/log/system.log.2026112609:37879 |

### FACT-11 · 出块间隔抖动过大（仅抖动信号，不单独作为网络证据） (NW-002)

- 证据类别：`LOG_PARSED`
- 规则条件：`network.block_interval_samples >= 5 and network.block_interval_cv >= 0.5 and core.commit_interval_p50_ms >= 1000`
- 证据来源：system.log: 'commit block [H' 的 interval 字段序列（P50 与变异系数）
- 口径与边界：抖动本身不是网络证据：执行长尾、GC、交易到达不均都会造成 interval 方差。当 EX-006/EX-007 触发时不得把抖动归因为网络；只有配合 RTT/丢包/时钟同步证据才能升级。样本少于 5 个时 CV 不可解释，规则降级为 MISSING_EVIDENCE。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `network.block_interval_cv` | 0.998 | ratio | LOG_PARSED | n=8; first=<CVW_RUN>/strategy-1/network/node1/log/system.log.2026112609:38094 |
| `network.block_interval_samples` | 8.00 | count | LOG_PARSED | — |
| `core.commit_interval_p50_ms` | 692,788 | ms | LOG_PARSED | n=8; first=<CVW_RUN>/strategy-1/network/node1/log/system.log.2026112609:38094 |

## 4. 已确认事实与根因假设

### 4.1 已确认事实（CONFIRMED_FACT）

- **FACT-01 Proposal 阶段耗时过长**：条件成立，指标来自`LOG_PARSED` 证据（见第 3 节）。
  - 口径说明：Proposal 是共识轮内的阶段计时。当区块构造/交易执行在提案之前完成时，Proposal 阶段可能只是下游等待，不能据此把根因归给共识算法本身；需与 proposer vm、txpool 字段按高度对齐后再归因。
- **FACT-02 出块间隔过长**：条件成立，指标来自`LOG_PARSED` 证据（见第 3 节）。
  - 口径说明：interval 是节点本地两次提交的墙钟差，含区块构造、执行、共识与落盘的全过程，不能直接归因于共识算法。间隔样本呈双峰（多数正常块 + 个别超长块）时 P50 落在两峰之间，必须同时看 max 与单块交易数。
- **FACT-03 链内单笔合约调用执行耗时（executionTime）过高或存在超长尾**：条件成立，指标来自`LOG_PARSED` 证据（见第 3 节）。
  - 口径说明：executionTime 是链侧对整次 VM 调用的计时，包含等待可用实例/调度排队的时间，不等于 guest 合约 CPU 时间。最大值与 P95 只能说明「调用层」出现超长耗时，不能定位到具体函数，也不能据此判定是算法、实例创建还是排队。
- **FACT-04 最慢区块的出块间隔几乎全部由 proposer 的 VM 阶段解释**：条件成立，指标来自`LOG_PARSED` 证据（见第 3 节）。
  - 口径说明：这是「最慢区块」的区间对比：proposer 的 vm 阶段（链侧计时，含 VM 调度等待）占了出块间隔的主要部分。它不能证明 guest 合约的 CPU 成本，也不能排除同批交易中的阻塞等待；需要与 executionTime 分布、CPU 使用率共同判断。
- **FACT-06 出块间隔远超配置的出块间隔**：条件成立，指标来自`LOG_PARSED` 证据（见第 3 节）。
  - 口径说明：只说明实测出块间隔远大于配置值。配置的 block_interval 是最小区块间隔，不等于出块上限；当 VM 执行阶段占据主要时间时，该偏差的根因在执行侧而不是共识参数。需要用 proposer vm 与 executionTime 排除。
- **FACT-08 区块落盘（put block）耗时过高**：条件成立，指标来自`LOG_PARSED` 证据（见第 3 节）。
  - 口径说明：该规则是绝对阈值，不看出块间隔。出块间隔远大于该值（例如执行阶段占主导）时，落盘耗时不是根因；必须与该轮 commit interval 对比后再排优先级。
- **FACT-09 区块提交的数据库阶段耗时过高**：条件成立，指标来自`LOG_PARSED` 证据（见第 3 节）。
  - 口径说明：绝对阈值，不看出块间隔占比。若该轮出块间隔是它的数十倍（执行阶段占主导），则数据库不是根因，只作为背景耗时。
- **FACT-10 区块构造阶段 VM 执行占比过高**：条件成立，指标来自`LOG_PARSED` 证据（见第 3 节）。

### 4.2 根因假设（HYPOTHESIS）

- **FACT-05 存在超长（≥60s）合约调用，疑似等待/阻塞而非计算**：指标已成立，但归因依赖未验证前提（如跨节点时钟同步），需要第 7 节的实验确认。
  - 可能原因：同批调用争用同一锁（状态库/实例池），形成长尾
  - 可能原因：VM 实例池耗尽，调用排队直到有实例释放
  - 可能原因：单笔合约进入超长计算且没有 gas/超时截断
- **FACT-07 全节点日志同步静默：链侧计时跨越静默窗口**：指标已成立，但归因依赖未验证前提（如跨节点时钟同步），需要第 7 节的实验确认。
  - 可能原因：节点所在主机整体卡顿（CPU/IO/内存压力、swap），进程长时间得不到调度
  - 可能原因：日志输出路径阻塞（同步写、磁盘写满、单笔日志体积过大）
  - 可能原因：四个节点都在等同一个提案者，而提案者侧长时间没有输出
  - 可能原因：主机休眠、容器被挂起或采集器中断（此时日志缺失不代表链卡住）
- **FACT-11 出块间隔抖动过大（仅抖动信号，不单独作为网络证据）**：指标已成立，但归因依赖未验证前提（如跨节点时钟同步），需要第 7 节的实验确认。
  - 可能原因：单块执行长尾拉长个别出块间隔（先看 EX-006/EX-007）
  - 可能原因：GC 或磁盘抖动
  - 可能原因：交易到达不均匀（突发流量）
  - 可能原因：网络抖动导致投票/提案偶发超时（需 RTT/丢包证据）

以下根因候选**尚未经实验验证**，不得当作已确认结论：

- `FACT-03`（EX-006）：超长执行期间进程 CPU 占用很低，说明耗时来自等待而不是计算（需 CPU/goroutine 证据确认）
- `FACT-03`（EX-006）：同一区块内多笔调用同时等待同一资源（实例池/状态库锁）
- `FACT-05`（EX-008）：多笔超长调用的结束时间几乎相同 → 更像共享资源释放，而非各自计算
- `FACT-07`（EX-009）：四节点恢复时间相差不足 100ms，更像共享主机级恢复而非各自独立恢复（需主机监控确认）

### 4.3 未触发的可测规则

以下规则指标齐全且条件不成立（属于「已测且未超标」，不是缺失证据）：

- `TP-001` 交易池取交易耗时占交易池总耗时主导：`txpool.fetch_share >= 0.5 and txpool.fetch_p50_ms >= 50` → 未触发
- `TP-002` 交易池单块取交易绝对耗时过高：`txpool.total_p50_ms >= 200` → 未触发
- `TP-003` 交易池清理（prune）耗时异常：`txpool.prune_p50_ms >= 30 and txpool.prune_p50_ms / txpool.total_p50_ms >= 0.3` → 未触发
- `TP-004` 单块交易数接近配置上限（打包受限而非取交易慢）：`block.txs_max >= config.block_tx_capacity * 0.8` → 未触发
- `CS-002` Prevote/Precommit 投票阶段耗时过长：`consensus.prevote_p50_ms >= 500 or consensus.precommit_p50_ms >= 500` → 未触发
- `CS-003` 共识 WAL 落盘耗时过高：`consensus.wal_save_p50_ms >= 100` → 未触发
- `CS-006` 出现超时重提轮（round > 0）：`consensus.timeout_round_pairs > 0` → 未触发
- `NW-001` 多节点提交时间偏差过大（跨节点时钟口径）：`network.commit_skew_p50_ms >= 300 and network.nodes_observed >= 2` → 未触发
- `NW-003` 提交时间偏差长尾过大：`network.commit_skew_p95_ms >= 1000 and network.nodes_observed >= 2` → 未触发
- `ST-002` 落盘时间里 KVDB 写入占主导：`storage.put_block_writekvdb_share >= 0.5 and storage.put_block_writekvdb_p50_ms >= 50` → 未触发

## 5. 具体优化措施

### FACT-01 · 共识延迟

1. 先排除交易池与执行瓶颈（TP-*/EX-*），Proposal 阶段常是它们的下游
2. 检查主节点资源使用（CPU/IO）与日志中的视图切换次数
3. 核对 TBFT 超时参数与网络 RTT 是否匹配

### FACT-02 · 共识延迟

1. 先判断是『无交易等待』还是『有交易但慢』：对比 txpool total 与 interval
2. 核对共识超时与出块间隔配置
3. 排除下游执行/存储瓶颈

### FACT-03 · 交易执行瓶颈

1. 取出最慢的那笔交易，按区块高度对齐 proposer/verify 的 vm 字段，确认是同批阻塞还是单笔慢
2. 采集执行期间的进程 CPU、RSS、goroutine 数与 VM 实例创建数，区分计算型与等待型
3. 在函数级动态采样可用前，用相同输入的 A/B 合约版本对比 executionTime 分布

### FACT-04 · 交易执行瓶颈

1. 优先处理 EX-006 的最慢交易，再复测该高度的 proposer vm 字段
2. 评估限制单块交易数与执行超时，避免单块无限期拉长
3. 用 CPU/内存曲线确认执行阶段是计算饱和还是等待

### FACT-05 · 交易执行瓶颈（阻塞型）

1. 按结束时间聚类超长调用；若集中在同一时刻，优先排查锁与实例池
2. 采集执行窗口内的进程 CPU 秒数：CPU 远小于 executionTime 即为等待型
3. 为该批次加执行超时/单块交易数上限，避免整块被少数调用拖死

### FACT-06 · 共识延迟（配置对照）

1. 先用 EX-006/EX-007 排除执行阶段，再考虑共识参数
2. 不要仅凭该比值调整 block_interval；它不能解释执行侧耗时

### FACT-07 · 交易执行瓶颈（计时含静默窗口）

1. 先确认该窗口内是否还有其它证据（主机监控、外部心跳、RPC 响应）证明进程仍在运行
2. 把跨静默窗口的 executionTime / vm 值单独标注，不用于估算合约 CPU 成本
3. 检查日志级别与单笔日志体积（DEBUG 级状态读写），避免日志 IO 反过来拖慢执行

### FACT-08 · 状态数据库性能问题

1. 将状态库放到独立 SSD/NVMe，避免与 WAL/日志争用
2. 调整 writeBatch 批次大小与缓存
3. 检查是否开启了不必要的同步刷盘

### FACT-09 · 状态数据库性能问题

1. 合并/减少重复落盘路径
2. 把提交阶段写操作与区块落盘解耦（需保证一致性）
3. 监控磁盘队列深度与写放大系数

### FACT-10 · 交易执行瓶颈

1. 优先优化执行耗时最高的合约方法（见 EX-001/EX-002）
2. 评估提高并行执行度或缩短单块交易数

### FACT-11 · 网络通信问题

1. 同时观察 CPU/GC 与网络指标，区分抖动来源
2. 限制突发流量，使用恒定发送速率复测

**配置背景（仅作上下文，不构成测量）**：`node.pkcs11.type=pkcs11`, `net.provider=LibP2P`, `txpool.batch_max_size=100`, `rpc.provider=grpc`, `rpc.ratelimit.type=0`, `rpc.subscriber.ratelimit.type=0`, `tx_filter.type=0`, `tx_filter.sharding.timeout=60`, `tx_filter.sharding.snapshot.type=0`, `tx_filter.birds_nest.snapshot.type=0`, `storage.store_path=../data/wx-org1.chainmaker.org/ledgerData1`, `storage.bigfilter_config.tx_capacity=1000000000`

## 6. 优化风险

| 事实 | 风险 | 回滚/缓解 |
|---|---|---|
| FACT-01 | 缩短共识超时可能增加视图切换与空块 | 在隔离环境按阶梯调整超时，观察轮次分布与出块稳定性 |
| FACT-01 | WAL/异步刷盘策略变更可能影响崩溃一致性 | 仅在确认一致性语义后调整，并保留原盘上证据 |
| FACT-02 | 缩短共识超时可能增加视图切换与空块 | 在隔离环境按阶梯调整超时，观察轮次分布与出块稳定性 |
| FACT-02 | WAL/异步刷盘策略变更可能影响崩溃一致性 | 仅在确认一致性语义后调整，并保留原盘上证据 |
| FACT-03 | 合约算法改写可能改变计算结果或状态布局 | 优化前后必须保持 correctness.ok=true、gas/结果一致，并用同一输入回归 |
| FACT-03 | 把两个阶段的 P50 比值误读为交易总耗时占比，会高估实例创建优化的收益 | 报告中明确标注比值口径；收益以端到端与多阶段复测为准，不以单一比值定容 |
| FACT-03 | 实例池复用可能引入状态串扰 | 复用不作为默认方案；仅在证明状态隔离与结果一致后作为对照实验 |
| FACT-04 | 合约算法改写可能改变计算结果或状态布局 | 优化前后必须保持 correctness.ok=true、gas/结果一致，并用同一输入回归 |
| FACT-04 | 把两个阶段的 P50 比值误读为交易总耗时占比，会高估实例创建优化的收益 | 报告中明确标注比值口径；收益以端到端与多阶段复测为准，不以单一比值定容 |
| FACT-04 | 实例池复用可能引入状态串扰 | 复用不作为默认方案；仅在证明状态隔离与结果一致后作为对照实验 |
| FACT-05 | 合约算法改写可能改变计算结果或状态布局 | 优化前后必须保持 correctness.ok=true、gas/结果一致，并用同一输入回归 |
| FACT-05 | 把两个阶段的 P50 比值误读为交易总耗时占比，会高估实例创建优化的收益 | 报告中明确标注比值口径；收益以端到端与多阶段复测为准，不以单一比值定容 |
| FACT-05 | 实例池复用可能引入状态串扰 | 复用不作为默认方案；仅在证明状态隔离与结果一致后作为对照实验 |
| FACT-06 | 缩短共识超时可能增加视图切换与空块 | 在隔离环境按阶梯调整超时，观察轮次分布与出块稳定性 |
| FACT-06 | WAL/异步刷盘策略变更可能影响崩溃一致性 | 仅在确认一致性语义后调整，并保留原盘上证据 |
| FACT-07 | 合约算法改写可能改变计算结果或状态布局 | 优化前后必须保持 correctness.ok=true、gas/结果一致，并用同一输入回归 |
| FACT-07 | 把两个阶段的 P50 比值误读为交易总耗时占比，会高估实例创建优化的收益 | 报告中明确标注比值口径；收益以端到端与多阶段复测为准，不以单一比值定容 |
| FACT-07 | 实例池复用可能引入状态串扰 | 复用不作为默认方案；仅在证明状态隔离与结果一致后作为对照实验 |
| FACT-08 | 调整 LevelDB/RocksDB 写缓冲或批次会改变写放大与恢复时间 | 一次只改一个参数，保留原库与压测数据，按第 7 节复测 |
| FACT-08 | 更换磁盘/目录涉及运维窗口与数据迁移 | 先在从节点验证，确认快照与恢复流程 |
| FACT-09 | 调整 LevelDB/RocksDB 写缓冲或批次会改变写放大与恢复时间 | 一次只改一个参数，保留原库与压测数据，按第 7 节复测 |
| FACT-09 | 更换磁盘/目录涉及运维窗口与数据迁移 | 先在从节点验证，确认快照与恢复流程 |
| FACT-10 | 合约算法改写可能改变计算结果或状态布局 | 优化前后必须保持 correctness.ok=true、gas/结果一致，并用同一输入回归 |
| FACT-10 | 把两个阶段的 P50 比值误读为交易总耗时占比，会高估实例创建优化的收益 | 报告中明确标注比值口径；收益以端到端与多阶段复测为准，不以单一比值定容 |
| FACT-10 | 实例池复用可能引入状态串扰 | 复用不作为默认方案；仅在证明状态隔离与结果一致后作为对照实验 |
| FACT-11 | 跨节点时间戳结论依赖时钟同步，误判会把时钟偏差当成网络问题 | 先验证 NTP 同步状态，再解释 commit skew；未验证时只作为假设 |
| FACT-11 | 网络参数调优可能影响其他业务流量 | 在隔离网络验证，记录丢包/RTT 基线 |

## 7. 验证实验方案

### FACT-01 · CS-001

1. 按高度对齐 Proposal 与 txpool/proposer 字段，确认时间去向
2. 在同一高度区间对比主节点切换前后
3. 判定阈值：proposal_p50 < 500ms

### FACT-02 · CS-004

1. 以固定交易发送速率重测 interval
2. 统计视图切换次数与轮次分布（不要只看 round 0）
3. 判定阈值：interval_p50 接近配置出块间隔（±20%）

### FACT-03 · EX-006

1. 固定交易集合与并发，重复采集 executionTime 的 P50/P95/max，确认长尾可复现
2. 同时记录节点 CPU 秒数：若 CPU 远小于 executionTime，则属等待型而非计算型
3. 判定阈值：P95 下降 ≥30% 且 correctness/结果一致

### FACT-04 · EX-007

1. 固定同一交易集合重放，比较优化前后的 proposer vm 与 interval
2. 判定阈值：proposer_vm / interval < 0.3 且 interval 回到同一数量级

### FACT-05 · EX-008

1. 重放同一批交易，记录超长调用数、结束时间分布与 CPU/RSS/goroutine
2. 判定阈值：超长调用数为 0，或 CPU 占满 executionTime 的时长（证明是计算而非等待）

### FACT-06 · CS-005

1. 固定交易集合重放，比较 interval 与 proposer vm 的同步变化
2. 判定阈值：interval 降至配置值的同一数量级

### FACT-07 · EX-009

1. 对齐主机 CPU/IO/网络采样与静默窗口，采样间隔必须小于 1 分钟
2. 增加不经过日志文件的独立心跳或外部探针，确认静默期进程是否被调度
3. 判定阈值：静默窗口消失，且 vm / executionTime 最大值不再等于静默时长

### FACT-08 · ST-001

1. 记录 put block total 与磁盘 await/util 同步曲线
2. 更换磁盘或调整批次后重测
3. 判定阈值：put_block_total_p50 < 60ms

### FACT-09 · ST-003

1. 对齐 put block total 与 commit db 的时间窗口，确认是否重叠
2. 判定阈值：commit_db_p50 < 40ms

### FACT-10 · EX-005

1. 固定交易集合，比较优化合约前后的 proposer vm 字段
2. 判定阈值：vm/total 占比下降 ≥10 个百分点

### FACT-11 · NW-002

1. 恒定速率压测（隔离环境）对比 CV
2. 判定阈值：interval CV < 0.3

### 复现命令

```bash
python skills/chainmaker-performance-doctor/scripts/diagnose.py --analysis reports/phase3.2/unknown_contract/analysis.json --logs <CVW_RUN>/strategy-1/network/node1/log <CVW_RUN>/strategy-1/network/node2/log <CVW_RUN>/strategy-1/network/node3/log <CVW_RUN>/strategy-1/network/node4/log --config <CVW_RUN>/strategy-1/network/node1/config/wx-org1.chainmaker.org/chainmaker.yml --chain-config <CVW_RUN>/strategy-1/network/node1/config/wx-org1.chainmaker.org/chainconfig/bc1.yml --label bigInput.ioHeavy · 静态证据 + 四节点真实日志 --output reports/phase3.2/unknown_contract_combined
```

## 8. 尚需补充的数据

| 规则 | 缺失指标 | 缺失处理 | 采集方式 |
|---|---|---|---|
| EX-001 | vm.call_method_p50_ms | 未做动态测量或方法不被支持 → MISSING_EVIDENCE（不得用静态指令数代替） | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |
| EX-002 | vm.guest_business_share, vm.guest_business_p50_ms | 未做动态测量 → MISSING_EVIDENCE | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |
| EX-003 | vm.instance_to_call_p50_ratio, vm.new_instance_total_p50_ms | 未做动态测量 → MISSING_EVIDENCE | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |
| EX-004 | vm.trace_overhead_floor_ratio, vm.instrumentation_reference_ms | 缺少插桩参考值 → MISSING_EVIDENCE | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |

### 明确不支持的能力

- Per-function dynamic CPU hotspots (no perf / Wasmer jitdump in this build).
- Host->Guest function-level call stacks.
- Unperturbed (trace-free) stage baseline: the read-only trace helper hashes the full linear memory at every marker and cannot be switched off without modifying the Go diagnostic code.

