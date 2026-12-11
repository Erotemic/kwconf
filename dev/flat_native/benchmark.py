#!/usr/bin/env python3
"""Cold and warm KWConf flat-parser comparison with fail-closed native identity.

The production-style example is unchanged. Each cold sample is one parse in
one new interpreter. Warm full-lifecycle and recognition-only timings are
separate. Argparse's prebuilt-parser timing includes value conversion and is
not directly equivalent to the raw token-plan-only microbenchmark.
"""
from __future__ import annotations

# Worker dispatch must precede importing argparse, json, etc. in the parent.
import os
import sys
import time


def worker(mode, root, native, phase, loops):
    sys.path.insert(0, root)
    if native != '-':
        sys.path.insert(0, native)
    os.environ['KWCONF_EXPERIMENTAL_FLAT'] = mode if mode not in ('argparse', 'canonical') else 'off'
    os.environ.pop('_ARGCOMPLETE', None)
    if phase == 'extension-import':
        assert '_kwconf_flat' not in sys.modules
        start = time.perf_counter_ns()
        import _kwconf_flat as module
        elapsed = time.perf_counter_ns() - start
        result = {'elapsed_ns': elapsed, 'implementation': module.IMPLEMENTATION,
                  'python_abi': module.PYTHON_ABI, 'module_file': module.__file__}
    else:
        # Same example source and common imports on all paths; no argparse
        # import before the measured first invocation except in argparse mode.
        import runpy
        example = runpy.run_path(root + '/examples/09_argparse_comparison.py')
        argv = example['SAMPLE_ARGV']
        parse = example['parse_argparse' if mode == 'argparse' else 'parse_kwconf']
        if phase == 'cold':
            start = time.perf_counter_ns()
            parsed = parse(argv)
            elapsed = time.perf_counter_ns() - start
            result = {'elapsed_ns': elapsed, 'result': parsed}
        elif phase == 'warm':
            parsed = parse(argv)
            start = time.perf_counter_ns()
            for _ in range(loops):
                parsed = parse(argv)
            elapsed = time.perf_counter_ns() - start
            result = {'elapsed_ns': elapsed, 'ns_per_parse': elapsed / loops, 'result': parsed}
        elif phase == 'components':
            if mode == 'argparse':
                parser = example['_get_argparse_parser']()
                start = time.perf_counter_ns()
                for _ in range(loops):
                    parser.parse_args(argv)
                result = {'prebuilt_parse_ns': (time.perf_counter_ns() - start) / loops}
            elif mode == 'canonical':
                config = example['_get_kwconf_config']()()
                parser = config.argparse()
                start = time.perf_counter_ns()
                for _ in range(loops):
                    parser.parse_args(argv)
                result = {'prebuilt_parse_ns': (time.perf_counter_ns() - start) / loops}
            else:
                from kwconf import _flat_experiment as flat
                config = example['_get_kwconf_config']()()
                options, clusters = flat.compile_schema(config)
                tokens = tuple(argv)
                scanner = flat.scan_python if mode == 'python' else flat._extension(mode).scan
                plan = scanner(options, tokens, clusters)
                assert plan is not None
                start = time.perf_counter_ns()
                for _ in range(loops):
                    flat.compile_schema(config)
                compile_ns = (time.perf_counter_ns() - start) / loops
                start = time.perf_counter_ns()
                for _ in range(loops):
                    scanner(options, tokens, clusters)
                scan_ns = (time.perf_counter_ns() - start) / loops
                # No schema cache is installed by this experiment. This
                # separate microbenchmark measures what explicit reuse of the
                # already compiled schema could achieve.
                start = time.perf_counter_ns()
                for _ in range(loops):
                    assert flat.coerce_plan(config, scanner(options, tokens, clusters)) is not None
                precompiled_ns = (time.perf_counter_ns() - start) / loops
                # Includes schema construction, recognition and coercion,
                # excludes ordinary Config load/reset/assignment.
                start = time.perf_counter_ns()
                for _ in range(loops):
                    assert flat.try_parse(config, argv, mode) is not None
                plan_ns = (time.perf_counter_ns() - start) / loops
                result = {'compile_schema_ns': compile_ns, 'scan_ns': scan_ns,
                          'plan_and_coerce_ns': plan_ns, 'precompiled_plan_and_coerce_ns': precompiled_ns, 'assignments': len(plan)}
        else:
            raise ValueError(phase)
        if mode not in ('argparse', 'canonical'):
            from kwconf import _flat_experiment as flat
            expected_hits = {'cold': 1, 'warm': loops + 1, 'components': loops}[phase]
            assert flat.HITS == expected_hits, (flat.HITS, expected_hits)
            assert flat.MISSES == 0, flat.MISSES
            assert 'argparse' not in sys.modules, 'fast path loaded argparse'
            result.update(hits=flat.HITS, misses=flat.MISSES)
            if mode != 'python':
                module = flat._extension(mode)
                result.update(implementation=module.IMPLEMENTATION,
                              python_abi=module.PYTHON_ABI, module_file=module.__file__)
        result['argparse_loaded'] = 'argparse' in sys.modules
    import json
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__' and sys.argv[1:2] == ['--worker']:
    _, mode, root, native, phase, loops = sys.argv[1:]
    worker(mode, root, native, phase, int(loops))
    raise SystemExit(0)

import argparse
import hashlib
import json
from pathlib import Path
import platform
import random
import statistics
import subprocess

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve()
NATIVE = {'c': 'c', 'rust': 'rust-nostd', 'rust-std': 'rust-std'}


def summary(samples):
    median = statistics.median(samples)
    return {'median': median, 'mad': statistics.median(abs(v - median) for v in samples),
            'min': min(samples), 'max': max(samples), 'samples': samples}


def parse_variants(specs, require_audit):
    variants = {'argparse': None, 'canonical': None, 'python': None}
    builds = {}
    for spec in specs:
        mode, sep, directory = spec.partition('=')
        if not sep or mode not in NATIVE or mode in variants:
            raise ValueError(f'invalid or duplicate variant {spec!r}')
        path = Path(directory).resolve()
        record = json.loads((path / 'build.json').read_text())
        binary = path / '_kwconf_flat.abi3.so'
        if record['implementation'] != NATIVE[mode] or record['python_abi'] != 'cp310-abi3':
            raise ValueError(f'build identity mismatch for {mode}')
        if hashlib.sha256(binary.read_bytes()).hexdigest() != record['footprint']['binary_sha256']:
            raise ValueError(f'binary differs from build report for {mode}')
        source = HERE.parent / ('scan.c' if mode == 'c' else 'rust/src/lib.rs')
        if hashlib.sha256(source.read_bytes()).hexdigest() != record['source_sha256']:
            raise ValueError(f'{mode} was built from different scanner source')
        if require_audit and record.get('abi3audit') != 'passed':
            raise ValueError(f'{mode} has not passed abi3audit')
        if mode == 'rust' and record.get('minimal_runtime_check') != 'passed':
            raise ValueError('missing no_std validation')
        variants[mode] = path
        builds[mode] = record
    if 'rust' in builds and 'rust-std' in builds:
        for field in ('source_sha256', 'cargo_lock_sha256'):
            if builds['rust'][field] != builds['rust-std'][field]:
                raise ValueError(f'Rust controls differ in {field}')
    return variants, builds


def call(mode, native, phase, loops):
    command = [sys.executable, '-I', '-S', '-B', str(HERE), '--worker', mode, str(ROOT),
               str(native) if native else '-', phase, str(loops)]
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    env.pop('PYTHONHOME', None)
    start = time.perf_counter_ns()
    proc = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True, timeout=120)
    wall = time.perf_counter_ns() - start
    if proc.returncode:
        raise RuntimeError(f'{mode}/{phase} failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}')
    record = json.loads(proc.stdout)
    if native:
        assert record['implementation'] == NATIVE[mode]
        assert record['python_abi'] == 'cp310-abi3'
        assert Path(record['module_file']).resolve() == native / '_kwconf_flat.abi3.so'
    record['process_wall_ns'] = wall
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', action='append', default=[], help='c=DIR, rust=DIR, rust-std=DIR')
    parser.add_argument('--trials', type=int, default=21)
    parser.add_argument('--warm-trials', type=int, default=5)
    parser.add_argument('--loops', type=int, default=1000)
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--require-audit', action='store_true')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if min(args.trials, args.warm_trials, args.loops) <= 0:
        parser.error('trial and loop counts must be positive')
    variants, builds = parse_variants(args.variant, args.require_audit)
    rng = random.Random(args.seed)
    records = {mode: {'cold': [], 'warm': [], 'components': [], 'extension-import': []} for mode in variants}
    orders = []
    expected = None
    for i in range(args.trials):
        order = list(variants)
        rng.shuffle(order)
        orders.append(order)
        for mode in order:
            rec = call(mode, variants[mode], 'cold', 1)
            if expected is None:
                expected = rec['result']
            elif rec['result'] != expected:
                raise ValueError(f'output mismatch for {mode}')
            records[mode]['cold'].append(rec)
    for _ in range(args.warm_trials):
        order = list(variants)
        rng.shuffle(order)
        for mode in order:
            rec = call(mode, variants[mode], 'warm', args.loops)
            if rec['result'] != expected:
                raise ValueError(f'warm output mismatch for {mode}')
            records[mode]['warm'].append(rec)
            records[mode]['components'].append(call(mode, variants[mode], 'components', args.loops))
    for _ in range(args.trials):
        order = list(builds)
        rng.shuffle(order)
        for mode in order:
            records[mode]['extension-import'].append(call(mode, variants[mode], 'extension-import', 1))
    aggregate = {}
    for mode, phases in records.items():
        result = {}
        for phase, entries in phases.items():
            if entries:
                result[phase] = {key: summary([r[key] for r in entries])
                                 for key in entries[0] if key.endswith('_ns') or key == 'ns_per_parse'}
        aggregate[mode] = result
    report = {'schema_version': 1, 'python': sys.version, 'executable': sys.executable,
              'platform': platform.platform(), 'machine': platform.machine(),
              'trials': args.trials, 'warm_trials': args.warm_trials, 'loops': args.loops,
              'seed': args.seed, 'cold_no_site': True, 'cold_parses_per_process': 1,
              'cold_order': orders, 'output_parity': True, 'result': expected,
              'builds': builds, 'records': records, 'summary': aggregate,
              'sources': {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in [ROOT / 'kwconf/_config_cold.py', ROOT / 'kwconf/_flat_experiment.py',
                                    ROOT / 'examples/09_argparse_comparison.py', HERE]}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(f'{"implementation":<15} {"cold parse ms":>15} {"process ms":>12} {"warm us":>12} {"scan us":>12} {"load us":>12}')
    for mode, rec in aggregate.items():
        cold = rec['cold']['elapsed_ns']['median'] / 1e6
        wall = rec['cold']['process_wall_ns']['median'] / 1e6
        warm = rec['warm']['ns_per_parse']['median'] / 1e3
        scan = rec['components'].get('scan_ns', {}).get('median')
        load = rec.get('extension-import', {}).get('elapsed_ns', {}).get('median')
        print(f'{mode:<15} {cold:15.3f} {wall:12.3f} {warm:12.3f} '
              f'{"-" if scan is None else f"{scan / 1e3:.3f}":>12} '
              f'{"-" if load is None else f"{load / 1e3:.3f}":>12}')
    print(args.output)


if __name__ == '__main__':
    main()
