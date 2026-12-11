# Flat native recognizer: round 1

This experiment is based on Python KWConf `a555b19`, not the historical
`rust-backend` branch (`3b9acbb`) or the standalone `kwconf-rs` workspace
(`47f4461`). It is opt-in, developer-only, and does not install a native
extension, modify package dependencies, or alter generated CI. The old Rust
branch remains a historical reference. Keep the current Python loader as the
semantic authority.

## Why this is different

The old parser was already stripped, ABI3 and panic-abort. It used high-level
PyO3, Rust strings/vectors/hash tables, a larger feature surface, and paid
roughly 424 us to load the extension in the historical September journal.
The standalone kwconf-rs library uses clap_builder and, by default,
serde/TOML/derive. That is appropriate for typed Rust applications, but is
not the right dependency graph for a tiny Python startup accelerator.

Instead, the new scanner accepts a Python-owned exact dictionary of option
spellings to `(canonical_field, opcode)` pairs, an immutable tuple of argv
strings, and a boolean controlling short clusters. It returns an ordered list
of `(descriptor, raw_value_or_None)` pairs or None to delegate. Both the Rust
and independent C reference call the CPython Stable ABI directly. No Rust
heap, handwritten Python object layouts, high-level PyO3, or borrowed pointer to
mutable dictionary storage is needed. Python performs Value.coerce, choice
checks, state assignment, provenance, validation, and post-init. Native code
never calls a user coercer or changes config state. A miss is not a parse error;
the canonical path owns the user-facing diagnostics.

The Rust probe has the same pinned, narrowly scoped upstream FFI preparation
used by ProgIter's measured M10c experiment. The exact upstream and patched
source hashes are recorded; only unused thread attachment wrappers are removed.
Cargo's committed lock pins the graph. `rust` is no_std with a rejecting Rust
allocator and a fatal internal panic handler. `rust-std` builds the identical
recognizer with std linked and otherwise the same release profile, for a
controlled runtime-size comparison. Neither is a production-qualified KWConf
binary yet. The fatal handler/allocator tripwire and unsafe C API boundary
need independent review before adoption. Conventional CPython 3.10+ only;
initial build harness is Linux-only. The compiler and build scripts may use std.

## Supported subset and delegation

Opt in with `KWCONF_EXPERIMENTAL_FLAT=python`, `c`, `rust-std`, or `rust`.
Unset or `off` uses the unmodified canonical parser route. The experimental
module is imported only at the `_read_argv` boundary. The same existing merge
code handles successful results from both routes. The explicit native modes
require a correctly identified extension when an eligible schema is tried;
there is no silent native-to-Python substitution. Unsupported inputs still
fall back to canonical argparse.

The accepted subset is flat, exact scalar Value metadata with builtin
str/int/float/bool/complex conversion or implicit inference for unannotated
fields and `Any`; ordinary ASCII long names/aliases,
single-letter short aliases, exact registered fuzzy spellings, separated values,
inline values, bare positive/negative flags/counters and complete all-bare
short clusters. Primitive choices and ordinary required-value provenance are
supported. Schema metadata is checked from the actual instance every time;
no class cache means changes to defaults or aliases cannot silently reuse
stale schema data.

Delegate positional fields, nested configs, variable arity and optional bare
values, groups/mutex, explicit registry parsers, custom parser settings,
percent-formatted help, special options,
completion requests, unrecognized spellings, abbreviations, mixed spellings
not registered literally, separate dash-leading values, attached short values,
explicit flag/counter values, surrogates and malformed argv. The native
scanner supports Unicode values but not unpaired surrogate code points;
canonical fallback preserves the original Python behavior. Builtin-only
conversion may be retried by argparse on a choice/coercion miss, but arbitrary
user callbacks are not replayed. `autocomplete='auto'` is bypassed only when
no argcomplete request is active. Explicit completion stays canonical.

This is a deliberately conservative first slice, not a claim of complete
argparse equivalence or an invitation to enable the backend by default.

## Historical round 1 build and measurement (retained for reproducibility)

Requires Python, Cargo/rustc, a C compiler, binutils, pytest, and abi3audit.
The source-lock dependency preparation is exact and isolated from the Cargo
cache. The first build may fetch crates. Use `--offline` when they are cached.

```bash
run="$HOME/kwconf-benchmarks/$(hostname)-$(python -c 'import platform; print(platform.python_version())')/flat-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$run"
for backend in rust c rust-std; do
    python dev/flat_native/build_probe.py --implementation "$backend" \
        --output-dir "$run/$backend" --audit || break
done
```

Add `--python "$(uv python find 3.10)"` and the other conventional CPython
versions to the build command to smoke-test the same binary on each minor.
The build report stores actual SHA-256s and the verified interpreters.

```bash
for backend in rust c rust-std; do
    PYTHONPATH="$run/$backend:$PWD${PYTHONPATH:+:$PYTHONPATH}" \
        KWCONF_TEST_FLAT_NATIVE="$backend" PYTHONMALLOC=debug \
        python -m pytest -q -o addopts='' tests/test_flat_experiment.py \
        || break
done
python dev/flat_native/cold_start.py --variant "rust=$run/rust" \
    --variant "rust-std=$run/rust-std" --variant "c=$run/c" \
    --require-audit --trials 51 --profile-imports \
    --output "$run/cold-start.json"
```

## Primary metric: one-shot CLI latency

The sole optimization objective is elapsed wall-clock time from launching
Python to the first return from the public parsing API. Every observation runs
an actual direct CLI script in a separate process, with ordinary site startup
by default. Schema declaration, construction, imports, native extension loading,
parsing, and configuration initialization/validation are all charged. The
child records the monotonic timestamp immediately upon return, before converting
the result to a dict, emitting JSON, validating backend identity, or shutting
down. The parent uses the same system-wide clock. There is no warmed parser,
repeated parse, or amortization. The benchmark does not flush filesystem caches;
this measures a fresh process, not a cold disk. Bytecode reads are allowed and
writes disabled to avoid altering the checkout during the comparison.

Two workloads: a three-option CLI and the exact parser definitions and sample
argv from `examples/09_argparse_comparison.py`. Every round randomizes the
implementation order. Results must be equivalent; every experimental invocation
must hit exactly once with no fallback and no argparse import. Native binary
identity, source hash and ABI audit checks are retained. The report includes raw
samples, median/MAD, per-round differences and win counts versus argparse and
experimental Python. The optional importtime traces come from separate fresh
processes and distinguish imports before and after the parse-return marker;
those traced timings do not enter the comparison. Use `--no-site` only as a
separate diagnostic, not the primary measurement.

The older `benchmark.py` is retained for historical diagnostic reproducibility,
not as a decision metric. Its first-parse timer excludes helper imports, and its
whole-process measurement includes reporting and exit. Repeated-parse results
are not relevant to this campaign.

## Local evidence (CPython 3.13.5, Linux container)

Final controlled run: 21 cold trials, 5 warm trials, 1000 loops. Medians:

| Path | First parse ms | Process ms | Warm build+parse us |
| --- | ---: | ---: | ---: |
| argparse | 4.194 | 28.232 | 267.179 |
| canonical KWConf | 13.834 | 39.776 | 530.726 |
| experimental Python | 2.736 | 27.100 | 141.114 |
| experimental C | 2.768 | 26.681 | 132.706 |

The stripped C binary is 14,624 bytes (4,083 DEFLATE bytes); median isolated
import is 136 us. Raw scan 0.620 us vs Python 3.012 us; precompiled plan plus
coercion 3.609 us vs Python 6.014 us; prebuilt argparse parse 33.005 us.
Instance schema compilation takes about 46 us. Removing argparse from the
success path is the dominant cold win. C does not establish that a native
binary improves cold latency relative to the Python experimental recognizer;
measure Rust before drawing that conclusion. Whole-process differences in
this container are small/noisy. The old September benchmark is not a direct
cross-revision comparison.

Local C build and smoke passed, differential tests passed, default full
suite and opt-in C test suite passed. The local environment lacks Rust/Cargo,
abi3audit and Ruff. Rust compilation, strict independent ABI3 audit and
same-binary cross-minor tests must run on the developer machine. No native
release work has been started.

## Current gate: cold startup only

The only ranking metric is launch to return from the first public parsing API.
The earlier benchmark.py and the table above are retained as historical
experiment evidence, not an optimization target. Do not run repeated-parse
or precompiled-schema microbenchmarks to choose the next implementation.

Round 1 on toothbrush established a 9,160-byte no_std Rust scanner, with no
DT_NEEDED entries and a passing strict ABI3 audit. The historical internal
first-parse medians were argparse 3.672 ms, experimental Python 2.672 ms,
no_std Rust 2.768 ms, std Rust 2.790 ms, and C 2.728 ms. Those timings
exclude some helper initialization; they are not launch-to-parse times.
No clear native cold-start advantage over Python has been established.

Round 2 leaves the native scanner and protocol unchanged. It moves load and
_read_argv into _config_load.py, leaving their docstrings and canonical merge
logic intact. Successful flat parsing no longer needs _config_cold or its
text helpers. Deferred builtin annotation names use a direct lookup with
class/module/builtin precedence; other expressions and custom builtins retain
the original evaluator. Immutable defaults avoid redundant copy helper calls,
while mutable baselines, factory invocations, provenance and validation keep
their existing behavior. Runtime typing metadata remains real: eliminating
its import altogether would require a separate API/contract decision, not a
fake TypeVar or an import-order-dependent overload registration workaround.

These are conservative first-use changes, not a demonstrated speedup on
hardware. The native source and binary protocol are unchanged. The Python
backend and the same qualified Rust/C binaries can be compared before/after.


## Round 2: matched before/after cold measurement

Before applying round 2, save an independent snapshot of the round 1 package
(including any uncommitted overlay changes). The `--baseline` argument points
at a directory containing `kwconf/`. The harness copies both packages to a
temporary directory and precompiles their bytecode identically by default.
It does not pre-import either package in a measured child, warm the parser,
or change the source checkout. For a separate source-only diagnostic use
`--bytecode source`; `--bytecode existing` retains each checkout's cache
state and is unsuitable for comparing unequal cache histories.

```bash
run="$HOME/kwconf-benchmarks/toothbrush-3.13.13/flat-20261210-201546"
before=$(mktemp -d "$run/before-round2.XXXXXX")
cp -a kwconf "$before/"
# Apply the round 2 overlay here.
python dev/flat_native/cold_start.py \
    --baseline "$before" \
    --variant "rust=$run/rust" \
    --variant "rust-std=$run/rust-std" \
    --variant "c=$run/c" \
    --require-audit --trials 51 --profile-imports \
    --output "$run/round2-cold-start.json"
```

The `before-*` rows are the same direct CLI program using the previous
package. Only the package revision changes; native variants load the same
hash-checked ABI3 library. The reports store raw paired samples, both source
identities, scripts, parity checks, and paired differences from argparse
and the previous revision. The additional diagnostic process for each row
records package import, lazy API realization, schema declaration, and first
parse phases and a separate import trace. These instrumented runs never
contribute to the ranking. Site initialization is enabled by default.

## Round 3

The [cold-start engineering journal](../journals/cold-start.md) records the
typing audit, construction invariants, native qualification, matched trials,
and exact reproduction commands. The harness uses `Config.cli()` with its
public defaults. It also supports `--api parse_args` and the optional `sync`
workload with implicit inference. When comparing against the older typed-only
experiment, `--baseline-delegates sync` verifies one expected canonical
delegation and checks that the child left the native scanner unloaded.
