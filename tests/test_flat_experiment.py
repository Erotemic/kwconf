"""Differential tests for the explicitly selected flat scanner experiment."""
from __future__ import annotations

import itertools
import os
import random
import sys

import pytest

import kwconf
from kwconf import _flat_experiment as flat


class Sample(kwconf.Config):
    name: str = kwconf.Value('base', alias='label', short_alias='n')
    batch_size: int = 4
    float_val: float = 1.5
    mode: str = kwconf.Value('fast', choices=['fast', 'safe'])
    flag = kwconf.Flag(False, short_alias='f')
    verbose: int = kwconf.Value(0, isflag='counter', short_alias='v')


def _modes():
    mode = os.environ.get('KWCONF_TEST_FLAT_NATIVE')
    return ['python'] + ([mode] if mode else [])


@pytest.fixture(params=_modes())
def mode(request, monkeypatch):
    monkeypatch.delenv('_ARGCOMPLETE', raising=False)
    return request.param


def parse(monkeypatch, mode, cls, argv, **kwargs):
    monkeypatch.setenv('KWCONF_EXPERIMENTAL_FLAT', mode)
    config = cls.cli(argv=argv, autocomplete=False, **kwargs)
    return config.to_dict(), config._explicit_argv_keys, config._provided_keys


@pytest.mark.parametrize('argv', [
    [], ['--name', 'hi'], ['--label=hi'], ['-n', 'hello'],
    ['--name=héllo 🌿'], ['--name='], ['--name=--dash'], ['--batch-size=10'],
    ['--batch_size', '12'], ['--batch_size=-7', '--float-val=3.4'],
    ['--mode', 'safe'], ['--flag'], ['--no-flag'], ['--flag', '--no-flag'],
    ['-vvv'], ['-fvf'], ['--verbose', '--no-verbose', '-vv'],
    ['--name=a', '--name=b', '--batch-size=2', '-fv'],
])
def test_supported_parity(mode, monkeypatch, argv):
    expected = parse(monkeypatch, 'off', Sample, argv)
    before = flat.HITS
    actual = parse(monkeypatch, mode, Sample, argv)
    assert actual == expected
    assert flat.HITS == before + 1


@pytest.mark.parametrize('argv', [
    ['--name', '-x'], ['--flag=0'], ['--flag', 'false'], ['-vv=5'],
    ['--batch-size', '-1'], ['-nattached'], ['--nam=abbrev'],
    ['--float_val', '2', '--unknown'], ['--'], ['--name=\udcff'],
])
def test_delegation_plan(mode, argv):
    assert flat.recognize(Sample(), argv, mode) is None


def test_random_supported_and_delegated(mode, monkeypatch):
    rng = random.Random(713)
    fragments = [[], ['--name=a=b'], ['--name', 'é'], ['--label=other'],
                 ['--batch-size=3'], ['--batch_size', '9'], ['--float-val=-2.3'],
                 ['--mode=safe'], ['--flag'], ['--no-flag'], ['-fv'], ['-vv'],
                 ['--flag=false'], ['--verbose=3'], ['--batch-size', '-2']]
    for _ in range(140):
        argv = list(itertools.chain.from_iterable(rng.choices(fragments, k=rng.randrange(7))))
        expected = parse(monkeypatch, 'off', Sample, argv)
        assert parse(monkeypatch, mode, Sample, argv) == expected, argv


def test_defaults_data_required_validation(mode, monkeypatch):
    class Required(kwconf.Config):
        name: str = kwconf.Value(None, required=True)
        count: int = kwconf.Value(1, isflag='counter')
        workers: int = 4

    for argv, kw in [(['--name=hi', '--count'], {'data': {'count': 8}}),
                     (['--count'], {'data': {'name': 'from-data', 'count': 4}}),
                     (['--name=hi'], {'default': {'workers': 9}}),
                     (['--workers=3', '--name=ok'], {'validate': 'error'})]:
        expected = parse(monkeypatch, 'off', Required, argv, **kw)
        before = flat.HITS
        assert parse(monkeypatch, mode, Required, argv, **kw) == expected
        assert flat.HITS == before + 1
    for selected in ('off', mode):
        with pytest.raises(ValueError, match='Required'):
            parse(monkeypatch, selected, Required, [])


def test_custom_parser_not_replayed(mode, monkeypatch):
    calls = []
    def custom(text):
        calls.append(text)
        return text.upper()
    class Custom(kwconf.Config):
        name = kwconf.Value(None, parser=custom)
        workers: int = 1
    before = flat.MISSES
    assert parse(monkeypatch, mode, Custom, ['--name=hi'])[0]['name'] == 'HI'
    assert calls == ['hi']
    assert flat.MISSES == before + 1


def test_fallback_diagnostics(mode, monkeypatch, capsys):
    for argv in [['--help'], ['--mode=invalid'], ['--name'], ['--unknown']]:
        messages = []
        for selected in ('off', mode):
            with pytest.raises(SystemExit) as ex:
                parse(monkeypatch, selected, Sample, argv)
            captured = capsys.readouterr()
            messages.append((ex.value.code, captured.out, captured.err))
        assert messages[0] == messages[1]


def test_fallback_features(mode, monkeypatch):
    class Positional(kwconf.Config):
        name: str = kwconf.Value(None, position=1)
    assert flat.compile_schema(Positional()) is None
    assert parse(monkeypatch, mode, Positional, ['file'])[0]['name'] == 'file'
    class Optional(kwconf.Config):
        name: str = kwconf.Value('x', bare='bare')
    assert flat.compile_schema(Optional()) is None
    assert parse(monkeypatch, mode, Optional, ['--name'])[0]['name'] == 'bare'
    class NoClusters(Sample):
        __short_alias_clusters__ = False
    assert flat.recognize(NoClusters(), ['-vv'], mode) is None
    class Override(Sample):
        def _argparse(self, **kwargs):
            return super()._argparse(**kwargs)
    assert flat.compile_schema(Override()) is None
    assert flat.recognize(Sample(), ['--name=foo', '--bogus'], mode) is None
    # Canonical parse-known handles unknown options; no partial native mutation.
    expected = parse(monkeypatch, 'off', Sample, ['--name=foo', '--bogus'], strict=False)
    assert parse(monkeypatch, mode, Sample, ['--name=foo', '--bogus'], strict=False) == expected


def test_no_import_on_default(monkeypatch):
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    code = '''
import sys
sys.path.insert(0, sys.argv[1])
import kwconf
class C(kwconf.Config):
    x: int = 1
assert C.cli(argv=['--x=2'], autocomplete=False).x == 2
assert 'kwconf._flat_experiment' not in sys.modules
assert '_kwconf_flat' not in sys.modules
'''
    env = dict(os.environ, KWCONF_EXPERIMENTAL_FLAT='off')
    subprocess.run([sys.executable, '-I', '-S', '-c', code, str(root)], env=env, check=True)


def test_native_protocol(mode):
    if mode == 'python':
        pytest.skip('native probe not requested')
    native = flat._extension(mode)
    options, clusters = flat.compile_schema(Sample())
    tokens = ['--name', '--name=é', '--name=\udcff', '--name=🌿', '--name=', '--name=--x',
              'value', '-', '--', '--flag', '--no-flag', '--flag=3', '-vvv', '-fv',
              '--batch-size=3', '--batch-size', '--unknown', '-q', '-v=3', '']
    rng = random.Random(19)
    for _ in range(1800):
        argv = tuple(rng.choices(tokens, k=rng.randrange(7)))
        assert native.scan(options, argv, clusters) == flat.scan_python(options, argv, clusters), argv
    for bad in [None, [], {'--name': object()}]:
        if type(bad) is dict:
            assert native.scan(bad, ('--name',), True) is None
        else:
            with pytest.raises(TypeError):
                native.scan(bad, (), True)
    assert native.scan(options, (object(),), True) is None
    assert native.scan(options, ('--name', object()), True) is None
    for bad_desc in [(), ('name', 10**100), ('name', -1), ('name', 5), (object(), 0)]:
        assert native.scan({'--name': bad_desc}, ('--name', 'hi'), True) is None
