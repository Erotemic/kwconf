"""Qualification of the single-invocation benchmark, not timing assertions."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux probe harness')
def test_direct_cli_cold_start(tmp_path):
    path = tmp_path / 'report.json'
    subprocess.run(
        [
            sys.executable,
            str(ROOT / 'dev/flat_native/cold_start.py'),
            '--trials',
            '1',
            '--no-site',
            '--profile-imports',
            '--output',
            str(path),
        ],
        check=True,
        timeout=120,
    )
    report = json.loads(path.read_text())
    assert report['metric'] == 'launch_to_public_parse_return_ns'
    assert not report['site_enabled']
    assert set(report['workloads']) == {'tiny', 'prepare24'}
    for work in report['workloads'].values():
        assert len(work['orders']) == 1
        assert set(work['orders'][0]) == {'argparse', 'canonical', 'python'}
        for mode, samples in work['records'].items():
            (sample,) = samples
            assert sample['launch_to_parse_ns'] > 0
            assert sample['values'] == work['records']['argparse'][0]['values']
            if mode == 'python':
                assert sample['hits'] == 1
                assert sample['misses'] == 0
                assert not sample['argparse_loaded']
            assert 'importtime_before_parse_return' not in sample
            profile = work['import_profiles'][mode]
            assert 'import time:' in profile['importtime_before_parse_return']
            assert (
                'KWCONF_COLD_PARSE_RETURNED'
                not in profile['importtime_before_parse_return']
            )
            phases = profile['phase_durations_ns']
            assert set(phases) == {
                'launch_to_package_import',
                'api_realization',
                'declaration',
                'first_parse',
            }
            assert all(v >= 0 for v in phases.values())
            assert sum(phases.values()) == profile['launch_to_parse_ns']
            assert 'phase_marks_ns' not in sample


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux probe harness')
def test_baseline_comparison_and_cache_policy(tmp_path):
    import shutil

    baseline = tmp_path / 'before'
    shutil.copytree(
        ROOT / 'kwconf',
        baseline / 'kwconf',
        ignore=shutil.ignore_patterns('__pycache__'),
    )
    path = tmp_path / 'report.json'
    subprocess.run(
        [
            sys.executable,
            str(ROOT / 'dev/flat_native/cold_start.py'),
            '--baseline',
            str(baseline),
            '--trials',
            '1',
            '--no-site',
            '--workload',
            'tiny',
            '--bytecode',
            'compiled',
            '--api',
            'parse_args',
            '--output',
            str(path),
        ],
        check=True,
        timeout=120,
    )
    report = json.loads(path.read_text())
    assert report['bytecode_policy'] == 'compiled'
    assert report['kwconf_api'] == 'parse_args'
    work = report['workloads']['tiny']
    assert set(work['records']) == {
        'argparse',
        'canonical',
        'python',
        'before-canonical',
        'before-python',
    }
    for mode in ('canonical', 'python'):
        assert (
            work['records'][mode][0]['values']
            == work['records']['before-' + mode][0]['values']
        )
        assert 'paired_delta_baseline_ns' in work['summary'][mode]
        assert work['scripts'][mode] == work['scripts']['before-' + mode]
        assert '_get_kwconf_config().parse_args()' in work['scripts'][mode]
    assert not list((baseline / 'kwconf').rglob('*.pyc'))
