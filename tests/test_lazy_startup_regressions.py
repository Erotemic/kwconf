"""Lazy initialization must change startup cost, not program semantics."""

import ast
import inspect
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

import kwconf

REPO_DPATH = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('typing_first', [False, True])
def test_fresh_process_coercion_and_typing_metadata(typing_first):
    # pytest and its plugins import typing before tests run. Only a fresh
    # process can exercise the formerly broken cold-import ordering.
    code = r"""
import sys
import warnings

if sys.argv[1] == 'typing-first':
    import typing
else:
    assert 'typing' not in sys.modules

import kwconf

class Demo(kwconf.Config):
    payload: object = None

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter('always')
    cfg = Demo.cli(argv=['--payload=123'], autocomplete=False)
assert type(cfg.payload) is str and cfg.payload == '123', repr(cfg.payload)
assert any('auto parser cannot build' in str(w.message) for w in caught)

import typing
from kwconf.coerce import auto, coerce, element_annotation

class AnyDemo(kwconf.Config):
    payload: typing.Any = None

assert type(AnyDemo.cli(argv=['--payload=123'], autocomplete=False).payload) is int
assert type(auto('123')) is int
assert type(auto('123', typing.Any)) is int
assert type(auto('123', None)) is int
assert element_annotation(typing.List) is typing.Any
assert element_annotation(list) is typing.Any
assert element_annotation(tuple[int, str]) is typing.Any
with warnings.catch_warnings():
    warnings.simplefilter('ignore')
    assert type(auto('123', object)) is str
    assert coerce('1,2', list[object], spec='csv') == ['1', '2']
assert coerce('1,2', list[typing.Any], spec='csv') == [1, 2]

# The public generic return annotation and overload metadata must be real
# typing objects, irrespective of which library imported typing first.
from kwconf.config import _ConfigT
assert _ConfigT is typing.get_type_hints(kwconf.Config.cli)['return']
assert _ConfigT is typing.get_type_hints(kwconf.Config.load)['return']
assert _ConfigT is typing.get_type_hints(kwconf.Config.parse_args)['return']
assert _ConfigT.__bound__ == typing.ForwardRef('Config')
assert typing.get_type_hints(kwconf.Value)['default'] is typing.Any
if hasattr(typing, 'get_overloads'):  # Python 3.11+
    assert len(typing.get_overloads(kwconf.Value)) == 2
"""
    subprocess.run(
        [
            sys.executable,
            '-S',
            '-c',
            code,
            'typing-first' if typing_first else 'kwconf-first',
        ],
        cwd=REPO_DPATH,
        check=True,
    )


@pytest.mark.parametrize('load_subconfig_first', [False, True])
def test_dynamic_default_not_mistaken_for_subconfig(load_subconfig_first):
    # Test the actual type check in a fresh process with the optional nested
    # stack both absent and present. A Mock synthesizes arbitrary attributes.
    code = r"""
import sys
from unittest.mock import Mock
import kwconf

if sys.argv[1] == 'nested-first':
    kwconf.SubConfig
else:
    assert 'kwconf.subconfig' not in sys.modules

payload = Mock(name='payload')

class Demo(kwconf.Config):
    value = kwconf.Value(payload)

cfg = Demo()
assert not cfg._has_subconfigs
assert not payload.mock_calls, payload.mock_calls
assert isinstance(cfg.value, Mock)
assert cfg.value._mock_name == 'payload', repr(cfg.value)
cfg.load(argv=False)
assert not cfg._has_subconfigs
assert cfg.value._mock_name == 'payload', repr(cfg.value)
if sys.argv[1] != 'nested-first':
    assert 'kwconf.subconfig' not in sys.modules
"""
    subprocess.run(
        [
            sys.executable,
            '-S',
            '-c',
            code,
            'nested-first' if load_subconfig_first else 'flat-first',
        ],
        cwd=REPO_DPATH,
        check=True,
    )


def test_marker_is_never_probed_and_nested_configs_still_work():
    class Payload:
        def __getattr__(self, name):
            if name == '_kwconf_is_subconfig':
                raise AssertionError('kwconf probed a user object')
            raise AttributeError(name)

    class Child(kwconf.Config):
        count: int = 1

    class Parent(kwconf.Config):
        payload = kwconf.Value(Payload())
        fake = kwconf.Value(Mock(name='fake'))
        child = kwconf.SubConfig(Child)

    cfg = Parent()
    assert isinstance(cfg.payload, Payload)
    assert set(cfg._subconfig_meta) == {'child'}
    child = cfg.child
    assert isinstance(child, Child)
    assert child.count == 1
    child.count = 2
    cfg.load(argv=False)
    reloaded_child = cfg.child
    assert isinstance(reloaded_child, Child)
    assert reloaded_child.count == 1
    assert isinstance(cfg.payload, Payload)
    assert cfg.fake._mock_name == 'fake'
    assert set(cfg._subconfig_meta) == {'child'}


def test_lazy_public_stub_covers_runtime_exports():
    """Do not let the PEP 562 export table and its static stub drift apart."""
    stub = REPO_DPATH / 'kwconf' / '__init__.pyi'
    tree = ast.parse(stub.read_text(encoding='utf-8'))
    exports = {
        alias.asname
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname == alias.name
    }
    assert set(kwconf.__all__) <= exports
    stub_all = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == '__all__'
            for target in node.targets
        )
    )
    assert stub_all == kwconf.__all__


def test_public_cold_method_declarations_match_runtime_parameters():
    """Keep static-only declarations synchronized with the real signatures."""
    source = REPO_DPATH / 'kwconf' / 'config.py'
    tree = ast.parse(source.read_text(encoding='utf-8'))
    config_class = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == 'Config'
    )
    declarations = [
        method
        for branch in config_class.body
        if isinstance(branch, ast.If)
        and isinstance(branch.test, ast.Name)
        and branch.test.id == 'TYPE_CHECKING'
        for method in branch.body
        if isinstance(method, ast.FunctionDef)
    ]
    assert declarations
    # Resolve the unbound cold function rather than invoking the property
    # or binding the classmethod to Config.
    from kwconf import _config_cold

    for declaration in declarations:
        real = getattr(_config_cold, declaration.name)
        parameters = list(inspect.signature(real).parameters.values())
        expected_names = [arg.arg for arg in declaration.args.args]
        assert not declaration.args.posonlyargs
        assert not declaration.args.kwonlyargs
        assert declaration.args.vararg is None
        assert declaration.args.kwarg is None
        assert [p.name for p in parameters] == expected_names
        assert all(
            p.kind == inspect.Parameter.POSITIONAL_OR_KEYWORD
            for p in parameters
        )
        expected_defaults = [
            ast.literal_eval(node) for node in declaration.args.defaults
        ]
        actual_defaults = [
            p.default
            for p in parameters
            if p.default is not inspect.Parameter.empty
        ]
        assert expected_defaults == actual_defaults, declaration.name


def test_lazy_help_properties_support_subclass_overrides():
    """Help-property typing must not compromise laziness or dispatch."""
    code = r"""
import sys
import kwconf

class Base(kwconf.Config):
    __description__ = 'Base description'
    __epilog__ = 'Base epilog'
    __prog__ = 'base'
    count: int = 1

class Custom(Base):
    @property
    def _description(self) -> str:
        return f'{super()._description} (custom)'

    @property
    def _epilog(self) -> str | None:
        return None

    @property
    def _prog(self) -> str:
        return f'{super()._prog}-custom'

base = Base()
custom = Custom()
for name in ('_description', '_epilog', '_prog', 'namespace'):
    assert isinstance(getattr(kwconf.Config, name), property)
assert 'kwconf._config_cold' not in sys.modules
assert list(base) == list(custom) == ['count']

base_parser = base.argparse()
assert base_parser.description == 'Base description'
assert base_parser.epilog == 'Base epilog'
assert base_parser.prog == 'base'

custom_parser = custom.argparse()
assert custom_parser.description == 'Base description (custom)'
assert custom_parser.epilog is None
assert custom_parser.prog == 'base-custom'
assert 'Base description (custom)' in custom_parser.format_help()
assert 'Base epilog' not in custom_parser.format_help()
assert custom.namespace.count == 1
assert 'kwconf._config_cold' in sys.modules
"""
    subprocess.run(
        [sys.executable, '-S', '-c', code],
        cwd=REPO_DPATH,
        check=True,
    )


def test_first_flat_parse_keeps_unrelated_cold_methods_unloaded():
    code = r"""
from __future__ import annotations
import os
import sys
os.environ['KWCONF_EXPERIMENTAL_FLAT'] = 'python'
os.environ.pop('_ARGCOMPLETE', None)
import kwconf
class Demo(kwconf.Config):
    x: int = 1
    enabled = kwconf.Flag(False)
config = Demo.cli(argv=['--x=3', '--enabled'], autocomplete=False)
assert config.x == 3 and config.enabled is True
assert 'kwconf._config_load' in sys.modules
assert 'kwconf._config_cold' not in sys.modules
assert 'kwconf.util.util_text' not in sys.modules
assert 'argparse' not in sys.modules
assert 'typing' in sys.modules  # real runtime metadata remains supported
import typing
from kwconf.config import _ConfigT
assert typing.get_type_hints(Demo.load)['return'] is _ConfigT
if hasattr(typing, 'get_overloads'):
    assert len(typing.get_overloads(kwconf.Value)) == 2
from kwconf import _config_cold, _config_load
assert _config_cold.load is _config_load.load
assert _config_cold._read_argv is _config_load._read_argv
assert config.argparse().parse_args(['--x=4']).x == 4
"""
    subprocess.run(
        [sys.executable, '-S', '-c', code], cwd=REPO_DPATH, check=True
    )


def test_argparse_style_config_entry_points_keep_cold_helpers_unloaded():
    code = r"""
import os
import sys
os.environ['KWCONF_EXPERIMENTAL_FLAT'] = 'python'
os.environ.pop('_ARGCOMPLETE', None)
import kwconf
class Demo(kwconf.Config):
    x: int = 1
assert Demo.ENTRY_POINT(['--x=3']).x == 3
assert 'argparse' not in sys.modules
assert 'kwconf._config_cold' not in sys.modules
"""
    for entry_point in ('parse_args', 'parse_known_args'):
        subprocess.run(
            [
                sys.executable,
                '-S',
                '-c',
                code.replace('ENTRY_POINT', entry_point),
            ],
            cwd=REPO_DPATH,
            check=True,
        )
