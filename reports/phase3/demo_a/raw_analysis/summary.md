# CM-WasmScope Static Analysis Report

- Generated: 2026-11-27T11:30:10
- Input: `<POC_ROOT>\data\compute-go-cvw.wasm`
- SHA256: `e8b1fe3648b9f731f90352aff1796195f9f1efd1c4043bafec966fac53952507`
- File size: 4,628,317 bytes

## 1. Validation
- wasm-validate 1.0.34: **PASS**

## 2. Opcode distribution (module-level, STATIC counts)
- Total opcodes (wasm-stats, all sections): 1,537,384
- Distinct opcodes: 113

### Reconciliation (independent, per-opcode cross-tool check)
- wasm-stats plain sum: 1,537,384 (reported 1,537,384)
- wasm-objdump -d code opcodes: 1,432,632
- init-expression opcodes (structural, from -x): 104,752
- code + init = 1,537,384
- **reconciliation_ok = True** (mismatched opcodes: 0)
  - `wasm_stats_sum_equals_reported`: PASS
  - `disassembly_total_equals_streamed`: PASS
  - `per_opcode_code_plus_init_equals_wasm_stats`: PASS
- Note: 10,884 raw-hex continuation lines (e.g. br_table label tables) in the disassembly are correctly excluded from instruction counts.

> wasm-stats counts every opcode byte across **all** sections (Code + Data offset expressions + Elem/Global init expressions). wasm-objdump -d only disassembles the **Code section**. The per-function figures below are therefore Code-section-only.

### By category
| Category | Count | % |
|---|---:|---:|
| numeric | 561,426 | 36.518% |
| variable | 473,308 | 30.787% |
| control | 297,502 | 19.351% |
| memory | 177,192 | 11.526% |
| call | 27,310 | 1.776% |
| other | 646 | 0.042% |

### Top 15 opcodes
| Opcode | Count | Category | % |
|---|---:|---|---:|
| local.get | 262,006 | variable | 17.042% |
| end | 142,695 | control | 9.282% |
| i32.const | 141,668 | numeric | 9.215% |
| i64.const | 125,564 | numeric | 8.167% |
| local.set | 100,206 | variable | 6.518% |
| i64.store | 87,416 | memory | 5.686% |
| i32.wrap_i64 | 84,205 | numeric | 5.477% |
| i64.load | 70,270 | memory | 4.571% |
| i64.add | 61,331 | numeric | 3.989% |
| block | 60,687 | control | 3.947% |
| i64.extend_i32_u | 56,274 | numeric | 3.66% |
| local.tee | 44,683 | variable | 2.906% |
| global.set | 35,749 | variable | 2.325% |
| global.get | 30,664 | variable | 1.995% |
| i32.sub | 25,317 | numeric | 1.647% |

> **Important**: these are *static* occurrence counts in the binary, NOT dynamic execution counts. They do not reflect runtime hotness.

## 3. Function inventory
- Imports: 19 | Defined functions: 2819 | Exports: 12 (11 func)

### Exports (contract entry points)
| Export name | Kind | Internal func | Internal name |
|---|---|---:|---|
| _start | func | 1354 | _rt0_wasm_wasip1 |
| SetGas | func | 2831 | SetGas |
| GetGas | func | 2832 | GetGas |
| init_contract | func | 2833 | init_contract |
| upgrade | func | 2834 | upgrade |
| normalCal | func | 2835 | normalCal |
| hashCal | func | 2836 | hashCal |
| bigNumCal | func | 2837 | bigNumCal |
| runtime_type | func | 2744 | runtime_type |
| deallocate | func | 2745 | deallocate |
| allocate | func | 2746 | allocate |
| memory | memory | 0 | - |

### Top 10 functions by static instruction count
| # | Index | Name | Instrs | Body bytes | Exported |
|---:|---:|---|---:|---:|---|
| 1 | 2221 | `github.com_gogo_protobuf_proto.typeMarshaler` | 16,914 | 37,409 |  |
| 2 | 2502 | `github.com_gogo_protobuf_proto.typeUnmarshaler` | 12,529 | 27,426 |  |
| 3 | 314 | `runtime.initMetrics` | 11,213 | 24,507 |  |
| 4 | 1901 | `reflect.StructOf` | 11,176 | 24,486 |  |
| 5 | 2051 | `fmt.__pp_.printValue` | 10,877 | 24,044 |  |
| 6 | 1740 | `time.Time.appendFormat` | 8,093 | 17,243 |  |
| 7 | 1922 | `reflect.Value.call` | 7,150 | 15,747 |  |
| 8 | 2616 | `github.com_gogo_protobuf_proto.__TextMarshaler_.writeStruct` | 6,332 | 13,155 |  |
| 9 | 2497 | `github.com_gogo_protobuf_proto.__unmarshalInfo_.computeUnmarshalInfo` | 6,227 | 13,115 |  |
| 10 | 1778 | `time.nextStdChunk` | 6,115 | 12,146 |  |

## 4. Code size analysis
- Code section: 2,979,122 bytes (64.367% of file)
- Go runtime/stdlib (by name prefix, ESTIMATE): 1,834,501 bytes (61.579% of code)
- Contract/user code (ESTIMATE): 1,144,621 bytes (38.421% of code)

### Section sizes
| Section | Size (bytes) | Count | Custom name |
|---|---:|---:|---|
| Custom | 114 |  | go:buildid |
| Type | 89 | 16 |  |
| Import | 680 | 19 |  |
| Function | 2,821 | 2819 |  |
| Table | 5 | 1 |  |
| Memory | 3 | 1 |  |
| Global | 41 | 8 |  |
| Export | 147 | 12 |  |
| Elem | 5,537 | 1 |  |
| Code | 2,984,502 | 2819 |  |
| Data | 1,534,113 | 49548 |  |
| Custom | 71 |  | producers |
| Custom | 100,108 |  | name |

### Top 10 functions by body size
| # | Index | Name | Body bytes | Kind | Exported |
|---:|---:|---|---:|---|---|
| 1 | 2221 | `github.com_gogo_protobuf_proto.typeMarshaler` | 37,409 | contract_user | False |
| 2 | 2502 | `github.com_gogo_protobuf_proto.typeUnmarshaler` | 27,426 | contract_user | False |
| 3 | 314 | `runtime.initMetrics` | 24,507 | go_runtime_stdlib | False |
| 4 | 1901 | `reflect.StructOf` | 24,486 | go_runtime_stdlib | False |
| 5 | 2051 | `fmt.__pp_.printValue` | 24,044 | go_runtime_stdlib | False |
| 6 | 1740 | `time.Time.appendFormat` | 17,243 | go_runtime_stdlib | False |
| 7 | 1922 | `reflect.Value.call` | 15,747 | go_runtime_stdlib | False |
| 8 | 2616 | `github.com_gogo_protobuf_proto.__TextMarshaler_.writeStruct` | 13,155 | contract_user | False |
| 9 | 2497 | `github.com_gogo_protobuf_proto.__unmarshalInfo_.computeUnmarshalInfo` | 13,115 | contract_user | False |
| 10 | 1778 | `time.nextStdChunk` | 12,146 | go_runtime_stdlib | False |

### Twiggy: SUPPORTED (version twiggy-opt 0.8.0)
#### twiggy top
```text
 Shallow Bytes │ Shallow % │ Item
───────────────┼───────────┼─────────────────────────────────────────────────────────────────────
        251002 ┊     5.42% ┊ data[47662]
        133752 ┊     2.89% ┊ data[47659]
        100103 ┊     2.16% ┊ "function names" subsection
         45378 ┊     0.98% ┊ data[2220]
         37413 ┊     0.81% ┊ github.com_gogo_protobuf_proto.typeMarshaler
         27430 ┊     0.59% ┊ github.com_gogo_protobuf_proto.typeUnmarshaler
         24511 ┊     0.53% ┊ runtime.initMetrics
         24490 ┊     0.53% ┊ reflect.StructOf
         24048 ┊     0.52% ┊ fmt.__pp_.printValue
         22571 ┊     0.49% ┊ data[47663]
         18826 ┊     0.41% ┊ data[35]
         18786 ┊     0.41% ┊ data[47661]
         17247 ┊     0.37% ┊ time.Time.appendFormat
         15750 ┊     0.34% ┊ reflect.Value.call
         14703 ┊     0.32% ┊ data[1]
         14157 ┊     0.31% ┊ data[2362]
         13158 ┊     0.28% ┊ github.com_gogo_protobuf_proto.__TextMarshaler_.writeStruct
         13118 ┊     0.28% ┊ github.com_gogo_protobuf_proto.__unmarshalInfo_.computeUnmarshalInfo
         12149 ┊     0.26% ┊ time.nextStdChunk
         11457 ┊     0.25% ┊ math_big.nat.divRecursiveStep
         11275 ┊     0.24% ┊ fmt.__pp_.doPrintf
         11206 ┊     0.24% ┊ internal_fmtsort.compare
         11117 ┊     0.24% ┊ runtime.findRunnable
         10532 ┊     0.23% ┊ github.com_gogo_protobuf_proto.fieldDefault
         10232 ┊     0.22% ┊ data[49308]
         10048 ┊     0.22% ┊ runtime.__sweepLocked_.sweep
          9665 ┊     0.21% ┊ data[2323]
          9581 ┊     0.21% ┊ runtime.typesEqual
          9261 ┊     0.20% ┊ runtime.newstack
          9131 ┊     0.20% ┊ runtime.gcMarkTermination
       3686220 ┊    79.64% ┊ ... and 52411 more.
       4628317 ┊   100.00% ┊ Σ [52441 Total Rows]

```
#### twiggy monos
```text
 Apprx. Bloat Bytes │ Apprx. Bloat % │ Bytes │ %     │ Monomorphizations
────────────────────┼────────────────┼───────┼───────┼──────────────────
                  0 ┊          0.00% ┊     0 ┊ 0.00% ┊ Σ [0 Total Rows]

```
#### twiggy dominators
```text
 Retained Bytes │ Retained % │ Dominator Tree
────────────────┼────────────┼───────────────────────────────────────────────────────────────────────────────
        1795939 ┊     38.80% ┊ table[0]
        1795935 ┊     38.80% ┊   ⤷ elem[0]
          37413 ┊      0.81% ┊       ⤷ github.com_gogo_protobuf_proto.typeMarshaler
          27430 ┊      0.59% ┊       ⤷ github.com_gogo_protobuf_proto.typeUnmarshaler
          24511 ┊      0.53% ┊       ⤷ runtime.initMetrics
          24490 ┊      0.53% ┊       ⤷ reflect.StructOf
          17247 ┊      0.37% ┊       ⤷ time.Time.appendFormat
          15750 ┊      0.34% ┊       ⤷ reflect.Value.call
          13158 ┊      0.28% ┊       ⤷ github.com_gogo_protobuf_proto.__TextMarshaler_.writeStruct
          13118 ┊      0.28% ┊       ⤷ github.com_gogo_protobuf_proto.__unmarshalInfo_.computeUnmarshalInfo
          12149 ┊      0.26% ┊       ⤷ time.nextStdChunk
          11206 ┊      0.24% ┊       ⤷ internal_fmtsort.compare
          10532 ┊      0.23% ┊       ⤷ github.com_gogo_protobuf_proto.fieldDefault
           8482 ┊      0.18% ┊       ⤷ github.com_gogo_protobuf_proto.__TextMarshaler_.writeAny
           8308 ┊      0.18% ┊       ⤷ log.formatHeader
           8087 ┊      0.17% ┊       ⤷ github.com_gogo_protobuf_proto.makeMapMarshaler
           8049 ┊      0.17% ┊       ⤷ github.com_gogo_protobuf_proto.__marshalInfo_.appendMessageSet
           7755 ┊      0.17% ┊       ⤷ github.com_gogo_protobuf_proto.__Properties_.Parse
           7733 ┊      0.17% ┊       ⤷ github.com_gogo_protobuf_proto.getPropertiesLocked
           7528 ┊      0.16% ┊       ⤷ chainmaker.org_chainmaker_pb_go_v2_vm.__BatchKey_.Unmarshal
           7249 ┊      0.16% ┊       ⤷ runtime.schedtrace
           7110 ┊      0.15% ┊       ⤷ github.com_gogo_protobuf_proto.__unmarshalInfo_.unmarshal
           6907 ┊      0.15% ┊       ⤷ reflect.callMethod
           6751 ┊      0.15% ┊       ⤷ github.com_gogo_protobuf_proto.__marshalInfo_.computeMarshalInfo
           6480 ┊      0.14% ┊       ⤷ reflect.FuncOf
           6356 ┊      0.14% ┊       ⤷ internal_bisect.New
           6327 ┊      0.14% ┊       ⤷ github.com_gogo_protobuf_proto.__marshalInfo_.marshal
           6147 ┊      0.13% ┊       ⤷ runtime.traceback2
           6029 ┊      0.13% ┊       ⤷ bytes.Index
           5957 ┊      0.13% ┊       ⤷ time.Time.GoString
        1534300 ┊     33.15% ┊ [49554 Unreachable Items]

```
#### twiggy garbage
```text
 Bytes   │ Size % │ Garbage Item
─────────┼────────┼─────────────────────────────────────────────
     103 ┊  0.00% ┊ custom section 'go:buildid'
      61 ┊  0.00% ┊ custom section 'producers'
       8 ┊  0.00% ┊ type[5]: (i32, i32, i32, i32) -> i32
       7 ┊  0.00% ┊ type[4]: (i32, i64, i32) -> i32
       6 ┊  0.00% ┊ type[3]: (i32, i32) -> i32
       5 ┊  0.00% ┊ type[7]: (i32, i32) -> nil
     190 ┊  0.00% ┊ Σ [6 Total Rows]
 1534110 ┊ 33.15% ┊ 49548 potential false-positive data segments

```

## 5. Provenance / reproducibility
- Tool versions recorded in each JSON artifact.
- All commands read-only; input WASM not modified.
- Per-function opcode counts derived by parsing `wasm-objdump -d` (WABT disassembly text), not by reimplementing a WASM parser.

## 6. Dynamic profile (Task 3/5)

- Status: **MEASURED** (method `bigNumCal`, 60 observed calls)
- vm_module: chainmaker.org/chainmaker/vm-wasmer/v2 @ v2.4.0
- contract: lifecycle_compute_1.0.0
- mode: fresh_then_no_reuse
- mode_note: Each iteration runs 5 pool.NewInstance -> CallMethod -> CloseInstance calls, then 5 reuse-path InvokeTime calls on discarded+refilled instances. The pool *acquire* (T4/T5) markers are not emitted, so acquire time is not measured.
- harness: TestInstanceLifecycleMinimal (chainmaker-vm-wasmer v2.4.0 production pool + SimContext.CallMethod)
- harness_source: instance_lifecycle_test.go :: TestInstanceLifecycleMinimal
- go_version: go version go1.25.0 linux/amd64
- raw_log: <POC_ROOT>/reports/phase3/demo_a/raw_analysis/raw/lifecycle_go_test.log
- trace_mode: audit
- input: `{"method": "bigNumCal", "params_bytes": 399, "source": "harness fillingBaseParams() (deterministic synthetic input)", "note": "input digest is size + deterministic fixture; no user data involved"}`
- measured wasm sha256: `e8b1fe3648b9f731f90352aff1796195f9f1efd1c4043bafec966fac53952507`
- libwasmer sha256: `dcdfa7164c58856f6e0c01597fd52c9a4c5f7da772751e3a874f7333612c3db9` (33508464 bytes)

### 6.1 Sample accounting (requested vs observed)

- requested samples: 30
- go test iterations: 6 x 10 calls each
- contract calls observed: **60** (fresh=30, reuse=30)
- VM instances observed: **102**
- warmup: requested=3, scope=`first N samples per stage per `go test -count` iteration`
- warmup dropped per stage: new_instance_instantiate=18, wasi_start=18, new_instance_total=18, call_method=18, guest_business_call=18, close_deallocate=18, close_total=18
- note: requested_samples counts fresh CallMethod samples; every iteration also runs 5 reuse-path calls, so calls_observed is about twice requested_samples. Instance count is traced, not assumed.

### 6.2 Result correctness (independent checks)

- **ok = True**
  - `result_code_all_zero`: PASS
  - `gas_deterministic`: PASS
  - `parameter_bytes_consistent`: PASS
  - `no_call_errors`: PASS
  - `wasi_start_normal`: PASS
  - `memory_size_unchanged`: PASS
  - `callmethod_memory_delta_nonzero`: PASS
  - `fresh_summary_present`: PASS
  - `all_stages_measured`: PASS
  - `ctx_ptr_unique_per_call`: PASS (informational)
- gas values: [105920]; parameter bytes: [399]; result codes: ['0']
- fresh-instance memory digests per iteration: [10, 10, 10, 10, 10, 10] (Fresh instances do not share one memory image (distinct_hashes > 1 is expected and is NOT a failure).)

### 6.3 Measurement perturbation (mandatory disclosure)

- classification: **TRACE_INSTRUMENTED_NOT_BASELINE**
- instance_lifecycle_trace.go computes SHA-256 over the entire linear memory on every marker and prints JSON to stdout under a mutex. Timestamps are taken before that work, so every measured interval includes at least one full-memory SHA-256 plus JSON/stdout cost.
- memory hashed per marker: 3,211,264 bytes
- host SHA-256 reference for one 8 MiB buffer: **2.1 ms** (measured independently with Python hashlib; Go crypto/sha256 is the same order of magnitude). It is a reference floor, never subtracted from the numbers below.
- unperturbed baseline: UNSUPPORTED: disabling the per-marker memory hash requires modifying the Go trace helper, which is outside the read-only adapter scope.

### 6.4 Internal consistency

- `new_instance_total_covers_components`: PASS
- `call_method_covers_guest_business`: PASS
- `close_total_covers_deallocate`: PASS
- P50-level structural sanity checks; not an accuracy proof.

| Stage (MEASURED, wall clock, instrumented) | samples | P50 (ms) | P95 (ms) | min | max |
|---|---:|---:|---:|---:|---:|
| new_instance_instantiate | 84 | 2.675 | 5.296 | 1.568 | 6.71 |
| wasi_start | 84 | 3.756 | 5.426 | 2.877 | 7.331 |
| new_instance_total | 84 | 8.342 | 12.243 | 6.301 | 14.421 |
| call_method | 42 | 14.743 | 17.968 | 13.419 | 19.09 |
| guest_business_call | 42 | 4.882 | 7.239 | 4.314 | 8.525 |
| close_deallocate | 83 | 4.606 | 6.515 | 3.908 | 8.831 |
| close_total | 83 | 9.502 | 12.579 | 8.568 | 14.17 |

> These are **measured** wall-clock stage timings from the external harness. They are dynamic evidence, distinct from static opcode counts and must not be interpreted as per-instruction CPU cost. They are **trace-instrumented**, not an unperturbed baseline.

## 7. Native Go benchmark proxy (NOT in-WASM)

- Status: **UNSUPPORTED** — benchmark log not found: None

## 8. Not supported (explicit)

- Function-level dynamic CPU hotspots: needs perf + Wasmer jitdump/perfmap (see docs/WASMER_PROFILING_FEASIBILITY.md). Marked UNSUPPORTED, not estimated.
- Host API call counts and reuse-path acquire timings (T4/T5): not emitted by the current read-only harness.

