# ChainMaker Performance Doctor 现场演示

## 离线

在项目根目录运行。此模式只读分析产物，浏览器直接用 `file://` 打开生成的 HTML。

```bash
python3 doctor.py offline \
  --input reports/phase3.2/unknown_contract_combined \
  --reference reports/phase3/demo_a \
  --output out/report.html
```

主批次使用 Phase 3.2 的 `bigInput.ioHeavy` 四节点日志诊断和同合约静态分析。附加批次使用 `compute.bigNumCal` 单机 VM 生命周期测量。通过页首的「证据批次」切换。可重复使用 `--reference` 加载其它批次。

## 外部 CVW 历史数据

如保有配套 CVW 实验原始目录，用 `--cvw-run` 补充真实交易级成功率和耗时。该选项核对历史交易 ID 和诊断区块哈希。

```bash
python3 doctor.py offline \
  --input reports/phase3.2/unknown_contract_combined \
  --cvw-run "$CVW_RUN" \
  --reference reports/phase3/demo_a \
  --output out/report.html
```

`CVW_RUN` 对应 CVW 仓库目录中该历史批次的 `strategy-1/` 运行目录。读取以下三个文件，路径均相对于该目录。

| 文件 | 所需字段 |
|---|---|
| `fixture.json` | `contract`、`method`、`targets[].tx_id` |
| `verification.json` | `planned`、`submitted`、`committed_success` |
| `gas-per-tx.csv` | 表头含 `tx_id,block_height,block_hash,semantic_ok,client_to_ledger_ms`。 `semantic_ok` 的成功值为 `True`，延迟单位为毫秒，空值表示缺测 |

诊断须引用同一批次的四节点日志。CSV 中的交易 ID 须唯一且包含在 fixture 里，每个区块哈希须与 `diagnosis.json` 中对应高度的四节点日志证据一致。命令从结构化产物读取这三份文件，无需节点数据库。

没有这批外部数据时，省略 `--cvw-run`。HTML 仍展示节点统计、系统阶段、WASM、诊断以及其它独立证据批次。交易级成功率、端到端延迟和样本显示「缺少数据」。显式传入不完整或不匹配的目录时，命令会报错。发布包内嵌 Apache ECharts 6.0.0 和许可，包含真实历史及模拟批次。

## 四节点实时运行

真实专用链 live 联调待验收。当前通过的是模拟 CMC 的本地适配器测试。

在可读取四节点日志目录并能访问四个独立 RPC 的 Linux 或 WSL 环境执行。需要 Python 3.9+、PyYAML 和 ChainMaker v2.4.x 的 `cmc`。四个 SDK YAML 均使用单节点配置，包含签名及 TLS 所需的认证信息。合约需提前部署。以下 JSON 的名称、链 ID、创世块哈希、RPC 和路径都由专用演示网的管理者提供。相对路径以清单目录为基准，SDK 认证文件的相对路径以各 SDK YAML 目录为基准。

```json
{
  "name": "doctor-demo-test",
  "dedicated_test_network": true,
  "chain_id": "doctor-demo",
  "genesis_hash": "<该演示网创世块的 64 位十六进制哈希>",
  "cmc": "/path/to/cmc",
  "nodes": {
    "node1": {"rpc": "127.0.0.1:12301", "sdk_config": "node1/sdk.yml", "log_dir": "node1/log"},
    "node2": {"rpc": "127.0.0.1:12302", "sdk_config": "node2/sdk.yml", "log_dir": "node2/log"},
    "node3": {"rpc": "127.0.0.1:12303", "sdk_config": "node3/sdk.yml", "log_dir": "node3/log"},
    "node4": {"rpc": "127.0.0.1:12304", "sdk_config": "node4/sdk.yml", "log_dir": "node4/log"}
  }
}
```

用已部署的 `compute.bigNumCal` 执行演示。本例沿用 CVW 实验的空参数。

```bash
python3 doctor.py live \
  --network /path/to/demo-network.json \
  --confirm-network doctor-demo-test \
  --contract compute --method bigNumCal --params '{}' \
  --count 3 --timeout 30 \
  --output ./runs/doctor-demo-01
```

- 每次使用一个新输出目录。默认顺序执行 3 笔，最多 20 笔，前一笔回执核验结束后才提交下一笔。参数可用 `--params-file` 提供 JSON 字符串映射。
- 写入前，逐节点核对链 ID、创世块哈希、共同高度的区块哈希和合约元数据。提交后逐节点查询交易，用区块高度、交易索引和交易 ID 验证落账，再比较四份结果。端到端耗时截止于客户端轮询观察到的最后一份回执。
- 日志采集记录设备号、inode 和字节位置，支持 ChainMaker 的按时间轮转和 rename/create。若发现截断导致字节范围无法核实，保留已读日志并将链侧诊断标为缺少证据。区块级计时覆盖含本轮交易的整块，可能包含同一区块的其它活动。节点时钟差相关结论沿用既有规则的证据等级。
- 可加 `--wasm /path/to/contract.wasm` 调用原 Profiler 做静态分析。该文件的 SHA-256 会随报告保留，当前适配器未核验链上的合约字节码。VM 生命周期只有独立测量产物可提供，通过离线批次查看。
- `commands/` 保存每条命令、退出状态、stdout 和 stderr。`raw-logs/` 保存原始日志字节范围。`log-start.json`、`log-capture.json`、`log-correlation.json` 记录采集和关联。`transactions.json` 保存提交尝试、四节点回执、结果和时间。存在未确认交易、采集缺口或分析失败时返回非零，并在可用的情况下生成部分报告。
- 可用 `python3 doctor.py offline --input ./runs/doctor-demo-01 --output ./runs/doctor-demo-01/report.html` 从实时运行证据重建报告。

[ECharts 官方手册](https://echarts.apache.org/handbook/en/basics/import/)
