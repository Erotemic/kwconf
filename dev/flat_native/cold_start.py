#!/usr/bin/env python3
"""Rank complete one-shot CLI starts, not parser throughput.

Each observation is a directly executed CLI script in a new interpreter.
The parent starts its clock before launching Python. The script records the
same monotonic clock immediately after the public parsing API returns. All
JSON output, result checks, and interpreter shutdown happen AFTER that marker.
"""

from __future__ import annotations

import argparse
import ast
import compileall
import hashlib
import json
import os
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from benchmark import NATIVE, ROOT, parse_variants, summary

EXAMPLE = ROOT / 'examples/09_argparse_comparison.py'

TINY_ARGPARSE = """def _get_argparse_parser():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', required=True)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('-v', '--verbose', action='count', default=0)
    return parser
"""
TINY_KWCONF = """def _get_kwconf_config():
    import kwconf
    class PrepareConfig(kwconf.Config):
        input: str = kwconf.Value(None, required=True)
        workers: int = 4
        verbose: int = kwconf.Value(0, isflag='counter', short_alias='v')
    return PrepareConfig
"""


SYNC_ARGPARSE = """def _get_argparse_parser():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', default='./data')
    parser.add_argument('--dest', default='./backup')
    parser.add_argument('--limit', type=int, default=None)
    parser.add_argument('--mode', choices=['copy', 'link'], default='copy')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('-v', '--verbose', action='count', default=0)
    return parser
"""
SYNC_KWCONF = """def _get_kwconf_config():
    import kwconf
    class SyncConfig(kwconf.Config):
        source = kwconf.Value('./data', help='Source directory')
        dest = './backup'
        limit = None
        mode = kwconf.Value('copy', choices=['copy', 'link'])
        dry_run = kwconf.Flag(False)
        verbose = kwconf.Value(0, isflag='counter', short_alias='v')
    return SyncConfig
"""


def fixtures():
    # Extract the actual parser definitions from the existing example WITHOUT
    # importing its runpy/JSON/typing/timing wrapper into the measured process.
    source = EXAMPLE.read_text(encoding='utf8')
    tree = ast.parse(source)
    functions = {
        node.name: ast.get_source_segment(source, node)
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
    }
    (assignment,) = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(t, ast.Name) and t.id == 'SAMPLE_ARGV'
            for t in node.targets
        )
    ]
    return {
        'tiny': (
            TINY_ARGPARSE,
            TINY_KWCONF,
            ['--input', 'images', '--workers', '8', '-v'],
        ),
        'prepare24': (
            functions['_get_argparse_parser'],
            functions['_get_kwconf_config'],
            ast.literal_eval(assignment.value),
        ),
        'sync': (
            SYNC_ARGPARSE,
            SYNC_KWCONF,
            [
                '--source=./images',
                '--limit=128',
                '--mode=link',
                '--dry-run',
                '-vv',
            ],
        ),
    }


PARSE_MARKER = 'KWCONF_COLD_PARSE_RETURNED'


def script_source(
    argparse_source, kwconf_source, mode, *, profile=False, api='cli'
):
    definition = argparse_source if mode == 'argparse' else kwconf_source
    # No benchmark imports beyond the built-in time module until after parse.
    # Use real sys.argv via each library's ordinary public CLI entry point.
    if mode == 'argparse':
        constructor = '_get_argparse_parser()'
        parse_call = 'parse_args()'
        package_import = '    import argparse'
        api_names = []
    else:
        constructor = '_get_kwconf_config()'
        parse_call = f'{api}()'
        package_import = '    import kwconf'
        # Only realize API attributes the fixture actually references. These
        # diagnostic markers are outside the ranked trials; no second parse.
        attributes = {
            node.attr
            for node in ast.walk(ast.parse(definition))
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == 'kwconf'
        }
        api_names = [
            name for name in ('Config', 'Value', 'Flag') if name in attributes
        ]
    if profile:
        marker = (
            package_import
            + '\n    phase_marks["package_import"] = perf_counter_ns()'
        )
        marker += ''.join(f'\n    kwconf.{name}' for name in api_names)
        marker += '\n    phase_marks["api_ready"] = perf_counter_ns()'
        if definition.count(package_import) != 1:
            raise ValueError('cannot instrument the fixture import boundary')
        definition = definition.replace(package_import, marker, 1)
        parse = (
            f'schema = {constructor}\n'
            'phase_marks["declaration_ready"] = perf_counter_ns()\n'
            f'parsed = schema.{parse_call}'
        )
        preamble = 'phase_marks = {}\n'
    else:
        parse = f'parsed = {constructor}.{parse_call}'
        preamble = ''
    after = 'vars(parsed)' if mode == 'argparse' else 'parsed.to_dict()'
    return (
        'from __future__ import annotations\n'
        'from time import perf_counter_ns\n\n'
        + preamble
        + definition
        + '\n\n'
        + parse
        + '\nparsed_ns = perf_counter_ns()\n'
        + '\n# Everything below is outside the measured interval.\n'
        + 'import sys\n'
        + f'if sys._xoptions.get("importtime"):\n    print({PARSE_MARKER!r}, file=sys.stderr, flush=True)\n'
        + f'values = {after}\n'
        + 'record = dict(parsed_ns=parsed_ns, values=values,\n'
        + '              argparse_loaded="argparse" in sys.modules)\n'
        + ('record["phase_marks_ns"] = phase_marks\n' if profile else '')
        + 'package = sys.modules.get("kwconf")\n'
        + 'record["package_file"] = getattr(package, "__file__", None)\n'
        + 'flat = sys.modules.get("kwconf._flat_experiment")\n'
        + 'record["hits"] = getattr(flat, "HITS", 0)\n'
        + 'record["misses"] = getattr(flat, "MISSES", 0)\n'
        + 'native = sys.modules.get("_kwconf_flat")\n'
        + 'record["implementation"] = getattr(native, "IMPLEMENTATION", None)\n'
        + 'record["python_abi"] = getattr(native, "PYTHON_ABI", None)\n'
        + 'record["native_file"] = getattr(native, "__file__", None)\n'
        + 'import json\nprint(json.dumps(record, sort_keys=True))\n'
    )


def environment(mode):
    env = dict(os.environ)
    for key in list(env):
        if key.startswith('KWCONF_DEBUG') or key in (
            'PYTHONPATH',
            'PYTHONHOME',
            'PYTHONSAFEPATH',
            'PYTHONPROFILEIMPORTTIME',
            'PYTHONSTARTUP',
            'PYTHONINSPECT',
            'PYTHONMALLOC',
            'PYTHONTRACEMALLOC',
            'PYTHONPYCACHEPREFIX',
            '_ARGCOMPLETE',
        ):
            env.pop(key, None)
    env['KWCONF_EXPERIMENTAL_FLAT'] = (
        'off' if mode in ('argparse', 'canonical') else mode
    )
    return env


def stage(
    root,
    workload,
    fixture,
    mode,
    native,
    *,
    package=None,
    label=None,
    api='cli',
):
    # Every mode has the same script-directory search layout. Symlink the
    # exact checkout (and, where requested, the verified binary) so no mode
    # silently imports an installed KWConf or pays an additional PYTHONPATH.
    directory = root / workload / (label or mode)
    directory.mkdir(parents=True)
    (directory / 'kwconf').symlink_to(
        package or ROOT / 'kwconf', target_is_directory=True
    )
    if native is not None:
        (directory / '_kwconf_flat.abi3.so').symlink_to(
            native / '_kwconf_flat.abi3.so'
        )
    path = directory / 'cli.py'
    path.write_text(script_source(*fixture[:2], mode, api=api), encoding='utf8')
    return path


def validate(record, mode, native, *, package=None, delegate=False):
    if mode == 'argparse':
        if not record['argparse_loaded'] or record['package_file'] is not None:
            raise ValueError('argparse control imported the wrong backend')
    else:
        if (
            not record['package_file']
            or Path(record['package_file']).resolve()
            != (package or ROOT / 'kwconf') / '__init__.py'
        ):
            raise ValueError('CLI did not import the requested KWConf checkout')
        if mode == 'canonical':
            if (
                not record['argparse_loaded']
                or record['hits']
                or record['misses']
            ):
                raise ValueError('canonical control did not use argparse')
        elif delegate:
            if (
                not record['argparse_loaded']
                or record['hits']
                or record['misses'] != 1
            ):
                raise ValueError(f'{mode} did not delegate once: {record}')
        elif (
            record['hits'] != 1
            or record['misses'] != 0
            or record['argparse_loaded']
        ):
            raise ValueError(
                f'{mode} fell back or performed multiple parses: {record}'
            )
    if native is not None and not delegate:
        if (
            record['implementation'] != NATIVE[mode]
            or record['python_abi'] != 'cp310-abi3'
            or not record['native_file']
            or Path(record['native_file']).resolve()
            != native / '_kwconf_flat.abi3.so'
        ):
            raise ValueError(f'{mode} loaded the wrong extension')
    elif record['native_file'] is not None:
        raise ValueError(f'{mode} unexpectedly loaded an extension')


def launch(
    path,
    argv,
    mode,
    native,
    *,
    no_site=False,
    profile=False,
    package=None,
    delegate=False,
):
    command = [sys.executable, '-B']
    if no_site:
        command += ['-S']
    if profile:
        command += ['-X', 'importtime']
        path = path.with_name('cli-profile.py')
    command += [str(path), *argv]
    env = environment(mode)
    # CPython >=3.10 uses a system-wide perf_counter on our Linux target.
    # Parent and child use the same interpreter and monotonic clock. Do not
    # substitute process CPU time or subtract an unrelated empty baseline.
    start = time.perf_counter_ns()
    proc = subprocess.run(
        command,
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding='utf8',
        timeout=60,
    )
    end = time.perf_counter_ns()
    if proc.returncode:
        raise RuntimeError(f'{mode} failed: {proc.stdout}\n{proc.stderr}')
    record = json.loads(proc.stdout)
    if not start <= record['parsed_ns'] <= end:
        raise RuntimeError('parent/child monotonic clock mismatch')
    validate(record, mode, native, package=package, delegate=delegate)
    record['launch_to_parse_ns'] = record['parsed_ns'] - start
    # Import traces are separate fresh-process diagnostics, not timings used
    # for ranking. The marker separates parser imports from report imports.
    if profile:
        before, marker, after = proc.stderr.partition(PARSE_MARKER + '\n')
        if not marker:
            raise RuntimeError('missing import profile marker')
        record['importtime_before_parse_return'] = before
        record['importtime_after_parse_return'] = after
        marks = record['phase_marks_ns']
        boundaries = [
            start,
            marks['package_import'],
            marks['api_ready'],
            marks['declaration_ready'],
            record['parsed_ns'],
        ]
        if boundaries != sorted(boundaries):
            raise RuntimeError('diagnostic phase timestamps are out of order')
        record['phase_durations_ns'] = dict(
            zip(
                (
                    'launch_to_package_import',
                    'api_realization',
                    'declaration',
                    'first_parse',
                ),
                (b - a for a, b in zip(boundaries, boundaries[1:])),
            )
        )
    elif proc.stderr:
        raise RuntimeError(f'{mode} emitted unexpected stderr: {proc.stderr}')
    return record


def package_hashes(package):
    return {
        str(Path('kwconf') / p.relative_to(package)): hashlib.sha256(
            p.read_bytes()
        ).hexdigest()
        for p in sorted(package.rglob('*.py'))
    }


def prepare_package(source, destination, bytecode):
    """Give both revisions identical, explicit bytecode-cache treatment."""
    if not (source / '__init__.py').is_file():
        raise ValueError(f'not a KWConf package: {source}')
    if bytecode == 'existing':
        return source.resolve()
    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.so', '*.pyd'),
    )
    if bytecode == 'compiled':
        previous_prefix = sys.pycache_prefix
        try:
            sys.pycache_prefix = None
            if not compileall.compile_dir(destination, quiet=1, force=True):
                raise RuntimeError(
                    f'bytecode compilation failed: {destination}'
                )
        finally:
            sys.pycache_prefix = previous_prefix
    return destination.resolve()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--variant',
        action='append',
        default=[],
        help='rust=DIR, rust-std=DIR, c=DIR',
    )
    parser.add_argument('--require-audit', action='store_true')
    parser.add_argument(
        '--baseline',
        type=Path,
        help='previous checkout containing kwconf/; compare the same backend and binary',
    )
    parser.add_argument(
        '--bytecode',
        choices=['compiled', 'source', 'existing'],
        default='compiled',
        help='cache policy before timing; compiled (default) prepares both snapshots equally',
    )
    parser.add_argument('--trials', type=int, default=51)
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--api', choices=['cli', 'parse_args'], default='cli')
    fixture_map = fixtures()
    parser.add_argument('--workload', action='append', choices=fixture_map)
    parser.add_argument(
        '--baseline-delegates',
        action='append',
        default=[],
        choices=fixture_map,
        metavar='WORKLOAD',
        help='require exactly one canonical delegation for baseline experimental runs of this workload',
    )
    parser.add_argument(
        '--no-site',
        action='store_true',
        help='diagnostic only: disable site startup',
    )
    parser.add_argument(
        '--profile-imports',
        action='store_true',
        help='additional untimed import traces',
    )
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != 'linux' or sys.version_info < (3, 10):
        parser.error('this experiment requires Linux and Python >= 3.10')
    if args.trials <= 0:
        parser.error('--trials must be positive')
    variants, builds = parse_variants(args.variant, args.require_audit)
    workloads = args.workload or ['tiny', 'prepare24']
    if len(set(workloads)) != len(workloads):
        parser.error('duplicate workload')
    if args.baseline_delegates and (
        args.baseline is None or set(args.baseline_delegates) - set(workloads)
    ):
        parser.error(
            '--baseline-delegates requires --baseline and a selected workload'
        )
    rng = random.Random(args.seed)
    report = {
        'schema_version': 1,
        'metric': 'launch_to_public_parse_return_ns',
        'python': sys.version,
        'executable': sys.executable,
        'platform': platform.platform(),
        'host': platform.node(),
        'cpu_affinity': sorted(os.sched_getaffinity(0)),
        'baseline_delegates': args.baseline_delegates,
        'clock': time.get_clock_info('perf_counter').implementation,
        'site_enabled': not args.no_site,
        'kwconf_api': args.api,
        'bytecode_writes': False,
        'bytecode_policy': args.bytecode,
        'bytecode_reads': True,
        'bytecode_policy_scope': 'KWConf package only; stdlib/site unchanged',
        'filesystem_cache': 'ordinary OS cache; not flushed',
        'timing_scope': 'parent before subprocess launch to child public parse API return',
        'profile_imports_excluded_from_samples': True,
        'trials': args.trials,
        'seed': args.seed,
        'builds': builds,
        'source_sha256': {
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((ROOT / 'kwconf').rglob('*.py'))
        },
        'workloads': {},
    }
    with tempfile.TemporaryDirectory(prefix='kwconf-one-shot-') as tmp:
        root = Path(tmp)
        current = prepare_package(
            ROOT / 'kwconf', root / 'current' / 'kwconf', args.bytecode
        )
        baseline = None
        if args.baseline is not None:
            source = args.baseline.resolve() / 'kwconf'
            if source == (ROOT / 'kwconf').resolve():
                parser.error('--baseline must be an independent snapshot')
            baseline = prepare_package(
                source, root / 'baseline' / 'kwconf', args.bytecode
            )
            report['baseline'] = {
                'checkout': str(args.baseline.resolve()),
                'source_sha256': package_hashes(baseline),
            }
        cases = {m: (m, n, current) for m, n in variants.items()}
        if baseline is not None:
            cases.update(
                {
                    'before-' + m: (m, n, baseline)
                    for m, n in variants.items()
                    if m != 'argparse'
                }
            )
        for workload in workloads:
            fixture = fixture_map[workload]
            delegates = {
                label
                for label, (mode, _, package) in cases.items()
                if package == baseline
                and mode != 'canonical'
                and workload in args.baseline_delegates
            }
            paths = {
                label: stage(
                    root,
                    workload,
                    fixture,
                    m,
                    n,
                    package=p,
                    label=label,
                    api=args.api,
                )
                for label, (m, n, p) in cases.items()
            }
            records = {label: [] for label in cases}
            orders = []
            expected = None
            for _ in range(args.trials):
                order = list(cases)
                rng.shuffle(order)
                orders.append(order)
                for m in order:
                    mode, native, package = cases[m]
                    rec = launch(
                        paths[m],
                        fixture[2],
                        mode,
                        native,
                        no_site=args.no_site,
                        package=package,
                        delegate=m in delegates,
                    )
                    # Unlike Python equality, JSON preserves bool, int and
                    # float distinctions when checking the reported outputs.
                    encoded = json.dumps(rec['values'], sort_keys=True)
                    if expected is None:
                        expected = encoded
                    elif encoded != expected:
                        raise ValueError(
                            f'{workload}/{m} produced different config: {rec["values"]!r}'
                        )
                    records[m].append(rec)
            result = {
                'argv': fixture[2],
                'scripts': {
                    m: p.read_text(encoding='utf8') for m, p in paths.items()
                },
                'orders': orders,
                'records': records,
                'summary': {},
            }
            base = [r['launch_to_parse_ns'] for r in records['argparse']]
            py = [r['launch_to_parse_ns'] for r in records['python']]
            print(
                f'\n{workload}: launch to first parse, {args.trials} fresh processes per implementation'
            )
            print(
                f'{"implementation":16s} {"median ms":>12s} {"MAD ms":>10s} {"vs argparse ms":>15s} {"vs Python ms":>14s}'
            )
            for m, rows in records.items():
                samples = [r['launch_to_parse_ns'] for r in rows]
                stats = summary(samples)
                stats['paired_delta_argparse_ns'] = summary(
                    [a - b for a, b in zip(samples, base)]
                )
                stats['paired_delta_python_ns'] = summary(
                    [a - b for a, b in zip(samples, py)]
                )
                stats['wins_vs_argparse'] = sum(
                    a < b for a, b in zip(samples, base)
                )
                stats['wins_vs_python'] = sum(
                    a < b for a, b in zip(samples, py)
                )
                before = records.get('before-' + m)
                if before is not None:
                    previous = [r['launch_to_parse_ns'] for r in before]
                    stats['paired_delta_baseline_ns'] = summary(
                        [a - b for a, b in zip(samples, previous)]
                    )
                    stats['wins_vs_baseline'] = sum(
                        a < b for a, b in zip(samples, previous)
                    )
                result['summary'][m] = stats
                print(
                    f'{m:16s} {stats["median"] / 1e6:12.3f} {stats["mad"] / 1e6:10.3f} '
                    f'{stats["paired_delta_argparse_ns"]["median"] / 1e6:15.3f} '
                    f'{stats["paired_delta_python_ns"]["median"] / 1e6:14.3f}'
                )
                if before is not None:
                    print(
                        f'  vs before-{m}: {stats["paired_delta_baseline_ns"]["median"] / 1e6:+.3f} ms '
                        f'({stats["wins_vs_baseline"]}/{args.trials} wins)'
                    )
            if args.profile_imports:
                result['profile_scripts'] = {}
                for label, (mode, _, _) in cases.items():
                    source = script_source(
                        *fixture[:2], mode, profile=True, api=args.api
                    )
                    paths[label].with_name('cli-profile.py').write_text(
                        source, encoding='utf8'
                    )
                    result['profile_scripts'][label] = source
                result['import_profiles'] = {
                    label: launch(
                        paths[label],
                        fixture[2],
                        mode,
                        native,
                        no_site=args.no_site,
                        profile=True,
                        package=package,
                        delegate=label in delegates,
                    )
                    for label, (mode, native, package) in cases.items()
                }
            report['workloads'][workload] = result
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    print(args.output)


if __name__ == '__main__':
    main()
