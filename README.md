# ChainMaker Performance Doctor

长安链开源训练营最终交付。项目对 WASM 合约和链日志做性能分析，用规则库生成可追溯的诊断，并输出可离线打开的交互式 HTML。

## 安装与快速验收

解压正式发布 ZIP，在包含 `doctor.py` 的目录执行命令。使用 Python 3.9+。`offline`、基础规则测试和模拟日志复现只需要 Python 标准库。HTML 已内嵌 Apache ECharts，直接用浏览器打开 [report.html](reports/demo-html/report.html)。

```bash
python3 doctor.py offline \
  --input reports/phase3.2/unknown_contract_combined \
  --reference reports/phase3/demo_a \
  --reference reports/phase3/demo_b \
  --output out/report.html

python3 -m unittest discover -s tests -p 'test_doctor_rules.py' -v
```

| 发布包中的证据批次 | 内容与口径 |
|---|---|
| `bigInput.ioHeavy` | 真实历史四节点诊断与对应 WASM 静态分析。公开包中的独立复现显示节点指标，也会标注缺少交易级成功率和端到端延迟 |
| `compute.bigNumCal` | 真实历史本地 VM 生命周期测量，含插桩成本和限制说明 |
| 场景 B | `SIMULATED` 模拟日志与规则诊断，可以独立再生成 |

可选 `--cvw-run` 用于接入自己有权使用的外部历史交易数据。文件字段、匹配规则和缺少数据时的行为见 [演示手册](docs/DEMO.md#外部-cvw-历史数据)。

## 复现分析与诊断

以下两个场景脚本会更新各自的 `reports/phase3/demo_*` 目录。若要留存发布原件，请在另一份解压副本中跑场景脚本。

```bash
# 用已采集的 VM 证据重跑规则与报告
python3 demos/scenario_a/run.py --reuse

# 生成模拟日志并重跑规则
python3 demos/scenario_b/run.py --force-fallback-yaml
```

如需从 WASM 重新跑静态分析，安装 WABT 并确保 `wasm-validate`、`wasm-stats` 和 `wasm-objdump` 在 PATH 中。Twiggy 可选。以下命令在 Linux/WSL 执行。

```bash
sudo apt-get install wabt
python3 skills/chainmaker-performance-doctor/scripts/analyze.py \
  --wasm data/fact-go.wasm --mode static --output out/static
python3 -m unittest discover -s tests -v
```

### 动态 harness 配置

重新采集场景 A 需要外部环境。准备包含 `TestInstanceLifecycleMinimal` 的 vm-wasmer v2.4.0 测试模块、与之配套的 `libwasmer.so`、Go 1.25 和 WABT。分别将 `CM_HARNESS_DIR` 与 `CM_WASMER_LIBDIR` 指向测试模块和动态库所在目录，再运行 `python3 demos/scenario_a/run.py`。发布包提供已有测量产物。函数静态指令数用于描述模块结构，VM 阶段时长使用实测数据。

## 四节点 live

`live` 通过 `cmc` 运行小批量专用测试网演示。准备 Linux/WSL、PyYAML、ChainMaker v2.4.x 的 `cmc` 和已授权写入的四节点网络，按 [演示手册](docs/DEMO.md#四节点实时运行) 填写网络清单。

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install PyYAML
python3 doctor.py live --network /path/to/demo-network.json \
  --confirm-network doctor-demo-test --contract compute --method bigNumCal \
  --params '{}' --count 3 --timeout 30 --output out/live-01
```

当前验收覆盖模拟 CMC 的提交回执、日志轮转与写入前拦截。真实专用链 live 联调待验收。

## 加载 Agent Skill

从项目根目录向 Agent 提供 [SKILL.md](skills/chainmaker-performance-doctor/SKILL.md) 路径，并要求先读取该文件，再通过其中的命令分析指定本地证据。例如：

> 请先读取 `skills/chainmaker-performance-doctor/SKILL.md`，用场景 B 的模拟日志调用诊断脚本，保留 SIMULATED 标记，按八节格式报告，并引用规则 ID 和证据。

若 Agent 客户端提供 Skill 注册功能，可注册整个 `skills/chainmaker-performance-doctor` 目录。运行脚本时从项目根目录使用发布包内的依赖。手动加载和 CLI 复现是本包提供的路径，自动发现依赖客户端设置。

发布清单、校验和 Git 提交流程见 [提交说明](docs/SUBMISSION.md)。
