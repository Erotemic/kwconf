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

The initial accepted subset is flat, exact scalar Value metadata with builtin
str/int/float/bool/complex conversion; ordinary ASCII long names/aliases,
single-letter short aliases, exact registered fuzzy spellings, separated values,
inline values, bare positive/negative flags/counters and complete all-bare
short clusters. Primitive choices and ordinary required-value provenance are
supported. Schema metadata is checked from the actual instance every time;
no class cache means changes to defaults or aliases cannot silently reuse
stale schema data.

Delegate positional fields, nested configs, variable arity and optional bare
values, groups/mutex, custom parsers/metadata/parser hooks, special options,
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

## Build and run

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
python dev/flat_native/benchmark.py --variant "rust=$run/rust" \
    --variant "rust-std=$run/rust-std" --variant "c=$run/c" \
    --require-audit --trials 31 --warm-trials 7 --loops 2000 \
    --output "$run/results.json"
```

Each subprocess checks the actual loaded module, exact binary hash/build
source, implementation marker, ABI marker, output parity, successful native
hits and zero fallback for the sample. The report separates first parse,
whole process, full warm lifecycle, direct import, schema compilation,
recognition and conversion with/without precompiled schema. Each cold sample
is one fresh interpreter with site initialization disabled and common example
imports before the internal timer. Whole-process time includes the benchmark
worker's common overhead. No warmed first parse is mislabeled as cold.

`argparse` full-lifecycle measurements construct a parser each time, like
`examples/09_argparse_comparison.py`; separate prebuilt-parser measurements
provide the appropriate warm comparison. Precompiled experimental plan and
coercion excludes schema build, config reset, validation, merge and post-init.
It is a microbenchmark, not a claim of full lifecycle superiority.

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

## Next gate

First establish Rust size/import and end-to-end latency relative to the C,
std-Rust and Python controls. If the scanner is not a clear benefit for one
shot CLIs, don't load it merely to claim a native implementation. The next
substantial opportunity is schema construction: move stable metadata into a
cheap immutable plan with explicit invalidation, or fuse recognition with
safe builtin coercion while retaining Python's exact semantics. Do not add
Clap/completion/router/config-file parsing or an allocator until measured
workloads justify it. Preserve ABI3, canonical fallback, default-factory and
provenance semantics. Consider a shared recognition contract with kwconf-rs
later, without forcing the standalone crate's dependencies into Python.
