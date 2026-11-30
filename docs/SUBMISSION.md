# 最终提交说明

## 发布内容

- `doctor.py`、`cm_profiler.py`、`doctor_demo/` 与 `harness/lifecycle_harness.py`。
- `skills/chainmaker-performance-doctor/` 的入口、规则、参考和执行脚本。
- `tests/` 的 Profiler、规则与模拟 CMC 验收用例，`demos/` 的两套演示和模拟日志。
- `data/` 的三份既有 WASM 样例，构建时核对固定 SHA-256。
- `reports/` 的真实历史结构化证据、模拟结果和预生成交互式报告。
- README、文档、Apache ECharts 许可和构建脚本。ZIP 内的 `RELEASE-MANIFEST.sha256` 是建议提交文件的精确清单，清单自身也一并提交。

构建包仅复制显式许可的文件。真实历史证据在副本中替换本机路径，发布 HTML 从该副本重新生成。外部 CVW 工程源码、实验库、完整节点日志和数据库、手工 live 运行目录、本机证书配置及未跟踪的 bigInput WASM 不在发布清单中。WASM 样例保留原始字节及其构建符号。

## 构建与校验

```bash
python3 tools/make_release.py --name chainmaker-performance-doctor-final-20261130
cd dist
sha256sum -c chainmaker-performance-doctor-final-20261130.zip.sha256
```

也可使用 `--out` 指向独立目录。构建输出包括展开目录、ZIP 和 ZIP 的 SHA-256 文件。新目录解压后，在包根目录运行 `sha256sum -c RELEASE-MANIFEST.sha256`，再执行 README 的离线复现与规则测试。

## Git 提交准备

建议从审核通过的 ZIP 创建干净的提交树，以便逐项复核交付内容和发布权限。原开发仓库有额外的历史文件和本地实验数据。

```bash
# 在正式 ZIP 所在目录运行
release_zip="$(pwd)/chainmaker-performance-doctor-final-20261130.zip"
mkdir ./submission-git
python3 -m zipfile -e "$release_zip" ./submission-git
cd ./submission-git
sha256sum -c RELEASE-MANIFEST.sha256
git init -b main
git add -- .
git diff --cached --name-status
git commit -m "Release ChainMaker Performance Doctor training submission"

# 获得仓库地址与发布确认后，配置远程
repo_url='ssh://git@host/organization/repository.git'
git remote add origin "$repo_url"
git remote -v
```

如已存在 `origin`，核对目标后用 `git remote set-url origin "$repo_url"` 更新。确认仓库可见性、项目与 WASM 样例的发布授权后，再决定是否推送。仓库层面的许可由项目维护者确认，ECharts 的第三方许可随发布包保留。

## 验收范围

基础离线报告和规则可在独立解压目录复现。场景 A 复用真实历史测量，场景 B 重新生成带 SIMULATED 标记的日志。真实专用四节点 live 联调待验收。重新采集 VM 阶段还需要外部测试模块和动态库。
