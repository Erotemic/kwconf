# One-shot CLI startup, round 3

The comparison starts at Python process launch and stops when the public parse
call returns. The main controls are stdlib argparse, canonical KWConf, and the
flat implementation at commit `0032e22`. All ranked observations used normal
site initialization, interleaved randomized order, and equivalent bytecode
preparation. Profiles ran separately. The flat implementation remains opt-in.

## Retained changes

- Flat recognition admits implicit builtin inference for unannotated fields
  and `typing.Any`. `Value.coerce` still performs conversion. Explicit
  `parser='auto'` still uses the replaceable registry and takes the canonical
  route. The option map describes the current instance and the recognizer
  finishes token recognition before conversion. Parser descriptors, unusual
  settings, percent-formatted help, and unsupported argv delegate before any
  write to config state. The existing loader performs validation, assignment,
  required-field checks, provenance, and post-initialization for both parsers.
- An ordinary flat `Config.cli()` with stock construction hooks and absent
  data and default overrides already owns its initial live values. Its load
  uses that state, so a default factory runs once even when argv delegates.
  Explicit loads, nested configs, and classes with custom construction or
  reset hooks retain the existing reset lifecycle. Mutable concrete defaults
  still have independent class, instance baseline, and live values.
- `Config.parse_args` and `Config.parse_known_args` are ordinary class methods
  that dispatch through the existing collision-safe CLI route. Neither needs
  to realize the cold serialization or code generation module. Automatic
  completion loads argcomplete when the shell asks for it. Explicit completion
  requests still check the dependency and receive the realized parser.
- The C control uses Stable ABI refcount functions instead of header macros.
  A binary compiled with CPython 3.13 headers previously crashed at CPython
  3.11 shutdown after returning borrowed `None` on a miss. The running
  interpreter now supplies the ownership operations. The Rust scanners and
  protocol are unchanged.

## Import and construction audit

- `kwconf.config` realizes the bound `_ConfigT` and `ConfigData` and uses
  `typing.cast` in a few methods. `kwconf.value` creates its `_T` and registers
  the two overloads on the public `Value` function. These are genuine runtime
  objects. The tests use the real TypeVar and overload registry in both import
  orders. Postponed annotations already defer expression evaluation where
  possible. Moving the public overloads to a stub or registering them on a
  subsequent library access would leave `typing.get_overloads(Value)`
  incomplete. A callable proxy would change public function introspection.
- `kwconf.annotations` resolves builtin names and recognized annotation shapes
  without requiring a new typing import. `util_misc`, `_config_load` and the
  experimental plan record get annotation names from a typing module already
  initialized by the API. Their postponed annotations can still be evaluated
  with normal globals. The implicit `Any` eligibility check needs the real
  singleton. The registry in `coerce.py` needs real `Any` for default arguments
  and runtime candidate selection, and loads on demand when implicit inference
  is used. The help, code generation, YAML, and nested configuration layers
  remain feature-driven.
- Config and Value module self time includes bytecode loading. The Config class
  body and the lazy descriptors took only a fraction of that self time in a
  separate module execution profile. Moving individual descriptors or import
  statements would leave the typing and mapping dependencies in place.
  `collections.abc.Mapping`, the metaclass, and the public class and function
  identities are part of the existing API.
- The complete first parse is a much smaller opportunity than API realization.
  Schema compilation observes mutable instance metadata. Moving it into Rust
  with the existing protocol would still inspect and allocate Python objects
  and pay for a native import. Moving type definitions or overload setup into
  native code would also need to preserve the same Python metadata and
  introspection. The current evidence favors the Python recognizer. The native
  versions remain experimental controls.

## Measurements

Linux `aivm-2404`, Core i9-11900K, CPython 3.13.2. The no-dependency runs
used a venv created with `python -m venv --without-pip` and an empty
site-packages directory. All rows used fresh processes, one public parse, and
verified output types and backend execution. Host load changed substantially
across reports, so compare within randomized rounds.

The pure-Python repeat below used seed 731, 101 trials per row, and CPU
affinity 1, 3, 6, 9, 10. Values in the median columns are median ± MAD in ms.
Each paired delta is the median of the differences within rounds. Wins are
out of 101.

| CLI | argparse | Canonical before → after | Flat Python before → after | Flat paired vs argparse | Flat paired vs before |
| --- | ---: | ---: | ---: | ---: | ---: |
| Three options | 24.351 ± 1.572 | 41.857 ± 2.183 → 42.889 ± 2.913 | 23.391 ± 1.463 → 23.485 ± 1.474 | −1.135, 68 wins | +0.318, 47 wins |
| 24 options | 31.391 ± 6.272 | 53.751 ± 8.167 → 52.153 ± 8.415 | 28.694 ± 5.234 → 29.686 ± 4.592 | −1.623, 66 wins | +0.514, 48 wins |
| Untyped sync | 34.831 ± 10.717 | 61.179 ± 15.189 → 61.598 ± 16.762 | 61.620 ± 14.379 → 34.846 ± 7.518 | −1.260, 60 wins | −24.443, 99 wins |

The seed 331 run included all three native builds. On the 24-option workload,
argparse was 28.005 ± 4.717 ms, canonical KWConf was 48.111 ± 7.753 ms, and
the Python recognizer was 26.562 ± 3.918 ms. The Python recognizer won 78/101
rounds versus argparse (−1.669 ms paired) and 59/101 versus the baseline Python
recognizer (−0.400 ms paired). CPU affinity was a single vCPU in this run.
Its untyped sync improvement was −18.211 ms paired with 101/101 wins against
the baseline experimental Python mode. The old build made one expected
canonical delegation in every sync trial.

| 24-option scanner | Median ± MAD (ms) | Paired vs Python (ms) | Wins vs Python |
| --- | ---: | ---: | ---: |
| Rust no_std | 26.587 ± 4.788 | +0.510 | 39/101 |
| Rust std | 26.631 ± 4.568 | +0.458 | 41/101 |
| C | 26.282 ± 4.155 | +0.090 | 48/101 |

The already-eligible typed workloads show a modest paired advantage over
argparse and no reliable improvement over the previous flat revision. The
12 ms target remains open. The large sync improvement against the previous
revision comes from covering more schemas. Its advantage over argparse is
small on this host.

With argcomplete 3.8.0 and rich-argparse 1.8.0 installed in a separate clean
venv, canonical KWConf improved from 59.878 ± 3.803 ms to 46.123 ± 3.426 ms on
the three-option CLI (−13.508 ms paired, 101/101 wins) and from
66.501 ± 6.386 ms to 51.594 ± 5.933 ms on the 24-option CLI (−15.527 ms paired,
96/101 wins). The previous run imported argcomplete even without a shell
request. The new run still imported rich-argparse for the canonical parser.

The flat `parse_args` comparison measured −0.515 ms paired for three options
and −0.159 ms for 24 options, with 56/101 wins in each case. The separate
trace showed `_config_cold` disappearing before the return boundary. Keep this
entry-point move for the simpler dependency and real method definition.
Keep initial state reuse for single factory invocation and ownership.
The timed data gives limited resolution for either change individually.

## Remaining cost and rejected prototype

The repeat's 24-option Python diagnostic traced 14.062 ms to package import,
8.053 ms from package import to the public API (including 3.644 ms cumulative
for typing), 0.201 ms for class declaration, and 0.779 ms for the first parse.
Config module self time was 1.885 ms. Interpreter launch and API realization
offer more room than token scanning. A future split for declarations that never
access `Value` could isolate its overload registration, but the existing
`Value` workloads need that registration during API realization. A change in
runtime typing metadata or portability would need its own API decision.

A temporary canonical prototype on `0032e22` replaced `ParseResult`'s frozen
dataclass with a `NamedTuple`. It saved 11.606 ms paired on the 24-option CLI
(49/51 wins) in a separate clean run. It also changed construction and
introspection contracts, including `dataclasses.fields` and
`dataclasses.replace`, so the repository retains the frozen dataclass.
Preserving the dataclass while deferring it would require a different boundary
between the public result API and Config's internal merge, with consideration
for the standalone `argparse_ext.py` contract. Rich formatter loading is a
separate canonical cost with public formatter behavior to preserve.

## Qualification

- The default suite passed on CPython 3.10.20 (602 passed, 7 skipped),
  3.14.3 (603 passed, 6 skipped), and 3.15.0a7 (603 passed, 6 skipped).
  The 3.14 suite also passed with the flat Python recognizer selected globally.
  The local 3.15 alpha uses packaging 25.0, source-built coverage, and
  pure-Python PyYAML for the suite. NumPy's published wheel used a module slot
  unknown to that alpha and was omitted from that disposable environment.
- Flake8, Ruff lint and format, and ty and Pyrefly at both the 3.10 and
  3.15 target versions passed. Tests exercise real overload and type hint
  introspection, colored help, the real argcomplete shell protocol, canonical
  error behavior, mutable defaults, callbacks, and provenance.
- The C binary was 14,832 bytes, Rust no_std was 9,192 bytes with zero
  `DT_NEEDED` entries, and Rust std was 280,336 bytes. All passed strict
  ABI3 audit for the CPython 3.10 stable ABI. The same binaries passed
  debug-allocator smoke and differential tests on CPython 3.10.20, 3.11.15,
  3.12.3, 3.13.2, 3.14.3, and 3.15.0a7. The raw build reports capture source,
  toolchain, binary hashes, and linked-library evidence.

## Reproduction on toothbrush

Use the clean interpreter that corresponds to the benchmark machine. These
commands assume the C probe was rebuilt after the reference ownership fix.
Reuse previously qualified Rust binaries if their hashes match the source and
the build reports accompany them.

```bash
run=$(mktemp -d "$HOME/kwconf-cold-start.XXXXXX")
mkdir "$run/before"
git archive 0032e22 kwconf | tar -x -C "$run/before"
uv run --no-project --python 3.13.13 python -m venv --without-pip "$run/clean"
py="$run/clean/bin/python"
"$py" -m site

# Use a separate interpreter with abi3audit available for builds.
audit_py=/path/to/build-env/bin/python
for impl in c rust rust-std; do
    "$audit_py" dev/flat_native/build_probe.py --implementation "$impl" \
        --output-dir "$run/$impl" --audit \
        --python "$(uv python find 3.10)" --python "$(uv python find 3.11)" \
        --python "$(uv python find 3.12)" --python "$py" \
        --python "$(uv python find 3.14)" --python "$(uv python find 3.15)"
done

"$py" dev/flat_native/cold_start.py --baseline "$run/before" \
    --workload tiny --workload prepare24 --workload sync \
    --baseline-delegates sync --trials 101 --seed 331 --profile-imports \
    --variant "rust=$run/rust" --variant "rust-std=$run/rust-std" \
    --variant "c=$run/c" --require-audit \
    --output "$run/cold-start.json"

"$py" dev/flat_native/cold_start.py --baseline "$run/before" \
    --api parse_args --trials 101 --seed 332 --profile-imports \
    --output "$run/parse-args.json"
```

For a separate optional-dependency comparison, create another clean venv and
install `argcomplete==3.8.0` and `rich-argparse==1.8.0` into it with `uv pip`.
Call the same harness with `--baseline`, `--trials 101`, `--seed 333`, and
`--profile-imports` using that interpreter. Pin to an idle CPU if appropriate
for the host. The report records the affinity and all ranked samples.

To reproduce the Python-only repeat, use the first measurement command with
seed 731 and omit the three native variants and their audit flag. The raw
reports, native build manifests, and temporary prototype patch from this
session are bundled locally under
`dev/benchmarks/_results/cold-start-campaign.tar.gz`.
