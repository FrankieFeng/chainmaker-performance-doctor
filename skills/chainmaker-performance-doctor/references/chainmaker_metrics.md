# ChainMaker 日志指标口径（规则库依据）

本文件记录 `rules/bottlenecks.yaml` 所用日志指标的**来源、字段、单位与解析陷阱**。
只收录已经对源码/真实日志核实过的语义；未核实的格式明确标注 UNKNOWN，规则不会依赖它。

## 1. 日志行结构

```
2026-11-20 10:00:00.061	[INFO]	[Consensus]	@chain1	v2@v2.3.5/tbft_status_broadcaster.go:205	<message>
└─ 时间戳(ms) ────────┘ └级别┘ └ 模块 ─┘ └链ID┘ └──────── 源码位置 ────────┘ └─ 消息体 ─┘
```

- 制表符分隔，消息体可能包含逗号/JSON，所以解析器只按 `\t` 切前 6 段（`split("\t", 5)`）。
- 时间戳仅用于**跨节点同高度比较**（commit skew）与相对排序；阶段耗时一律取链自身打印的字段。
- 版本范围：下列文案在 v2.3.4/v2.3.5/v2.3.9 上与源码核对过；v2.4.0_alpha 的 `consensus cost`
  具体文本 **UNKNOWN**，规则不假设。

## 2. 消息 → 字段 → 指标映射

| # | 日志关键字 | 模块 | 字段 | 规则指标 | 源码依据 |
|---|---|---|---|---|---|
| 1 | `FetchTxs, height:H` | TxPool(normal) | `fetch/prune/cache/total` | `txpool.fetch_p50_ms`、`txpool.prune_p50_ms`、`txpool.total_p50_ms`、`txpool.fetch_share` | txpool-normal v2@v2.3.4 `normal_tx_pool.go` L424 |
| 2 | `FetchTxBatches, height:H` | TxPool(batch) | 同上 | 同上 | txpool-batch 实现（同名字段） |
| 3 | `proposer success [H]` | Core proposer | `fetch/filter/begin DB transaction/new snapshot/vm/finalize block/total` | `core.proposer_vm_p50_ms`、`core.proposer_total_p50_ms` | `module/core/syncmode/proposer/block_proposer_impl.go` L391 |
| 4 | `(H/R/PROPOSE) generated proposal` | Consensus | `signBlock/signProposal/total` | `consensus.propose_total_p50_ms`（辅助） | `consensus-tbft` L~2300 |
| 5 | `verify success [H,` | Core verifier | `blockSig/vm/txVerify/txRoot/pool/consensusCheckUsed/total` | `core.verify_vm_p50_ms`（辅助） | `module/core/syncmode/verifier/block_verifier_impl.go` L241 |
| 6 | `(H/R/PRECOMMIT) consensus save wal` | Consensus WAL | `marshalData/marshalEntry/saveWal/total` | `consensus.wal_save_p50_ms` | `consensus-tbft` L2413 |
| 7 | `consensus cost: {"Height":H,...}` | Consensus metrics | `Proposal/Prevote/Precommit`（Go Duration 字符串） | `consensus.proposal_p50_ms`、`consensus.prevote_p50_ms`、`consensus.precommit_p50_ms` | `consensus-tbft/v2@v2.3.5/metrics.go` L61-L77 |
| 8 | `put block[H] quick` | Storage | `marshal/writeFile/writeCache/writeBatchChan/total` | `storage.put_block_total_p50_ms`、`storage.put_block_writekvdb_p50_ms` | `store/v2@v2.3.10/blockstore_impl.go` L905 |
| 9 | `put block[H] common` | Storage | `marshal/writeFile/writeCache/writeKvDB/total` | 同上（writeKvDB 与 writeBatchChan 归并为同一概念指标） | 同上 L817 |
| 10 | `commit block [H` | Core committer | `check/db/ss/conf/pool/pubConEvent/filter/other/total/interval` | `core.commit_db_p50_ms`、`core.commit_total_p50_ms`、`core.commit_interval_p50_ms` | `module/core/common/block_helper.go` L1093 |
| 11 | `attempt enter new height to (H)` | Consensus | 高度 | `log.heights_observed` | TBFT 状态机 |
| 12 | `(H/R/PROPOSE) sendProposeState isProposer: true` | Consensus | 角色 | `log.nonzero_rounds`（轮次集合） | TBFT 状态机 |

派生指标（本仓库显式计算，公式写进 `diagnosis.json.metrics[*].derivation`）：

| 指标 | 公式 | 说明 |
|---|---|---|
| `txpool.fetch_share` | `txpool.fetch_p50_ms / txpool.total_p50_ms` | 取交易占交易池总耗时 |
| `storage.put_block_writekvdb_share` | `writekvdb_p50_ms / put_block_total_p50_ms` | KV 写入占比 |
| `network.block_interval_cv` | `stdev(commit interval) / mean` | 出块节奏抖动 |
| `network.commit_skew_p50_ms` | 每高度 `max(commit_ts) - min(commit_ts)`，再取 P50 | 需要 ≥2 节点 |

## 3. 解析陷阱（旧 time_counter 脚本的真实缺陷，本 Skill 不复用）

| 陷阱 | 旧脚本行为 | 本实现 |
|---|---|---|
| Go `Duration.String()` | 正则 `Key + 整数` 取首位：`2m52.000516922s` → `2000` ms（真值 172000.5），`298.08µs` → `0` | 按 `(\d+(\.\d+)?)(ns|µs|us|ms|s|m|h)` 全量累加 |
| 小数 | 整数字段截断 | 保留小数 |
| 单位后缀 | 用 gawk 非法区间表达式推断（实现相关） | 显式捕获 `ms/us/µs/ns/s`，缺省 ms（链上字段默认 ms） |
| 同名字段多次出现 | 取最后一次匹配 | 每个特征行按**首个**匹配解析，行级样本各自入库 |
| 平均值权重 | 主节点 1 个样本 + 从节点整体 1 个“均值样本”（1:1） | 每个节点每高度独立样本，再取 P50/P95 |
| 阶段求和 | 不求和（`total` 取日志字段） | 同样只取日志 `total`，不自行相加 |
| 日志裁剪 | 就地删除并改写 `system.log*`，失败不恢复 | **只读**，从不修改输入日志 |
| 轮次 | 硬编码 `(H/0/...)`，视图切换后主节点指标全丢 | 记录所有轮次，并输出 `log.nonzero_rounds` |

## 4. 指标解释边界

1. **`interval` 不是单块耗时**：它是同一节点两次提交之间的间隔（`block_helper.go` L1090-L1093），
   包含出块等待、交易不足、共识轮次等全部时间。
2. **阶段字段是链自身计时**，通常包含该阶段内部的部分 IO/锁等待；不要二次相加推断端到端时延。
3. **跨节点时间戳**（commit skew）只有在 NTP 同步可信时才能当事实；否则规则 `NW-001/NW-003`
   只输出 `HYPOTHESIS`。
4. **单位歧义**：个别版本 `total` 可能打印为 `25ms` 或裸 `25`；解析器按“裸数字=ms”处理，
   与源码中该字段以 `time.Since(...).Milliseconds()` 打印的事实一致。
5. **仅 TBFT**：`PROPOSE/PREVOTE/PRECOMMIT`、`consensus save wal`、`consensus cost` 全部来自
   `consensus-tbft`；MaxBFT/Raft/Solo 的规则未实现（见 SKILL.md 第 8 节）。
6. **不要用缺失当正常**：没有 `FetchTxs` 行可能只是该窗口未出块；规则会输出 `MISSING_EVIDENCE`
   而不是“交易池正常”。

## 5. 采集建议

- 采集 INFO 级别日志，保留 `[TxPool]/[Core]/[Consensus]/[Storage]` 四个模块。
- 每个节点一份 `system.log.N`，按同一时间窗采集，保证高度区间重叠 ≥ 10 个块。
- 保留原始日志文件，不要裁剪；需要缩小范围时在解析器里按高度过滤。
- 报告中的证据位置形如 `demos/scenario_b/logs/system.log.1:24`（相对 POC 根目录）。
