# CM-WasmScope Static Analysis Report

- Generated: 2026-11-27T16:36:26
- Input: `<POC_ROOT>/data/bigInput-go-cvw.wasm`
- SHA256: `61a6142dbac50b3b10afdb4d16fb40217b9acbb4d02567aa5fc441eafad8ed65`
- File size: 4,214,152 bytes

## 1. Validation
- wasm-validate 1.0.34: **PASS**

## 2. Opcode distribution (module-level, STATIC counts)
- Total opcodes (wasm-stats, all sections): 1,398,305
- Distinct opcodes: 113

### Reconciliation (independent, per-opcode cross-tool check)
- wasm-stats plain sum: 1,398,305 (reported 1,398,305)
- wasm-objdump -d code opcodes: 1,300,965
- init-expression opcodes (structural, from -x): 97,340
- code + init = 1,398,305
- **reconciliation_ok = True** (mismatched opcodes: 0)
  - `wasm_stats_sum_equals_reported`: PASS
  - `disassembly_total_equals_streamed`: PASS
  - `per_opcode_code_plus_init_equals_wasm_stats`: PASS
- Note: 9,885 raw-hex continuation lines (e.g. br_table label tables) in the disassembly are correctly excluded from instruction counts.

> wasm-stats counts every opcode byte across **all** sections (Code + Data offset expressions + Elem/Global init expressions). wasm-objdump -d only disassembles the **Code section**. The per-function figures below are therefore Code-section-only.

### By category
| Category | Count | % |
|---|---:|---:|
| numeric | 509,222 | 36.417% |
| variable | 430,693 | 30.801% |
| control | 272,542 | 19.491% |
| memory | 159,919 | 11.437% |
| call | 25,360 | 1.814% |
| other | 569 | 0.041% |

### Top 15 opcodes
| Opcode | Count | Category | % |
|---|---:|---|---:|
| local.get | 236,487 | variable | 16.912% |
| i32.const | 131,218 | numeric | 9.384% |
| end | 131,008 | control | 9.369% |
| i64.const | 113,052 | numeric | 8.085% |
| local.set | 91,144 | variable | 6.518% |
| i64.store | 79,280 | memory | 5.67% |
| i32.wrap_i64 | 75,859 | numeric | 5.425% |
| i64.load | 63,010 | memory | 4.506% |
| block | 55,201 | control | 3.948% |
| i64.add | 55,072 | numeric | 3.938% |
| i64.extend_i32_u | 50,619 | numeric | 3.62% |
| local.tee | 41,241 | variable | 2.949% |
| global.set | 33,301 | variable | 2.382% |
| global.get | 28,520 | variable | 2.04% |
| i32.sub | 23,450 | numeric | 1.677% |

> **Important**: these are *static* occurrence counts in the binary, NOT dynamic execution counts. They do not reflect runtime hotness.

## 3. Function inventory
- Imports: 18 | Defined functions: 2615 | Exports: 11 (10 func)

### Exports (contract entry points)
| Export name | Kind | Internal func | Internal name |
|---|---|---:|---|
| _start | func | 1349 | _rt0_wasm_wasip1 |
| init_contract | func | 2627 | init_contract |
| upgrade | func | 2628 | upgrade |
| inputSize | func | 2629 | inputSize |
| inputSizeMulti | func | 2630 | inputSizeMulti |
| sleep5 | func | 2631 | sleep5 |
| ioHeavy | func | 2632 | ioHeavy |
| runtime_type | func | 2616 | runtime_type |
| deallocate | func | 2617 | deallocate |
| allocate | func | 2618 | allocate |
| memory | memory | 0 | - |

### Top 10 functions by static instruction count
| # | Index | Name | Instrs | Body bytes | Exported |
|---:|---:|---|---:|---:|---|
| 1 | 2086 | `github.com_gogo_protobuf_proto.typeMarshaler` | 16,914 | 37,409 |  |
| 2 | 2367 | `github.com_gogo_protobuf_proto.typeUnmarshaler` | 12,529 | 27,426 |  |
| 3 | 313 | `runtime.initMetrics` | 11,213 | 24,507 |  |
| 4 | 1616 | `reflect.StructOf` | 11,176 | 24,486 |  |
| 5 | 1904 | `fmt.__pp_.printValue` | 10,877 | 24,044 |  |
| 6 | 1783 | `time.Time.appendFormat` | 8,093 | 17,243 |  |
| 7 | 1637 | `reflect.Value.call` | 7,150 | 15,747 |  |
| 8 | 2483 | `github.com_gogo_protobuf_proto.__TextMarshaler_.writeStruct` | 6,273 | 13,021 |  |
| 9 | 2362 | `github.com_gogo_protobuf_proto.__unmarshalInfo_.computeUnmarshalInfo` | 6,227 | 13,115 |  |
| 10 | 1929 | `log.formatHeader` | 6,165 | 13,189 |  |

## 4. Code size analysis
- Code section: 2,706,836 bytes (64.232% of file)
- Go runtime/stdlib (by name prefix, ESTIMATE): 1,802,471 bytes (66.59% of code)
- Contract/user code (ESTIMATE): 904,365 bytes (33.41% of code)

### Section sizes
| Section | Size (bytes) | Count | Custom name |
|---|---:|---:|---|
| Custom | 114 |  | go:buildid |
| Type | 85 | 15 |  |
| Import | 644 | 18 |  |
| Function | 2,617 | 2615 |  |
| Table | 5 | 1 |  |
| Memory | 3 | 1 |  |
| Global | 41 | 8 |  |
| Export | 142 | 11 |  |
| Elem | 5,128 | 1 |  |
| Code | 2,711,823 | 2615 |  |
| Data | 1,399,435 | 46046 |  |
| Custom | 71 |  | producers |
| Custom | 93,958 |  | name |

### Top 10 functions by body size
| # | Index | Name | Body bytes | Kind | Exported |
|---:|---:|---|---:|---|---|
| 1 | 2086 | `github.com_gogo_protobuf_proto.typeMarshaler` | 37,409 | contract_user | False |
| 2 | 2367 | `github.com_gogo_protobuf_proto.typeUnmarshaler` | 27,426 | contract_user | False |
| 3 | 313 | `runtime.initMetrics` | 24,507 | go_runtime_stdlib | False |
| 4 | 1616 | `reflect.StructOf` | 24,486 | go_runtime_stdlib | False |
| 5 | 1904 | `fmt.__pp_.printValue` | 24,044 | go_runtime_stdlib | False |
| 6 | 1783 | `time.Time.appendFormat` | 17,243 | go_runtime_stdlib | False |
| 7 | 1637 | `reflect.Value.call` | 15,747 | go_runtime_stdlib | False |
| 8 | 1929 | `log.formatHeader` | 13,189 | contract_user | False |
| 9 | 2362 | `github.com_gogo_protobuf_proto.__unmarshalInfo_.computeUnmarshalInfo` | 13,115 | contract_user | False |
| 10 | 2483 | `github.com_gogo_protobuf_proto.__TextMarshaler_.writeStruct` | 13,021 | contract_user | False |

### Twiggy: SUPPORTED (version twiggy-opt 0.8.0)
#### twiggy top
```text
 Shallow Bytes │ Shallow % │ Item
───────────────┼───────────┼─────────────────────────────────────────────────────────────────────
        225485 ┊     5.35% ┊ data[44266]
        125655 ┊     2.98% ┊ data[44263]
         93953 ┊     2.23% ┊ "function names" subsection
         43802 ┊     1.04% ┊ data[2112]
         37413 ┊     0.89% ┊ github.com_gogo_protobuf_proto.typeMarshaler
         27430 ┊     0.65% ┊ github.com_gogo_protobuf_proto.typeUnmarshaler
         24511 ┊     0.58% ┊ runtime.initMetrics
         24490 ┊     0.58% ┊ reflect.StructOf
         24048 ┊     0.57% ┊ fmt.__pp_.printValue
         20939 ┊     0.50% ┊ data[44267]
         18331 ┊     0.43% ┊ data[31]
         17247 ┊     0.41% ┊ time.Time.appendFormat
         16607 ┊     0.39% ┊ data[0]
         15750 ┊     0.37% ┊ reflect.Value.call
         13192 ┊     0.31% ┊ log.formatHeader
         13118 ┊     0.31% ┊ github.com_gogo_protobuf_proto.__unmarshalInfo_.computeUnmarshalInfo
         13024 ┊     0.31% ┊ github.com_gogo_protobuf_proto.__TextMarshaler_.writeStruct
         12149 ┊     0.29% ┊ time.nextStdChunk
         11275 ┊     0.27% ┊ fmt.__pp_.doPrintf
         11206 ┊     0.27% ┊ internal_fmtsort.compare
         11117 ┊     0.26% ┊ runtime.findRunnable
         10872 ┊     0.26% ┊ data[44265]
         10532 ┊     0.25% ┊ github.com_gogo_protobuf_proto.fieldDefault
         10048 ┊     0.24% ┊ runtime.__sweepLocked_.sweep
          9977 ┊     0.24% ┊ data[2236]
          9581 ┊     0.23% ┊ runtime.typesEqual
          9261 ┊     0.22% ┊ runtime.newstack
          9131 ┊     0.22% ┊ runtime.gcMarkTermination
          8743 ┊     0.21% ┊ data[45821]
          8350 ┊     0.20% ┊ github.com_gogo_protobuf_proto.__TextMarshaler_.writeAny
       3326915 ┊    78.95% ┊ ... and 48702 more.
       4214152 ┊   100.00% ┊ Σ [48732 Total Rows]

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
        1660630 ┊     39.41% ┊ table[0]
        1660626 ┊     39.41% ┊   ⤷ elem[0]
          37413 ┊      0.89% ┊       ⤷ github.com_gogo_protobuf_proto.typeMarshaler
          27430 ┊      0.65% ┊       ⤷ github.com_gogo_protobuf_proto.typeUnmarshaler
          24511 ┊      0.58% ┊       ⤷ runtime.initMetrics
          24490 ┊      0.58% ┊       ⤷ reflect.StructOf
          17247 ┊      0.41% ┊       ⤷ time.Time.appendFormat
          15750 ┊      0.37% ┊       ⤷ reflect.Value.call
          13192 ┊      0.31% ┊       ⤷ log.formatHeader
          13118 ┊      0.31% ┊       ⤷ github.com_gogo_protobuf_proto.__unmarshalInfo_.computeUnmarshalInfo
          13024 ┊      0.31% ┊       ⤷ github.com_gogo_protobuf_proto.__TextMarshaler_.writeStruct
          12149 ┊      0.29% ┊       ⤷ time.nextStdChunk
          11206 ┊      0.27% ┊       ⤷ internal_fmtsort.compare
          10532 ┊      0.25% ┊       ⤷ github.com_gogo_protobuf_proto.fieldDefault
           8350 ┊      0.20% ┊       ⤷ github.com_gogo_protobuf_proto.__TextMarshaler_.writeAny
           8087 ┊      0.19% ┊       ⤷ github.com_gogo_protobuf_proto.makeMapMarshaler
           8049 ┊      0.19% ┊       ⤷ github.com_gogo_protobuf_proto.__marshalInfo_.appendMessageSet
           7959 ┊      0.19% ┊       ⤷ github.com_gogo_protobuf_proto.__Properties_.Parse
           7733 ┊      0.18% ┊       ⤷ github.com_gogo_protobuf_proto.getPropertiesLocked
           7528 ┊      0.18% ┊       ⤷ chainmaker.org_chainmaker_pb_go_v2_vm.__BatchKey_.Unmarshal
           7249 ┊      0.17% ┊       ⤷ runtime.schedtrace
           7110 ┊      0.17% ┊       ⤷ github.com_gogo_protobuf_proto.__unmarshalInfo_.unmarshal
           6907 ┊      0.16% ┊       ⤷ reflect.callMethod
           6751 ┊      0.16% ┊       ⤷ github.com_gogo_protobuf_proto.__marshalInfo_.computeMarshalInfo
           6480 ┊      0.15% ┊       ⤷ reflect.FuncOf
           6356 ┊      0.15% ┊       ⤷ internal_bisect.New
           6327 ┊      0.15% ┊       ⤷ github.com_gogo_protobuf_proto.__marshalInfo_.marshal
           6147 ┊      0.15% ┊       ⤷ runtime.traceback2
           5957 ┊      0.14% ┊       ⤷ time.Time.GoString
           5854 ┊      0.14% ┊       ⤷ reflect.haveIdenticalUnderlyingType
        1399622 ┊     33.21% ┊ [46052 Unreachable Items]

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
 1399432 ┊ 33.21% ┊ 46046 potential false-positive data segments

```

## 5. Provenance / reproducibility
- Tool versions recorded in each JSON artifact.
- All commands read-only; input WASM not modified.
- Per-function opcode counts derived by parsing `wasm-objdump -d` (WABT disassembly text), not by reimplementing a WASM parser.

## 6. Dynamic profile (Task 3/5)

- Status: **SKIPPED** — --mode static (no dynamic run requested)

## 7. Native Go benchmark proxy (NOT in-WASM)

- Status: **UNSUPPORTED** — benchmark log not found: None

## 8. Not supported (explicit)

- Function-level dynamic CPU hotspots: needs perf + Wasmer jitdump/perfmap (see docs/WASMER_PROFILING_FEASIBILITY.md). Marked UNSUPPORTED, not estimated.
- Host API call counts and reuse-path acquire timings (T4/T5): not emitted by the current read-only harness.

