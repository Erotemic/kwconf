"""Opt-in flat CLI recognizer experiment, not a second semantic parser.

All tokens are recognized before any conversion or state mutation. Only a
conservative subset of the canonical grammar and callback-free schemas is
admitted; argparse owns every miss, help request, and parser diagnostic.
"""

from __future__ import annotations

import sys
from typing import Any

from kwconf.config import Config, MetaConfig
from kwconf.util.util_misc import NoParam
from kwconf.value import _Flag, _resolve_alias, _Value

PROTOCOL = 1
VALUE, FLAG, NO_FLAG, COUNT, NO_COUNT = range(5)
_SCALARS = (str, int, float, bool, complex)
_ATOMIC = (str, int, float, bool, complex, type(None))
_PARSER_HOOKS = frozenset(
    {
        'argparse',
        '_argparse',
        '_new_argparse_parser',
        '_populate_argparse_parser',
        '_argument_key_order',
        '_parserkw',
        '_prog',
        '_description',
        '_epilog',
        '__getattribute__',
        '__getattr__',
    }
)
_PARSER_SETTING_TYPES = {
    '__prog__': (str, type(None)),
    '__doc__': (str, type(None)),
    '__description__': (str, type(None)),
    '__epilog__': (str, type(None)),
    '__allow_abbrev__': (bool,),
    '__fuzzy_hyphens__': (bool, int),
    '__short_alias_clusters__': (bool,),
}

# Diagnostic counters are deliberately private and useful only in the opt-in
# experiment. A benchmark must prove native hits, not merely an import.
HITS = 0
MISSES = 0


class FlatResult:
    __slots__ = ('values', 'explicit_keys')

    def __init__(self, values: dict[str, Any]) -> None:
        self.values = values
        self.explicit_keys = frozenset(values)


def _builtin_parser(template):
    if template._parser_spec is not None:
        candidate = template._parser_spec
    elif template._user_gave_type:
        candidate = template.type
    else:
        candidate = template._annotation
        if candidate is None or candidate is Any:
            # Implicit auto inference calls the built-in converter directly.
            # An explicit parser='auto' still goes through the registry.
            return None
    for scalar in _SCALARS:
        if scalar is candidate:
            return scalar
    return NoParam


def _aliases_safe(aliases):
    return (
        aliases is None
        or type(aliases) is str
        or (
            type(aliases) in (tuple, list)
            and all(type(s) is str for s in aliases)
        )
    )


def _long_name(name):
    return (
        bool(name)
        and name.isascii()
        and name[0].isalpha()
        and name.replace('-', '_').isidentifier()
    )


def compile_schema(config):
    """Compile instance metadata; no stale class cache or user callbacks.

    A schema miss is represented by None. Do not interpret arbitrary custom
    metadata, parser overrides, groups, positional or variable-arity fields.
    """
    cls = type(config)
    if type(cls) is not MetaConfig:
        return None
    for base in cls.__mro__:
        if base is Config:
            break
        if _PARSER_HOOKS.intersection(vars(base)):
            return None
    instance_namespace = vars(config)
    if config._has_subconfigs or _PARSER_HOOKS.intersection(instance_namespace):
        return None
    # Look at raw settings before reading any of them. A descriptor or
    # custom object belongs to canonical parser construction, where it is
    # evaluated once, including when argv later needs to delegate.
    for namespace in (
        instance_namespace,
        *(vars(base) for base in cls.__mro__),
    ):
        if any(
            name in namespace and type(namespace[name]) not in allowed
            for name, allowed in _PARSER_SETTING_TYPES.items()
        ):
            return None
    fuzzy = getattr(config, '__fuzzy_hyphens__', 1)
    clusters = getattr(config, '__short_alias_clusters__', True)
    if type(fuzzy) not in (bool, int) or type(clusters) is not bool:
        return None
    if config._data.keys() != config._default.keys():
        return None
    options = {}
    for key, template in config._default.items():
        if type(key) is not str or not _long_name(key):
            return None
        if (
            type(template) not in (_Value, _Flag)
            or 'coerce' in template.__dict__
        ):
            return None
        if (
            template.position is not None
            or template.bare is not NoParam
            or template.mutex_group is not None
            or template.group is not None
            or type(template.required) is not bool
            or not _aliases_safe(template.alias)
            or not _aliases_safe(template.short_alias)
        ):
            return None
        parsekw = template.parsekw
        if (
            type(parsekw) is not dict
            or parsekw.keys() != {'help', 'type', 'choices', 'nargs'}
            or parsekw['nargs'] is not None
        ):
            return None
        help_text = parsekw['help']
        # Some argparse versions validate percent interpolation at
        # add_argument() time. Leave both its timing and errors to argparse.
        if help_text is not None and (
            type(help_text) is not str or '%' in help_text
        ):
            return None
        flag = template.isflag
        current = config._data[key]
        if type(current) not in _ATOMIC:
            return None
        if flag is False:
            parser = _builtin_parser(template)
            if parser is NoParam:
                return None
            # argparse can convert an absent string default and discard the
            # result. Implicit auto and identity can do that without user
            # callbacks or errors. Other conversions may fail for a default.
            if type(current) is str and (
                parser not in (str, None) or current == '==SUPPRESS=='
            ):
                return None
            choices = parsekw['choices']
            if choices is not None and (
                type(choices) not in (list, tuple)
                or any(type(c) not in _ATOMIC for c in choices)
            ):
                return None
            op = VALUE
        elif flag is True or (type(flag) is str and flag == 'counter'):
            if template.required or type(current) is str:
                return None
            if flag is True:
                op = FLAG
            else:
                if type(current) not in (int, bool, type(None)):
                    return None
                op = COUNT
        else:
            return None
        for spelling in _resolve_alias(key, template, fuzzy):
            if spelling.startswith('--'):
                if not _long_name(spelling[2:]) or spelling == '--help':
                    return None
            elif (
                len(spelling) != 2
                or not spelling[1].isascii()
                or not spelling[1].isalpha()
                or spelling == '-h'
            ):
                return None
            spellings = (spelling,)
            if op != VALUE and spelling.startswith('--'):
                spellings += ('--no-' + spelling[2:],)
            for option in spellings:
                if option in options:
                    return None
                # Canonical argparse actions interpret any --no- spelling
                # as negative, even if it originated in a user alias.
                actual_op = op + int(op != VALUE and option.startswith('--no-'))
                options[option] = (key, actual_op)
    return options, clusters


def scan_python(options, argv, clusters):
    """Reference recognizer; identical subset and result shape to native."""
    if (
        type(options) is not dict
        or type(argv) is not tuple
        or type(clusters) is not bool
    ):
        raise TypeError('scan requires dict, tuple, bool')
    # Native recognizes only UTF8-representable exact strings. Surrogate
    # escapes remain the responsibility of the canonical Python parser.
    for token in argv:
        if type(token) is not str:
            return None
        if not token.isascii():
            try:
                token.encode('utf8')
            except UnicodeEncodeError:
                return None
    plan: list[tuple[tuple[str, int], str | None]] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if (
            type(token) is not str
            or not token.startswith('-')
            or token in ('-', '--')
        ):
            return None
        name, eq, raw = token.partition('=')
        desc = options.get(name)
        if desc is None:
            if not (
                clusters
                and not eq
                and not name.startswith('--')
                and len(name) > 2
                and name[1:].isascii()
                and name[1:].isalpha()
            ):
                return None
            # Only complete clusters of bare-capable options. Attached value,
            # inline assignment and final separate explicit value delegate.
            for char in name[1:]:
                desc = options.get('-' + char)
                if desc is None or desc[1] == VALUE:
                    return None
                plan.append((desc, None))
            if index + 1 < len(argv) and not argv[index + 1].startswith('-'):
                return None
        elif desc[1] == VALUE:
            if not eq:
                index += 1
                if index >= len(argv) or argv[index].startswith('-'):
                    return None
                raw = argv[index]
            plan.append((desc, raw))
        else:
            if eq or (
                index + 1 < len(argv) and not argv[index + 1].startswith('-')
            ):
                return None
            plan.append((desc, None))
        index += 1
    return plan


_EXTENSION: Any = None


def _extension(mode):
    global _EXTENSION
    if _EXTENSION is None:
        if (
            sys.implementation.name != 'cpython'
            or 't' in getattr(sys, 'abiflags', '')
            or not getattr(sys, '_is_gil_enabled', lambda: True)()
        ):
            raise RuntimeError(
                'experimental native scanner requires conventional CPython'
            )
        # The development extension is not installed in pure wheels.
        _EXTENSION = __import__('_kwconf_flat')
    expected = {'rust': 'rust-nostd', 'rust-std': 'rust-std', 'c': 'c'}[mode]
    if (
        _EXTENSION.PROTOCOL != PROTOCOL
        or _EXTENSION.PYTHON_ABI != 'cp310-abi3'
        or _EXTENSION.IMPLEMENTATION != expected
    ):
        raise RuntimeError(f'wrong native flat scanner: expected {expected}')
    return _EXTENSION


def recognize(config, argv, mode):
    """Return a plan, or None without converting any value."""
    if mode not in ('python', 'c', 'rust', 'rust-std'):
        raise ValueError(f'unknown KWCONF_EXPERIMENTAL_FLAT mode: {mode!r}')
    if type(argv) is not list or any(type(token) is not str for token in argv):
        return None
    compiled = compile_schema(config)
    if compiled is None:
        return None
    options, clusters = compiled
    scanner = scan_python if mode == 'python' else _extension(mode).scan
    return scanner(options, tuple(argv), clusters)


def coerce_plan(config, plan) -> FlatResult | None:
    """Apply the builtin-only coercion contract to an immutable plan.

    No Config mutation: the caller uses the existing canonical merge path.
    """
    if plan is None:
        return None
    values = {}
    for (key, op), raw in plan:
        if op == VALUE:
            if raw == '==SUPPRESS==':
                return None
            template = config._default[key]
            try:
                value = template.coerce(raw)
            except (TypeError, ValueError, OverflowError):
                return None
            choices = template.parsekw['choices']
            if choices is not None and value not in choices:
                return None
        elif op in (FLAG, NO_FLAG):
            value = op == FLAG
        else:
            previous = values.get(key, config._data[key])
            value = (0 if previous is None else previous) + (op == COUNT)
        values[key] = value
    return FlatResult(values)


def try_parse(config, argv, mode) -> FlatResult | None:
    """Recognize once, then use the canonical Value conversion contract.

    Conversion can be replayed only for the exact builtin scalar subset.
    Validation, state assignment and post-init remain in the existing loader.
    """
    global HITS, MISSES
    result = coerce_plan(config, recognize(config, argv, mode))
    if result is None:
        MISSES += 1
    else:
        HITS += 1
    return result
