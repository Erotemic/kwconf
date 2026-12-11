# mypy: disable-error-code="operator, arg-type, attr-defined, misc, literal-required, import-untyped, assignment, var-annotated, dict-item, list-item, call-arg"
"""
``default_factory`` is deferred: the factory is never invoked at
class-definition time. It is materialized lazily on first read of a class
template's ``.value`` (and cached there), while Config construction and reset
invoke the recipe directly for a fresh runtime value.
"""

import copy
from typing import cast

import kwconf


def test_factory_not_called_at_class_definition():
    calls = []

    def factory():
        calls.append(1)
        return ['fresh']

    class C(kwconf.Config):
        tags: list = kwconf.Value(default_factory=factory)

    # Defining the class must not run the factory.
    assert calls == []
    # Instantiating does (once, for that instance's value).
    C()
    assert len(calls) == 1


def test_per_instance_values_are_not_shared():
    class C(kwconf.Config):
        tags: list = kwconf.Value(default_factory=list)

    a = C()
    b = C()
    a['tags'].append('x')
    assert a['tags'] == ['x']
    assert b['tags'] == []
    assert a['tags'] is not b['tags']


def test_template_value_materializes_lazily_and_caches():
    class C(kwconf.Config):
        tags: list = kwconf.Value(default_factory=list)

    template = C.__default__['tags']
    first = template.value
    assert first == []
    # Cached: same object on repeated template access.
    assert template.value is first


def test_unmaterialized_template_survives_deepcopy():
    # The sentinel must be copy/deepcopy-safe so a not-yet-read factory
    # template still materializes correctly after copying.
    class C(kwconf.Config):
        tags: list = kwconf.Value(default_factory=list)

    template = C.__default__['tags']
    dup = copy.deepcopy(template)
    assert dup.value == []


def test_explicit_value_assignment_overrides_factory():
    from kwconf.value import _Value

    # Inspect the declaration wrapper, not the realized list field.
    v = cast(_Value, kwconf.Value(default_factory=list))
    v.value = [1, 2, 3]
    assert v.value == [1, 2, 3]


def test_factory_field_round_trips_through_cli():
    class C(kwconf.Config):
        tags: list = kwconf.Value(default_factory=list, nargs='+')

    assert C.cli(argv=[])['tags'] == []
    assert C.cli(argv=['--tags', 'a', 'b'])['tags'] == ['a', 'b']


def test_cli_instances_do_not_share_factory_default():
    """
    The argv-defaults merge must store per-instance defaults, not the class
    template's (cached) factory output.
    """
    import kwconf

    class C(kwconf.Config):
        tags: list = kwconf.Value(default_factory=list)

    c1 = C.cli(argv=[])
    c2 = C.cli(argv=[])
    assert c1['tags'] is not c2['tags']
    c1['tags'].append('x')
    assert c2['tags'] == []
    assert C.cli(argv=[])['tags'] == []


def test_cli_instance_mutation_does_not_corrupt_class_default():
    import kwconf

    class D(kwconf.Config):
        # Deliberately shadows the mapping operation with a config field.
        items = kwconf.Value(['a'])  # pyrefly: ignore[bad-override]

    d1 = D.cli(argv=[])
    d1['items'].append('MUT')
    assert D.cli(argv=[])['items'] == ['a']
    assert D.__default__['items'].value == ['a']


def test_noncopyable_factory_output_is_supported_and_recreated_on_reset():
    import threading

    calls = []

    def make_lock():
        calls.append(1)
        return threading.Lock()

    class C(kwconf.Config):
        lock = kwconf.Value(default_factory=make_lock)

    cfg = C()
    first = cfg.lock
    assert len(calls) == 1

    cfg.load(argv=False)
    assert len(calls) == 2
    assert cfg.lock is not first


def test_single_cli_factory_invocation_with_recognition_or_fallback(
    monkeypatch,
):
    import pytest

    calls = []

    def make_seed():
        calls.append(len(calls) + 1)
        return calls[-1]

    class Demo(kwconf.Config):
        seed: int = kwconf.Value(default_factory=make_seed)
        workers: int = 2

    for mode, argv in [
        ('off', ['--workers=3']),
        ('python', ['--workers=3']),
        ('python', ['--work=3']),  # canonical abbreviation
    ]:
        monkeypatch.setenv('KWCONF_EXPERIMENTAL_FLAT', mode)
        cfg = Demo.cli(argv=argv, autocomplete=False)
        assert cfg.seed == len(calls)
        assert cfg.workers == 3
    assert calls == [1, 2, 3]

    with pytest.raises(SystemExit):
        Demo.cli(argv=['--unknown'], autocomplete=False)
    assert calls == [1, 2, 3, 4]


def test_cli_retains_custom_initialization_and_reset(monkeypatch):
    class Demo(kwconf.Config):
        workers: int = 2

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.init_ran = True
            self.workers = 8

    monkeypatch.setenv('KWCONF_EXPERIMENTAL_FLAT', 'python')
    cfg = Demo.cli(argv=[], autocomplete=False)
    assert cfg.init_ran is True
    assert cfg.workers == 2
