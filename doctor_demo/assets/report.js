"use strict";
const datasets = JSON.parse(document.getElementById("report-data").textContent);
const $ = id => document.getElementById(id);
const colors = ["#237e89", "#396ba6", "#bd6235", "#714f92", "#5b849e", "#b18336"];
const number = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 4});
const fmt = v => Number.isFinite(v) ? number.format(v) : "—";
const ms = v => Number.isFinite(v) ? fmt(v) + " ms" : "缺少数据";
let current;
const charts = new Map();

function el(tag, value, cls) {
  const node = document.createElement(tag);
  if (value != null) node.textContent = value;
  if (cls) node.className = cls;
  return node;
}

function options(id, rows, selected) {
  $(id).replaceChildren(...rows.map(([value, title]) => {
    const opt = el("option", title);
    opt.value = value;
    return opt;
  }));
  if (rows.some(([key]) => key === selected)) $(id).value = selected;
  $(id).disabled = rows.length === 0;
}

function table(id, headers, rows, empty = "缺少数据") {
  if (!rows.length) {
    $(id).replaceChildren(el("p", empty, "missing"));
    return;
  }
  const wrap = el("div", null, "table-wrap");
  const t = el("table");
  const header = t.createTHead().insertRow();
  for (const column of headers) header.append(el("th", column));
  const body = t.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const cell of row) tr.append(el("td", cell ?? "—"));
  }
  wrap.append(t);
  $(id).replaceChildren(wrap);
}

function chart(id, config) {
  let view = charts.get(id);
  $(id).hidden = !config;
  if (!config) {
    if (view) view.clear();
    return;
  }
  if (!view) {
    view = echarts.init($(id));
    charts.set(id, view);
  }
  view.resize();
  view.setOption({color: colors, animation: false,
    tooltip: {trigger: "item", renderMode: "richText", confine: true}, ...config}, true);
}

function bars(id, names, series, unit, horizontal = false) {
  const hasLegend = series.length > 1;
  chart(id, names.length ? {
    legend: {show: hasLegend, left: "center", top: 4, itemGap: 18},
    grid: {left: horizontal ? "34%" : 65, right: horizontal ? 48 : "9%",
      top: hasLegend ? 46 : 24, bottom: horizontal ? 60 : 38},
    xAxis: horizontal
      ? {type: "value", name: unit, nameLocation: "middle", nameGap: 31, axisLabel: {hideOverlap: true}}
      : {type: "category", data: names, axisLabel: {interval: 0}},
    yAxis: horizontal ? {type: "category", data: names, inverse: true, axisLabel: {width: 140, overflow: "truncate"}}
      : {type: "value", name: unit},
    series: series.map(s => ({...s, type: "bar", barMaxWidth: 29})),
  } : null);
}

function plotStats(id, rows, horizontal = false) {
  bars(id, rows.filter(([, r]) => r).map(([k]) => k),
    [["p50", "P50"], ["p95", "P95"], ["max", "最大值"]].map(([field, name]) =>
      ({name, data: rows.filter(([, r]) => r).map(([, r]) => r[field] ?? null)})), "ms", horizontal);
}

function list(values) {
  const ul = el("ul");
  for (const item of values) ul.append(el("li", typeof item === "object" ? Object.values(item).join(" · ") : item));
  return ul;
}

function overview() {
  const t = current.transactions;
  const rows = t.rows || [];
  const measured = rows.filter(r => Number.isFinite(r.e2e_ms));
  const sorted = measured.map(r => r.e2e_ms).sort((a, b) => a - b);
  const percentile = percent => sorted.length ? sorted[Math.ceil(sorted.length * percent) - 1] : null;
  const rate = t.requested > 0 && Number.isFinite(t.successes) ? fmt(100 * t.successes / t.requested) + "%" : "缺少数据";
  const entries = [["交易成功率", rate], ["成功 / 计划", Number.isFinite(t.successes) ? fmt(t.successes) + " / " + fmt(t.requested) : "缺少数据"],
    ["端到端 P50", ms(percentile(.50))], ["端到端 P95", ms(percentile(.95))],
    ["端到端最大值", ms(sorted.at(-1))], ["耗时样本", t.rows ? fmt(sorted.length) : "缺少数据"]];
  $("kpis").replaceChildren(...entries.map(([name, value]) => {
    const card = el("div", null, "kpi");
    card.append(el("span", name), el("strong", value));
    return card;
  }));
  $("latency-scope").textContent = t.latency_scope
    ? t.latency_scope + " · 分位数采用最近秩法。" : "缺少该批次的链上交易回执和端到端耗时。";
  chart("latency-chart", measured.length ? {
    grid: {left: 90, right: 25, top: 30, bottom: 55},
    xAxis: {type: "value", name: "样本序号", nameLocation: "middle", nameGap: 29, min: 1, minInterval: 1},
    yAxis: {type: "value", name: "ms"},
    tooltip: {renderMode: "richText", confine: true, formatter: item =>
      "样本 " + item.value[0] + " · " + ms(item.value[1]) + "\n" + measured[item.dataIndex].tx_id},
    series: [{type: "scatter", symbolSize: 7, data: measured.map((r, i) => [i + 1, r.e2e_ms])}],
  } : null);
  $("tx-details").hidden = !rows.length;
  $("tx-details").open = false;
  table("transactions", ["交易 ID", "区块", "结果", "端到端"], rows.map(r =>
    [r.tx_id, r.block_height, ({success: "成功", failed: "执行失败", unknown: "未确认", inconsistent: "回执不一致"})[r.status] || r.status, ms(r.e2e_ms)]));
  const env = {
    "合约与方法": t.contract ? t.contract + "." + t.method : [current.subject.wasm, current.method].filter(Boolean).join(" · "),
    "WASM SHA-256": current.subject.sha256,
    "分析主机": Object.values(current.environment.analysis_host || {}).join(" · "),
    "工具版本": Object.entries(current.environment.tool_versions || {}).map(kv => kv.join(" ")).join(" · "),
    "VM 模块": current.environment.vm_module,
    "Go": current.environment.go_version,
    "链 ID": t.chain_id || current.config["config.chain_id"],
    "节点与高度": [current.log.nodes?.join(", "), current.log.heights?.join(", ")].filter(Boolean).join(" · "),
    "日志窗口": current.log.time_window ? JSON.stringify(current.log.time_window) : "",
    "链配置": Object.entries(current.config).map(kv => kv.join(" = ")).join(" · "),
    "证据文件": Object.values(current.sources).join(" · "),
    "采集状态": t.collection_status,
    "生成命令": current.command ? JSON.stringify(current.command) : null,
  };
  $("environment").replaceChildren(...Object.entries(env).filter(([, v]) => v).flatMap(([k, v]) =>
    [el("dt", k), el("dd", v)]));
}

const groups = {
  "交易池": {"txpool.fetch": "取交易", "txpool.prune": "筛除", "txpool.cache": "缓存", "txpool.total": "交易池总计"},
  "执行": {"vm.tx_exec": "VM 单笔执行", "core.proposer_vm": "提案 VM", "core.verify_vm": "验证 VM",
    "core.proposer_total": "提案总计", "core.verify_total": "验证总计"},
  "共识": {"consensus.proposal": "Proposal", "consensus.prevote": "Prevote", "consensus.precommit": "Precommit",
    "consensus.wal_total": "WAL 总计", "core.commit_interval": "节点出块间隔"},
  "存储": {"storage.put_block_total": "写入区块", "storage.put_block_writekvdb": "写入 KV", "core.commit_db": "提交 DB"},
};
const metricNames = Object.assign({}, ...Object.values(groups));
const statHeaders = ["指标", "样本", "P50 (ms)", "P95 (ms)", "最大值 (ms)"];

function nodes() {
  const key = $("node-metric").value;
  const rows = Object.entries(current.nodes).map(([node, values]) => [node, values[key]]);
  const hasTail = key === "vm.tx_exec";
  plotStats("node-chart", rows);
  table("node-table", ["节点", ...statHeaders.slice(1), ...(hasTail ? ["≥ 60 s"] : [])],
    rows.map(([node, r]) => [node, fmt(r?.n), fmt(r?.p50), fmt(r?.p95), fmt(r?.max),
      ...(hasTail ? [fmt(r?.over_60s)] : [])]));
}

function stages() {
  const rows = Object.entries(groups[$("stage-set").value]).map(([key, name]) => {
    const values = Object.fromEntries(["p50", "p95", "max"].map(p => [p, current.metrics[key + "_" + p + "_ms"]]));
    const first = values.p50 || values.p95 || values.max;
    const count = first?.evidence?.match(/\bn=(\d+)/)?.[1];
    return [name, first ? {n: count ? Number(count) : null, p50: values.p50?.value,
      p95: values.p95?.value, max: values.max?.value, class: first.class} : null];
  });
  plotStats("stage-chart", rows, true);
  table("stage-table", [...statHeaders, "证据级别"], rows.map(([name, r]) =>
    [name, fmt(r?.n), fmt(r?.p50), fmt(r?.p95), fmt(r?.max), r?.class || "缺少数据"]));
}

function timeline() {
  const events = current.timeline.events.filter(e => e.instance_id === $("instance").value && Number.isFinite(e.t_ms));
  chart("event-chart", events.length ? {
    grid: {left: 75, right: 40, bottom: 35},
    xAxis: {type: "value", name: "ms", scale: true},
    yAxis: {type: "category", data: [...new Set(events.map(e => e.stage))]},
    tooltip: {renderMode: "richText", confine: true, formatter: item =>
      events[item.dataIndex].event + " · " + ms(item.value[0]) + "\nseq " + events[item.dataIndex].seq},
    series: [{type: "scatter", symbolSize: 10, data: events.map(e => [e.t_ms, e.stage])}],
  } : null);
}

function vm() {
  const d = current.dynamic;
  const rows = Object.entries(d.stages || {}).filter(([, r]) => r.unit === "ms" &&
    [r.p50, r.p95, r.max].some(Number.isFinite));
  $("vm-scope").textContent = rows.length ? [
    d.perturbation?.classification || d.status, d.perturbation?.description,
    Number.isFinite(d.instrumentation_reference_ms) ? "插桩参考 " + ms(d.instrumentation_reference_ms) : null,
    Number.isFinite(d.sample_accounting?.calls_observed) ? "观察到调用 " + d.sample_accounting.calls_observed + " 次" : null,
  ].filter(Boolean).join(" · ") : ["缺少 VM 生命周期测量", d.status, d.reason].filter(Boolean).join(" · ");
  plotStats("vm-chart", rows, true);
  table("vm-table", statHeaders, rows.map(([k, r]) => [k, fmt(r.samples), fmt(r.p50), fmt(r.p95), fmt(r.max)]));
  const instances = [...new Set(current.timeline.events.map(e => e.instance_id).filter(Boolean))];
  options("instance", instances.map((id, i) => [id, (i + 1) + " · " + id]));
  $("timeline-note").textContent = current.timeline.note || "缺少实例事件时间线。";
  timeline();
}

function functionName(row) { return row.name || "func[" + row.index + "]"; }

function functions() {
  const q = $("search").value.trim().toLowerCase();
  const rows = current.functions.filter(r => Number.isFinite(r.body_size_bytes) &&
    [functionName(r), r.exported_as, r.index].some(v => String(v ?? "").toLowerCase().includes(q)))
    .sort((a, b) => b.body_size_bytes - a.body_size_bytes);
  const top = rows.slice(0, 100);
  $("search-note").textContent = "匹配 " + fmt(rows.length) + " 个函数 · 展示前 " + fmt(top.length) + " 个";
  $("tree-empty").textContent = rows.length ? "" : "缺少函数体积数据或没有匹配结果。";
  chart("tree-chart", rows.length ? {
    series: [{type: "treemap", name: "函数体积（字节）", roam: false, breadcrumb: {show: false}, nodeClick: false,
      itemStyle: {borderColor: "#fff", gapWidth: 1}, label: {overflow: "truncate"},
      data: top.map(r => ({name: functionName(r), value: r.body_size_bytes}))}],
  } : null);
  table("functions", ["函数", "索引", "导出名", "体积 (B)", "静态指令"], top.map(r =>
    [functionName(r), r.index, r.exported_as, fmt(r.body_size_bytes), fmt(r.static_instruction_count)]),
    "缺少函数体积数据或没有匹配结果。");
}

function diagnosis() {
  const category = $("category").value;
  const facts = current.facts.filter(f => !category || f.category === category);
  $("facts").replaceChildren(...facts.map(f => {
    const card = el("article", null, "fact");
    card.append(el("h3", f.rule_id + " · " + f.title),
      el("p", [f.id, "优先级 " + f.priority, f.severity, f.classification, f.evidence_class].join(" · "), "muted"));
    if (f.fact_scope) card.append(el("p", f.fact_scope));
    if (f.evidence_source) card.append(el("p", f.evidence_source));
    const evidence = Object.entries(f.metrics_used || {}).map(([key, m]) =>
      [key, (Number.isFinite(m.value) ? fmt(m.value) : m.value) + " " + (m.unit || ""), m.class, m.evidence].filter(Boolean).join(" · "));
    for (const [title, values] of [["证据", evidence], ["根因假设", (f.root_cause_hypotheses?.length ?
      f.root_cause_hypotheses : f.probable_causes) || []], ["优化措施", f.recommendations || []], ["验证方案", f.verification_steps || []]]) {
      card.append(el("strong", title), values.length ? list(values) : el("p", "缺少数据", "muted"));
    }
    return card;
  }));
  if (!facts.length) $("facts").append(el("p", current.diagnosed ? "当前筛选没有触发规则。" : "缺少诊断产物。", "missing"));
  const missing = current.missing.filter(m => !category || current.ruleCategories[m.rule_id] === category);
  $("missing-title").textContent = "缺失证据（" + missing.length + "）";
  table("missing", ["规则", "缺失指标", "采集方式"], missing.map(m =>
    [m.rule_id + " · " + m.title, m.missing?.join(", "), m.how_to_collect]), "当前筛选没有缺失证据条目。");
}

function showDataset() {
  current = datasets[Number($("dataset").value)];
  const t = current.transactions;
  $("subject").textContent = current.label;
  const warnings = [...current.warnings, ...(t.warnings || [])];
  if (current.simulated) warnings.unshift("SIMULATED · 本批次含模拟证据。");
  if (current.log.hash_mismatch_heights?.length) warnings.unshift("节点区块哈希不一致 · 高度 " + current.log.hash_mismatch_heights.join(", "));
  $("warnings").replaceChildren(...warnings.map(w => el("p", w, "notice")));
  $("limitations").replaceChildren(list(current.limitations.length ? current.limitations : ["当前产物未提供局限说明。"]));
  const keys = [...new Set(Object.values(current.nodes).flatMap(m => Object.keys(m)))];
  options("node-metric", keys.map(k => [k, metricNames[k] || k]), "vm.tx_exec");
  options("stage-set", Object.keys(groups).map(k => [k, k]), "执行");
  options("category", [["", "全部类别"], ...Object.entries(current.categories)]);
  $("search").value = "";
  const ops = current.opcodes.slice(0, 18);
  bars("opcode-chart", ops.map(o => o.opcode), [{name: "静态出现次数", data: ops.map(o => o.count)}], "次", true);
  $("opcode-empty").textContent = ops.length ? "" : "缺少 WASM 指令分布。";
  overview(); nodes(); stages(); vm(); functions(); diagnosis();
}

options("dataset", datasets.map((d, i) => [String(i), d.label]));
$("dataset").addEventListener("change", showDataset);
$("node-metric").addEventListener("change", nodes);
$("stage-set").addEventListener("change", stages);
$("instance").addEventListener("change", timeline);
$("search").addEventListener("input", functions);
$("category").addEventListener("change", diagnosis);
window.addEventListener("resize", () => charts.forEach(view => view.resize()));
showDataset();
