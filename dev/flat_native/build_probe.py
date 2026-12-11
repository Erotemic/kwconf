#!/usr/bin/env python3
"""Build an isolated Linux CPython 3.10 stable-ABI scanner probe.

Never installs the binary in kwconf or changes the old Rust branch. The C
control and both Rust variants expose the same private recognition protocol.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import sysconfig

from ffi_prepare import prepare
from footprint import describe, describe_link_map, check_minimal_runtime

HERE = Path(__file__).resolve().parent
IMPLEMENTATIONS = {'c': 'c', 'rust-std': 'rust-std', 'rust': 'rust-nostd'}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def environment():
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('PYO3_', 'CARGO_PROFILE_', 'KWCONF_'))
           and k not in {'CARGO_BUILD_TARGET', 'CARGO_ENCODED_RUSTFLAGS',
                         'RUSTFLAGS', 'UNSAFE_PYO3_SKIP_VERSION_CHECK',
                         'PYTHONPATH', 'PYTHONHOME', 'PYTHONOPTIMIZE'}
           and not (k.startswith('CARGO_TARGET_') and k.endswith('_RUSTFLAGS'))}
    env['PYO3_PYTHON'] = sys.executable
    return env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--implementation', required=True, choices=IMPLEMENTATIONS)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--python', action='append', default=[],
                        help='also run the identical binary in this conventional CPython (repeatable)')
    parser.add_argument('--audit', action='store_true', help='require strict abi3audit before reporting success')
    args = parser.parse_args()
    if not sys.platform.startswith('linux'):
        parser.error('initial experiment is Linux only')
    if sys.implementation.name != 'cpython' or sysconfig.get_config_var('Py_GIL_DISABLED'):
        parser.error('requires conventional CPython')
    tools = ('cc', 'strip', 'readelf') if args.implementation == 'c' else ('cargo', 'rustc', 'readelf')
    for tool in tools:
        if not shutil.which(tool):
            parser.error(f'missing tool: {tool}')
    out = args.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=False)
    binary = out / '_kwconf_flat.abi3.so'
    env = environment()
    report = {'implementation': IMPLEMENTATIONS[args.implementation],
              'python_abi': 'cp310-abi3', 'protocol': 1,
              'python': sys.version, 'executable': sys.executable}
    if args.implementation == 'c':
        source = HERE / 'scan.c'
        cmd = [*shlex.split(os.environ.get('CC', 'cc')), '-O3', '-Wall', '-Wextra',
               '-DPy_LIMITED_API=0x030A0000', '-shared', '-fPIC',
               '-I' + sysconfig.get_path('include'), str(source), '-o', str(binary)]
        subprocess.run(cmd, env=env, check=True)
        subprocess.run(['strip', '--strip-unneeded', str(binary)], check=True)
        report.update(source_sha256=sha(source), command=cmd)
    else:
        crate = out / 'crate'
        shutil.copytree(HERE / 'rust', crate, ignore=shutil.ignore_patterns('target', 'vendor'))
        lock = crate / 'Cargo.lock'
        lock_hash = sha(lock)
        expected = json.loads((crate / 'ffi-source-lock.json').read_text())
        ffi = prepare(crate, env, args.offline, expected=expected, resolver_dir=out / 'resolver')
        rustc = subprocess.check_output(['rustc', '-Vv'], env=env, text=True)
        host = next(line.split(': ', 1)[1] for line in rustc.splitlines() if line.startswith('host: '))
        target = out / 'target'
        link_map = out / 'link-map.txt'
        cmd = ['cargo', 'rustc', '--locked', '--release', '--target', host, '--target-dir', str(target)]
        if args.offline:
            cmd.append('--offline')
        if args.implementation == 'rust-std':
            cmd.extend(['--features', 'std-runtime'])
        cmd.extend(['--', '-C', f'link-arg=-Wl,-Map={link_map}'])
        subprocess.run(cmd, cwd=crate, env=env, check=True)
        if sha(lock) != lock_hash:
            raise RuntimeError('locked dependency graph changed')
        shutil.copy2(target / host / 'release/lib_kwconf_flat.so', binary)
        report.update(source_sha256=sha(crate / 'src/lib.rs'),
                      cargo_lock_sha256=lock_hash, rustc=rustc, command=cmd,
                      ffi_source=ffi, link_map=describe_link_map(link_map))
    report['footprint'] = describe(binary)
    if args.implementation == 'rust':
        check_minimal_runtime(report['footprint'], report['link_map'])
        report['minimal_runtime_check'] = 'passed'
    code = r'''
import sys
assert sys.implementation.name == 'cpython'
assert 't' not in getattr(sys, 'abiflags', '')
assert sys.version_info >= (3, 10)
sys.path.insert(0, sys.argv[1])
import _kwconf_flat as m
assert m.PROTOCOL == 1 and m.PYTHON_ABI == 'cp310-abi3'
assert m.IMPLEMENTATION == sys.argv[2]
options = {'--name': ('name', 0), '-v': ('verbose', 3)}
assert m.scan(options, ('--name=é', '-vv'), True) == [
    (('name', 0), 'é'), (('verbose', 3), None), (('verbose', 3), None)]
assert m.scan(options, ('--unknown',), True) is None
assert m.scan(options, ('--name',), True) is None
assert m.scan(options, ('--name=\udcff',), True) is None
print(sys.version.split()[0])
'''
    smoke_env = dict(env, PYTHONMALLOC='debug')
    verified = []
    for executable in dict.fromkeys([sys.executable, *args.python]):
        version = subprocess.check_output([executable, '-S', '-B', '-c', code,
                                           str(out), report['implementation']],
                                          env=smoke_env, text=True, timeout=30).strip()
        if sha(binary) != report['footprint']['binary_sha256']:
            raise RuntimeError('native artifact changed during cross-version verification')
        verified.append({'executable': executable, 'version': version,
                         'binary_sha256': sha(binary)})
    report['verified_interpreters'] = verified
    report['smoke'] = 'passed'
    if args.audit:
        subprocess.run([sys.executable, '-m', 'abi3audit', '--strict',
                        '--assume-minimum-abi3', '3.10', str(binary)], check=True)
        report['abi3audit'] = 'passed'
    else:
        report['abi3audit'] = 'not-run'
    (out / 'build.json').write_text(json.dumps(report, indent=2) + '\n')
    print(report['implementation'], report['footprint']['binary_bytes'], 'bytes:', binary)


if __name__ == '__main__':
    main()
