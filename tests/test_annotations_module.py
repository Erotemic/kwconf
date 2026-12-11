from __future__ import annotations

import typing
from typing import Any

import kwconf as kw
from kwconf import annotations as ann


def test_annotations_helpers_infer_literal_and_optional():
    annotation = typing.Optional[typing.Literal['a', 'b']]
    assert ann.choices_from_annotation(annotation) == ('a', 'b')
    assert ann.runtime_type_from_annotation(annotation) is str
    assert ann.value_matches_annotation('a', annotation)
    assert ann.value_matches_annotation(None, annotation)
    assert not ann.value_matches_annotation('c', annotation)


def test_annotations_helpers_resolve_future_annotations():
    ns: dict[str, Any] = {}
    exec(
        """
from __future__ import annotations
import typing
import kwconf as kw

class C(kw.Config):
    mode: typing.Literal['x', 'y'] = 'x'
""",
        ns,
    )
    C = ns['C']
    assert C.__default__['mode'].type is str
    assert list(C.__default__['mode'].parsekw['choices']) == ['x', 'y']


def test_annotations_helpers_do_not_break_forward_refs():
    namespace: dict[str, Any] = {'kw': kw}
    exec(
        "class C(kw.Config):\n    node: 'NotYetDefined' = None",
        namespace,
    )
    C = namespace['C']

    template = C.__default__['node']
    assert getattr(template, '_annotation', None) in {'NotYetDefined', None}


def test_choices_literal_or_str_union_is_unrestricted():
    """
    ``Literal[...] | str`` admits any string: the CLI must not restrict the
    field to the literal values.
    """
    import typing

    from kwconf import annotations as ann

    assert ann.choices_from_annotation(typing.Literal['a', 'b'] | str) is None

    class C(kw.Config):
        mode: typing.Literal['a', 'b'] | str = 'a'

    cfg = C.cli(argv=['--mode', 'custom'])
    assert cfg['mode'] == 'custom'
    cfg = C.cli(argv=['--mode', 'a'])
    assert cfg['mode'] == 'a'


def test_choices_union_of_literals_combines():
    """A union of Literals exposes every member's values as choices."""
    import typing

    from kwconf import annotations as ann

    annotation = typing.Literal['a'] | typing.Literal['b']
    assert ann.choices_from_annotation(annotation) == ('a', 'b')


def test_pep585_generic_alias_origin_precedes_type_shortcut():
    """Parameterized builtin aliases must normalize before plain-type logic.

    Python 3.10 can report ``isinstance(list[int], type)`` differently than
    newer interpreters.  These assertions describe the cross-version contract
    kwconf needs rather than relying on that implementation detail.
    """
    assert ann._origin(list[int]) is list
    assert ann._args(list[int]) == (int,)
    assert ann.runtime_type_from_annotation(list[int]) is list
    assert ann.value_matches_annotation([1, 2], list[int])
    assert not ann.value_matches_annotation(['1'], list[int])


def test_unannotated_namespace_skips_annotationlib_on_older_python(monkeypatch):
    import builtins
    import sys

    if sys.version_info >= (3, 14):
        return
    original_import = builtins.__import__
    attempted = []

    def guarded_import(name, *args, **kwargs):
        if name == 'annotationlib':
            attempted.append(name)
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', guarded_import)
    assert ann.get_class_namespace_annotations({}) == {}
    assert not attempted


def test_class_namespace_annotations_without_future_import():
    # On Python 3.14 this exercises the compiler's deferred annotation path;
    # on older Python versions it exercises eager class annotations instead.
    namespace: dict[str, Any] = {'kw': kw}
    source = 'class C(kw.Config):\n    count: int = 0\n'
    code = compile(source, '<annotation test>', 'exec', dont_inherit=True)
    exec(code, namespace)
    config = namespace['C'].cli(argv=['--count=12'])
    assert type(config.count) is int
    assert config.count == 12


def test_simple_builtin_annotation_lookup_preserves_scope(monkeypatch):
    import builtins
    import sys
    import types

    module = types.ModuleType('_kwconf_annotation_scope_test')
    monkeypatch.setitem(sys.modules, module.__name__, module)
    namespace = {'__module__': module.__name__}
    assert ann.resolve_annotation('int', namespace) is int
    module.int = str
    assert ann.resolve_annotation('int', namespace) is str
    namespace['int'] = None
    assert ann.resolve_annotation('int', namespace) is None
    del namespace['int']
    del module.int
    module.__builtins__ = {'int': float}
    assert ann.resolve_annotation('int', namespace) is float
    module.__builtins__ = builtins
    assert ann.resolve_annotation('int', namespace) is int

    # Non-name expressions must still use the original resolver; no cached
    # globals may hide a binding changed by an earlier annotation.
    def change():
        module.int = complex
        return str

    module.change = change
    assert ann.resolve_annotations(
        {'a': 'change()', 'b': 'int'}, namespace
    ) == {
        'a': str,
        'b': complex,
    }
