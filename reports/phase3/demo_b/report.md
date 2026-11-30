# ChainMaker 性能诊断报告 — simulated-multinode

> **模拟数据声明（SIMULATED）**：本报告中的日志为人工构造的演示数据，用于验证规则与流程，**不是**真实网络采集结果。所有事实的 `evidence_class` 均为 `SIMULATED`。

> 本报告由规则引擎生成（`rules/bottlenecks.yaml`）。所有数值均来自 `diagnosis.json` 的 `metrics`/`facts`；LLM 只能解释与组织文字，**不得改写数值、不得宣称优化已生效**。

## 1. 分析对象与环境

| 项目 | 值 |
|---|---|
| 日志文件 | 4 个 |
| 节点数 | 4 |
| 进入高度范围 | 101 – 112 |
| 时间窗口 | 2026-11-20 10:00:00.005 → 2026-11-20 10:01:16.790（各节点本地时钟） |
| TBFT 轮次（非 0） | 1 |
| 配置文件 | `<POC_ROOT>\demos\scenario_b\config\chainmaker.yml` |
| 数据性质 | SIMULATED（模拟） |

### 1.1 每节点指标（同一次运行，链自身计时）

| 节点 | Proposal P50 | Prevote P50 | Precommit P50 | proposer vm max | verify vm P50 | put block P50 | commit db P50 | 单笔执行 P50 / max (n, ≥60s) |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| node1 | 1,470 | 125.00 | 90.00 | 582.00 | 255.00 | 273.50 | 162.00 | — / — (0, 0) |
| node2 | 1,470 | 125.00 | 90.00 | 546.00 | 261.00 | 273.50 | 162.00 | — / — (0, 0) |
| node3 | 1,470 | 125.00 | 90.00 | 558.00 | 261.00 | 273.50 | 162.00 | — / — (0, 0) |
| node4 | 1,470 | 125.00 | 90.00 | 570.00 | 255.00 | 273.50 | 162.00 | — / — (0, 0) |

单位：ms。`proposer vm max` 只出现在当轮 proposer 节点；`verify vm` 是从节点校验区块时的 VM 阶段。

### 1.2 区块哈希与高度关联

| 高度 | 哈希 | 覆盖节点数 | 一致 |
|---:|---|---:|---|
| 101 | `0…` | 3 | 是 |
| 102 | `0…` | 3 | 是 |
| 103 | `0…` | 3 | 是 |
| 104 | `0…` | 3 | 是 |
| 105 | `0…` | 3 | 是 |
| 106 | `0…` | 3 | 是 |
| 107 | `0…` | 3 | 是 |
| 108 | `0…` | 3 | 是 |
| 109 | `0…` | 3 | 是 |
| 110 | `0…` | 3 | 是 |
| 111 | `0…` | 3 | 是 |
| 112 | `0…` | 3 | 是 |

注：proposer 不校验自己出的块，因此每个高度的哈希覆盖节点数为 N-1 属正常；覆盖数为 N-2 或哈希不一致才是数据缺口/分叉信号。

### 1.4 配置值与实测对照（配置本身不是测量）

| 项目 | 配置值 | 实测值 | 说明 |
|---|---:|---:|---|
| 状态库 | leveldb | put block P50 273.50 ms | 落盘耗时占比见 ST-* 规则 |

### 1.5 日志连续性与全节点静默

| 节点 | 最长无日志间隔 | 起 | 止 |
|---|---:|---|---|
| node1 | 11,205 ms | 2026-11-20 10:00:17.900 | 2026-11-20 10:00:29.105 |
| node2 | 10,555 ms | 2026-11-20 10:00:18.550 | 2026-11-20 10:00:29.105 |
| node3 | 11,165 ms | 2026-11-20 10:00:17.940 | 2026-11-20 10:00:29.105 |
| node4 | 11,135 ms | 2026-11-20 10:00:17.970 | 2026-11-20 10:00:29.105 |

全节点同时静默的最长窗口：**10,555 ms**（2026-11-20 10:00:18.550 @node2 → 2026-11-20 10:00:29.105 @node1）。
静默窗口 / 最大出块间隔 = 0.9178。

说明：静默窗口只说明这段时间没有任何节点写日志——既可能是进程/主机卡住，也可能是四个节点都在等同一个提案者（此时只有提案者无输出）。**但任何跨越该窗口的链侧计时（vm / executionTime / interval）都包含这段等待**，不能用于估算合约 CPU 成本；是否为主机级停顿需主机监控或外部心跳确认。

## 2. 性能瓶颈及优先级

| 优先级 | 事实 | 规则 | 类别 | 严重度 | 事实等级 | 关键指标 |
|---:|---|---|---|---|---|---|
| 1 | FACT-01 | CS-001 | 共识延迟 | critical | CONFIRMED_FACT | consensus.proposal_p50_ms=1,470 |
| 2 | FACT-02 | CS-004 | 共识延迟 | critical | CONFIRMED_FACT | core.commit_interval_p50_ms=7,200 |
| 3 | FACT-03 | CS-003 | 共识延迟 | high | CONFIRMED_FACT | consensus.wal_save_p50_ms=138.00 |
| 4 | FACT-04 | ST-001 | 状态数据库性能问题 | high | CONFIRMED_FACT | storage.put_block_total_p50_ms=273.50 |
| 5 | FACT-05 | ST-003 | 状态数据库性能问题 | high | CONFIRMED_FACT | core.commit_db_p50_ms=162.00, core.commit_total_p50_ms=352.00 |
| 6 | FACT-06 | NW-001 | 网络通信问题 | high | HYPOTHESIS | network.commit_skew_p50_ms=650.00, network.nodes_observed=4.00 |
| 7 | FACT-07 | TP-001 | 交易池拥塞 | high | CONFIRMED_FACT | txpool.fetch_p50_ms=213.00, txpool.total_p50_ms=269.00, txpool.fetch_share=0.7918 |
| 8 | FACT-08 | EX-005 | 交易执行瓶颈 | medium | CONFIRMED_FACT | core.proposer_vm_p50_ms=516.00, core.proposer_total_p50_ms=836.00 |
| 9 | FACT-09 | ST-002 | 状态数据库性能问题 | medium | CONFIRMED_FACT | storage.put_block_writekvdb_p50_ms=217.50, storage.put_block_total_p50_ms=273.50, storage.put_block_writekvdb_share=0.7952 |
| 10 | FACT-10 | NW-002 | 网络通信问题 | medium | HYPOTHESIS | network.block_interval_cv=0.547, network.block_interval_samples=48.00, core.commit_interval_p50_ms=7,200 |
| 11 | FACT-11 | TP-002 | 交易池拥塞 | medium | CONFIRMED_FACT | txpool.total_p50_ms=269.00 |

## 3. 对应证据、指标、日志或函数

### FACT-01 · Proposal 阶段耗时过长 (CS-001)

- 证据类别：`SIMULATED`
- 规则条件：`consensus.proposal_p50_ms >= 1000`
- 证据来源：system.log: 'consensus cost: {"Height":H,...}' 的 Proposal 字段（Go Duration 字符串，需正确解析）
- 口径与边界：Proposal 是共识轮内的阶段计时。当区块构造/交易执行在提案之前完成时，Proposal 阶段可能只是下游等待，不能据此把根因归给共识算法本身；需与 proposer vm、txpool 字段按高度对齐后再归因。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `consensus.proposal_p50_ms` | 1,470 | ms | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:4 |

### FACT-02 · 出块间隔过长 (CS-004)

- 证据类别：`SIMULATED`
- 规则条件：`core.commit_interval_p50_ms >= 3000`
- 证据来源：system.log: 'commit block [H' 的 interval 字段（节点两次提交间隔）
- 口径与边界：interval 是节点本地两次提交的墙钟差，含区块构造、执行、共识与落盘的全过程，不能直接归因于共识算法。间隔样本呈双峰（多数正常块 + 个别超长块）时 P50 落在两峰之间，必须同时看 max 与单块交易数。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `core.commit_interval_p50_ms` | 7,200 | ms | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:8 |

### FACT-03 · 共识 WAL 落盘耗时过高 (CS-003)

- 证据类别：`SIMULATED`
- 规则条件：`consensus.wal_save_p50_ms >= 100`
- 证据来源：system.log: '(H/R/PRECOMMIT) consensus save wal' 的 total 字段

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `consensus.wal_save_p50_ms` | 138.00 | ms | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:5 |

### FACT-04 · 区块落盘（put block）耗时过高 (ST-001)

- 证据类别：`SIMULATED`
- 规则条件：`storage.put_block_total_p50_ms >= 150`
- 证据来源：system.log: 'put block[H] quick' 或 'put block[H] common' 的 total 字段
- 口径与边界：该规则是绝对阈值，不看出块间隔。出块间隔远大于该值（例如执行阶段占主导）时，落盘耗时不是根因；必须与该轮 commit interval 对比后再排优先级。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `storage.put_block_total_p50_ms` | 273.50 | ms | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:7 |

### FACT-05 · 区块提交的数据库阶段耗时过高 (ST-003)

- 证据类别：`SIMULATED`
- 规则条件：`core.commit_db_p50_ms >= 100`
- 证据来源：system.log: 'commit block [H' 的 db 与 total 字段
- 口径与边界：绝对阈值，不看出块间隔占比。若该轮出块间隔是它的数十倍（执行阶段占主导），则数据库不是根因，只作为背景耗时。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `core.commit_db_p50_ms` | 162.00 | ms | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:8 |
| `core.commit_total_p50_ms` | 352.00 | ms | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:8 |

### FACT-06 · 多节点提交时间偏差过大（跨节点时钟口径） (NW-001)

- 证据类别：`SIMULATED`
- 规则条件：`network.commit_skew_p50_ms >= 300 and network.nodes_observed >= 2`
- 证据来源：多节点 system.log 的 'commit block [H' 行首时间戳，同一高度 max-min

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `network.commit_skew_p50_ms` | 650.00 | ms | SIMULATED | per-height commit-time span across 12 heights |
| `network.nodes_observed` | 4.00 | count | SIMULATED | — |

### FACT-07 · 交易池取交易耗时占交易池总耗时主导 (TP-001)

- 证据类别：`SIMULATED`
- 规则条件：`txpool.fetch_share >= 0.5 and txpool.fetch_p50_ms >= 50`
- 证据来源：system.log: 'FetchTxs, height:H'（txpool-normal）或 'FetchTxBatches, height:H'（txpool-batch）中的 fetch/total 字段

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `txpool.fetch_p50_ms` | 213.00 | ms | SIMULATED | n=12; first=demos/scenario_b/logs/system.log.1:24 |
| `txpool.total_p50_ms` | 269.00 | ms | SIMULATED | n=12; first=demos/scenario_b/logs/system.log.1:24 |
| `txpool.fetch_share` | 0.7918 | ratio | SIMULATED | n=12; first=demos/scenario_b/logs/system.log.1:24 |

### FACT-08 · 区块构造阶段 VM 执行占比过高 (EX-005)

- 证据类别：`SIMULATED`
- 规则条件：`core.proposer_vm_p50_ms / core.proposer_total_p50_ms >= 0.4 and core.proposer_vm_p50_ms >= 50`
- 证据来源：system.log: 'proposer success [H]' 的 vm 与 total 字段（core proposer 计时）

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `core.proposer_vm_p50_ms` | 516.00 | ms | SIMULATED | n=12; first=demos/scenario_b/logs/system.log.1:25 |
| `core.proposer_total_p50_ms` | 836.00 | ms | SIMULATED | n=12; first=demos/scenario_b/logs/system.log.1:25 |

### FACT-09 · 落盘时间里 KVDB 写入占主导 (ST-002)

- 证据类别：`SIMULATED`
- 规则条件：`storage.put_block_writekvdb_share >= 0.5 and storage.put_block_writekvdb_p50_ms >= 50`
- 证据来源：system.log: 'put block[H] common' 的 writeKvDB/total 字段（quick 模式对应 writeBatchChan）

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `storage.put_block_writekvdb_p50_ms` | 217.50 | ms | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:7 |
| `storage.put_block_total_p50_ms` | 273.50 | ms | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:7 |
| `storage.put_block_writekvdb_share` | 0.7952 | ratio | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:7 |

### FACT-10 · 出块间隔抖动过大（仅抖动信号，不单独作为网络证据） (NW-002)

- 证据类别：`SIMULATED`
- 规则条件：`network.block_interval_samples >= 5 and network.block_interval_cv >= 0.5 and core.commit_interval_p50_ms >= 1000`
- 证据来源：system.log: 'commit block [H' 的 interval 字段序列（P50 与变异系数）
- 口径与边界：抖动本身不是网络证据：执行长尾、GC、交易到达不均都会造成 interval 方差。当 EX-006/EX-007 触发时不得把抖动归因为网络；只有配合 RTT/丢包/时钟同步证据才能升级。样本少于 5 个时 CV 不可解释，规则降级为 MISSING_EVIDENCE。

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `network.block_interval_cv` | 0.547 | ratio | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:8 |
| `network.block_interval_samples` | 48.00 | count | SIMULATED | — |
| `core.commit_interval_p50_ms` | 7,200 | ms | SIMULATED | n=48; first=demos/scenario_b/logs/system.log.1:8 |

### FACT-11 · 交易池单块取交易绝对耗时过高 (TP-002)

- 证据类别：`SIMULATED`
- 规则条件：`txpool.total_p50_ms >= 200`
- 证据来源：system.log: 'FetchTxs, height:H' 的 total 字段（链自身计时）

| 指标 | 值 | 单位 | 证据等级 | 证据位置 |
|---|---:|---|---|---|
| `txpool.total_p50_ms` | 269.00 | ms | SIMULATED | n=12; first=demos/scenario_b/logs/system.log.1:24 |

## 4. 已确认事实与根因假设

### 4.1 已确认事实（CONFIRMED_FACT）

- **FACT-01 Proposal 阶段耗时过长**：条件成立，指标来自`SIMULATED` 证据（见第 3 节）。
  - 口径说明：Proposal 是共识轮内的阶段计时。当区块构造/交易执行在提案之前完成时，Proposal 阶段可能只是下游等待，不能据此把根因归给共识算法本身；需与 proposer vm、txpool 字段按高度对齐后再归因。
- **FACT-02 出块间隔过长**：条件成立，指标来自`SIMULATED` 证据（见第 3 节）。
  - 口径说明：interval 是节点本地两次提交的墙钟差，含区块构造、执行、共识与落盘的全过程，不能直接归因于共识算法。间隔样本呈双峰（多数正常块 + 个别超长块）时 P50 落在两峰之间，必须同时看 max 与单块交易数。
- **FACT-03 共识 WAL 落盘耗时过高**：条件成立，指标来自`SIMULATED` 证据（见第 3 节）。
- **FACT-04 区块落盘（put block）耗时过高**：条件成立，指标来自`SIMULATED` 证据（见第 3 节）。
  - 口径说明：该规则是绝对阈值，不看出块间隔。出块间隔远大于该值（例如执行阶段占主导）时，落盘耗时不是根因；必须与该轮 commit interval 对比后再排优先级。
- **FACT-05 区块提交的数据库阶段耗时过高**：条件成立，指标来自`SIMULATED` 证据（见第 3 节）。
  - 口径说明：绝对阈值，不看出块间隔占比。若该轮出块间隔是它的数十倍（执行阶段占主导），则数据库不是根因，只作为背景耗时。
- **FACT-07 交易池取交易耗时占交易池总耗时主导**：条件成立，指标来自`SIMULATED` 证据（见第 3 节）。
- **FACT-08 区块构造阶段 VM 执行占比过高**：条件成立，指标来自`SIMULATED` 证据（见第 3 节）。
- **FACT-09 落盘时间里 KVDB 写入占主导**：条件成立，指标来自`SIMULATED` 证据（见第 3 节）。
- **FACT-11 交易池单块取交易绝对耗时过高**：条件成立，指标来自`SIMULATED` 证据（见第 3 节）。

### 4.2 根因假设（HYPOTHESIS）

- **FACT-06 多节点提交时间偏差过大（跨节点时钟口径）**：指标已成立，但归因依赖未验证前提（如跨节点时钟同步），需要第 7 节的实验确认。
  - 可能原因：节点间网络 RTT 高或丢包重传
  - 可能原因：节点时钟未做 NTP 同步（此时偏差不代表网络）
  - 可能原因：个别节点处理慢，提交滞后
- **FACT-10 出块间隔抖动过大（仅抖动信号，不单独作为网络证据）**：指标已成立，但归因依赖未验证前提（如跨节点时钟同步），需要第 7 节的实验确认。
  - 可能原因：单块执行长尾拉长个别出块间隔（先看 EX-006/EX-007）
  - 可能原因：GC 或磁盘抖动
  - 可能原因：交易到达不均匀（突发流量）
  - 可能原因：网络抖动导致投票/提案偶发超时（需 RTT/丢包证据）

### 4.3 未触发的可测规则

以下规则指标齐全且条件不成立（属于「已测且未超标」，不是缺失证据）：

- `TP-003` 交易池清理（prune）耗时异常：`txpool.prune_p50_ms >= 30 and txpool.prune_p50_ms / txpool.total_p50_ms >= 0.3` → 未触发
- `EX-007` 最慢区块的出块间隔几乎全部由 proposer 的 VM 阶段解释：`core.commit_interval_max_ms > 0 and core.proposer_vm_max_ms / core.commit_interval_max_ms >= 0.5` → 未触发
- `EX-009` 全节点日志同步静默：链侧计时跨越静默窗口：`log.all_node_silence_ms >= 60000` → 未触发
- `CS-002` Prevote/Precommit 投票阶段耗时过长：`consensus.prevote_p50_ms >= 500 or consensus.precommit_p50_ms >= 500` → 未触发
- `NW-003` 提交时间偏差长尾过大：`network.commit_skew_p95_ms >= 1000 and network.nodes_observed >= 2` → 未触发

## 5. 具体优化措施

### FACT-01 · 共识延迟

1. 先排除交易池与执行瓶颈（TP-*/EX-*），Proposal 阶段常是它们的下游
2. 检查主节点资源使用（CPU/IO）与日志中的视图切换次数
3. 核对 TBFT 超时参数与网络 RTT 是否匹配

### FACT-02 · 共识延迟

1. 先判断是『无交易等待』还是『有交易但慢』：对比 txpool total 与 interval
2. 核对共识超时与出块间隔配置
3. 排除下游执行/存储瓶颈

### FACT-03 · 共识延迟

1. 把 WAL 放到独立低延迟磁盘，避免与状态库争用
2. 检查 marshalData/marshalEntry 占比，必要时减少冗余字段
3. 评估批量提交/异步刷盘策略（需保证崩溃一致性）

### FACT-04 · 状态数据库性能问题

1. 将状态库放到独立 SSD/NVMe，避免与 WAL/日志争用
2. 调整 writeBatch 批次大小与缓存
3. 检查是否开启了不必要的同步刷盘

### FACT-05 · 状态数据库性能问题

1. 合并/减少重复落盘路径
2. 把提交阶段写操作与区块落盘解耦（需保证一致性）
3. 监控磁盘队列深度与写放大系数

### FACT-06 · 网络通信问题

1. 先确认所有节点 NTP 同步状态，再解释该指标
2. 检查跨节点网络 RTT 与丢包率
3. 定位滞后节点：保留每节点提交时间，不要只保留平均值

### FACT-07 · 交易池拥塞

1. 核对 txpool.pool_size 与 batch_max_size，按实测出块能力下调池上限或启用批量池（txpool-batch）
2. 在客户端侧限流，避免瞬时灌入超过单块可执行交易数
3. 为 txpool 单独观测 fetch/prune 比例，确认瓶颈在取交易而不是清理

### FACT-08 · 交易执行瓶颈

1. 优先优化执行耗时最高的合约方法（见 EX-001/EX-002）
2. 评估提高并行执行度或缩短单块交易数

### FACT-09 · 状态数据库性能问题

1. 调整 LevelDB/RocksDB 写缓冲与 compaction 参数
2. 评估批量写与 WAL 分离
3. 减少单块状态写入量（合约状态设计优化）

### FACT-10 · 网络通信问题

1. 同时观察 CPU/GC 与网络指标，区分抖动来源
2. 限制突发流量，使用恒定发送速率复测

### FACT-11 · 交易池拥塞

1. 降低单块打包上限（block tx capacity）并观察 total 是否随之下跌
2. 检查交易大小分布，限制超大 payload 交易
3. 为交易池进程设置 CPU 亲和与内存上限，排除资源争抢

**配置背景（仅作上下文，不构成测量）**：`consensus[0].consensus_type=TBFT`, `txpool.pool_size=20000`, `txpool.batch_max_size=1000`, `txpool.max_tx_count=10000`, `storage.provider=leveldb`, `storage.store_path=/data/chain1`, `storage.db_prefix=chain1`

## 6. 优化风险

| 事实 | 风险 | 回滚/缓解 |
|---|---|---|
| FACT-01 | 缩短共识超时可能增加视图切换与空块 | 在隔离环境按阶梯调整超时，观察轮次分布与出块稳定性 |
| FACT-01 | WAL/异步刷盘策略变更可能影响崩溃一致性 | 仅在确认一致性语义后调整，并保留原盘上证据 |
| FACT-02 | 缩短共识超时可能增加视图切换与空块 | 在隔离环境按阶梯调整超时，观察轮次分布与出块稳定性 |
| FACT-02 | WAL/异步刷盘策略变更可能影响崩溃一致性 | 仅在确认一致性语义后调整，并保留原盘上证据 |
| FACT-03 | 缩短共识超时可能增加视图切换与空块 | 在隔离环境按阶梯调整超时，观察轮次分布与出块稳定性 |
| FACT-03 | WAL/异步刷盘策略变更可能影响崩溃一致性 | 仅在确认一致性语义后调整，并保留原盘上证据 |
| FACT-04 | 调整 LevelDB/RocksDB 写缓冲或批次会改变写放大与恢复时间 | 一次只改一个参数，保留原库与压测数据，按第 7 节复测 |
| FACT-04 | 更换磁盘/目录涉及运维窗口与数据迁移 | 先在从节点验证，确认快照与恢复流程 |
| FACT-05 | 调整 LevelDB/RocksDB 写缓冲或批次会改变写放大与恢复时间 | 一次只改一个参数，保留原库与压测数据，按第 7 节复测 |
| FACT-05 | 更换磁盘/目录涉及运维窗口与数据迁移 | 先在从节点验证，确认快照与恢复流程 |
| FACT-06 | 跨节点时间戳结论依赖时钟同步，误判会把时钟偏差当成网络问题 | 先验证 NTP 同步状态，再解释 commit skew；未验证时只作为假设 |
| FACT-06 | 网络参数调优可能影响其他业务流量 | 在隔离网络验证，记录丢包/RTT 基线 |
| FACT-07 | 下调 pool_size / 单块交易数会降低峰值吞吐，可能加剧丢弃或延迟上链 | 保留原配置与采集数据；灰度单节点调整，观察 pending 深度与丢弃率后回滚或推广 |
| FACT-07 | 客户端限流可能被业务方视为吞吐下降 | 限流阈值以实测出块能力为依据，并在报告中写明依据 |
| FACT-08 | 合约算法改写可能改变计算结果或状态布局 | 优化前后必须保持 correctness.ok=true、gas/结果一致，并用同一输入回归 |
| FACT-08 | 把两个阶段的 P50 比值误读为交易总耗时占比，会高估实例创建优化的收益 | 报告中明确标注比值口径；收益以端到端与多阶段复测为准，不以单一比值定容 |
| FACT-08 | 实例池复用可能引入状态串扰 | 复用不作为默认方案；仅在证明状态隔离与结果一致后作为对照实验 |
| FACT-09 | 调整 LevelDB/RocksDB 写缓冲或批次会改变写放大与恢复时间 | 一次只改一个参数，保留原库与压测数据，按第 7 节复测 |
| FACT-09 | 更换磁盘/目录涉及运维窗口与数据迁移 | 先在从节点验证，确认快照与恢复流程 |
| FACT-10 | 跨节点时间戳结论依赖时钟同步，误判会把时钟偏差当成网络问题 | 先验证 NTP 同步状态，再解释 commit skew；未验证时只作为假设 |
| FACT-10 | 网络参数调优可能影响其他业务流量 | 在隔离网络验证，记录丢包/RTT 基线 |
| FACT-11 | 下调 pool_size / 单块交易数会降低峰值吞吐，可能加剧丢弃或延迟上链 | 保留原配置与采集数据；灰度单节点调整，观察 pending 深度与丢弃率后回滚或推广 |
| FACT-11 | 客户端限流可能被业务方视为吞吐下降 | 限流阈值以实测出块能力为依据，并在报告中写明依据 |

## 7. 验证实验方案

### FACT-01 · CS-001

1. 按高度对齐 Proposal 与 txpool/proposer 字段，确认时间去向
2. 在同一高度区间对比主节点切换前后
3. 判定阈值：proposal_p50 < 500ms

### FACT-02 · CS-004

1. 以固定交易发送速率重测 interval
2. 统计视图切换次数与轮次分布（不要只看 round 0）
3. 判定阈值：interval_p50 接近配置出块间隔（±20%）

### FACT-03 · CS-003

1. 记录 wal total 与磁盘 await/util 的同期曲线
2. 更换磁盘或目录后重测
3. 判定阈值：wal_save_p50 < 30ms

### FACT-04 · ST-001

1. 记录 put block total 与磁盘 await/util 同步曲线
2. 更换磁盘或调整批次后重测
3. 判定阈值：put_block_total_p50 < 60ms

### FACT-05 · ST-003

1. 对齐 put block total 与 commit db 的时间窗口，确认是否重叠
2. 判定阈值：commit_db_p50 < 40ms

### FACT-06 · NW-001

1. 在同步时钟后重测 commit skew
2. 对比 ping/共识消息 RTT 与 skew 的相关性
3. 判定阈值：同步时钟后 skew_p50 < 100ms

### FACT-07 · TP-001

1. 固定并发与交易大小，重复采集同一高度区间的 FetchTxs fetch/total
2. 对照实验：仅调整 pool_size 一个变量，比较 fetch_p50 与 block interval 变化
3. 判定阈值：fetch_p50 下降 ≥30% 且 total_p50 下降 ≥15% 视为有效

### FACT-08 · EX-005

1. 固定交易集合，比较优化合约前后的 proposer vm 字段
2. 判定阈值：vm/total 占比下降 ≥10 个百分点

### FACT-09 · ST-002

1. 对照 quick/common 两种落盘模式的占时结构
2. 判定阈值：writeKvDB 占比 < 40%

### FACT-10 · NW-002

1. 恒定速率压测（隔离环境）对比 CV
2. 判定阈值：interval CV < 0.3

### FACT-11 · TP-002

1. 阶梯式改变 block tx capacity（如 500/1000/2000），记录 txpool.total_p50
2. 同时记录 CPU 使用率，确认 total 与 CPU 同步变化
3. 判定阈值：total_p50 回到 100ms 以下视为缓解

### 复现命令

```bash
python skills/chainmaker-performance-doctor/scripts/diagnose.py --logs demos/scenario_b/logs --config demos/scenario_b/config/chainmaker.yml --simulated --output reports/phase3/demo_b
```

## 8. 尚需补充的数据

| 规则 | 缺失指标 | 缺失处理 | 采集方式 |
|---|---|---|---|
| TP-004 | block.txs_max, config.block_tx_capacity | 缺 put block 的 txs 字段或 bc1.yml 容量 → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| EX-001 | vm.call_method_p50_ms | 未做动态测量或方法不被支持 → MISSING_EVIDENCE（不得用静态指令数代替） | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |
| EX-002 | vm.guest_business_share, vm.guest_business_p50_ms | 未做动态测量 → MISSING_EVIDENCE | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |
| EX-003 | vm.instance_to_call_p50_ratio, vm.new_instance_total_p50_ms | 未做动态测量 → MISSING_EVIDENCE | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |
| EX-004 | vm.trace_overhead_floor_ratio, vm.instrumentation_reference_ms | 缺少插桩参考值 → MISSING_EVIDENCE | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |
| EX-006 | vm.tx_exec_p95_ms, vm.tx_exec_max_ms | 缺少 WASMER 的 invoke vm 行 → MISSING_EVIDENCE；不得用静态指令数或区块平均耗时替代 | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |
| EX-008 | vm.tx_exec_over_60s, vm.tx_exec_over_60s_ratio | 缺 WASMER invoke 行 → MISSING_EVIDENCE | 运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；其它合约方法返回 UNSUPPORTED，不得用静态指令数代替） |
| CS-005 | config.block_interval_ms | 缺 commit interval 或 bc1.yml block_interval → MISSING_EVIDENCE | 采集 system.log（INFO 级 txpool/core/consensus/storage） |
| CS-006 | consensus.timeout_round_pairs, consensus.round_pairs | 缺 consensus cost 行 → MISSING_EVIDENCE（不得用 0 代替「没有超时」） | 采集 system.log（INFO 级 txpool/core/consensus/storage） |

### 诊断告警

- 检测到 TBFT 多轮次 [0, 1]（超时重提 (height,node) 对=0）：consensus 阶段 P50 混合了正常轮与超时重提轮，不能当作单轮延迟基线。

