"""Config loading and argv merge, separate from cold serialization/help APIs.

A successful flat parse needs these two methods but not argparse construction,
code generation, serialization, or the remaining lazy Config descriptors.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, Mapping, Sequence

from kwconf.config import (
    ConfigData,
    _codeblock,
    _coerce_argv_common,
    _coerce_data_to_dict,
    _ConfigT,
    _diagnostic_enabled,
    _normalize_validation_mode,
    _structural_validation_mode,
)
from kwconf.util.util_misc import iterable


def load(
    self: _ConfigT,
    data: ConfigData = None,
    argv: bool | Sequence[str] | str = False,
    mode: str | None = None,
    default: Mapping[str, Any] | None = None,
    strict: bool = False,
    autocomplete: bool | str = False,
    _dont_call_post_init: bool = False,
    special_options: bool | None = None,
    allow_import: bool = True,
    allow_subconfig_overrides: bool = True,
    localns: Mapping[str, Any] | None = None,
    stacklevel: int | None = 0,
    _reset: bool = True,
    validate: bool | str | None = None,
) -> _ConfigT:
    """
    Updates the configuration from a given data source.

    Any option can be overwritten via the command line if ``argv`` is
    truthy.

    Args:
        data (PathLike | dict):
            Either a path to a yaml / json file or a config dict

        argv (bool | List[str] | str):
            If False, then no command line information is used.
            If True, then sys.argv is parsed and used.
            If a list of strings, that is used instead of sys.argv.
            If a string, then that is parsed using shlex and used instead
            of sys.argv.
            Defaults to False.

        mode (str | None):
            Either json or yaml.

        default (dict | None):
            updated defaults. Note: anything passed to default will be deep
            copied and can be updated by argv or data if it is specified.
            Generally prefer to pass directly to data instead.

        strict (bool):
            if True an error will be raised if the command line
            contains unknown arguments.

        validate (bool | str | None):
            Per-load runtime-validation override. The policy matches
            :meth:`cli`: ``None`` preserves field/class value validation;
            ``False`` disables it for this load; ``'warn'`` enables
            structural diagnostics; and ``'error'`` / ``True`` raises
            :class:`ConfigValidationError` on value or structural failures.

        autocomplete (bool):
            if True, attempts to use the autocomplete package if it is
            available if reading from sys.argv. Defaults to False.

        special_options (bool | None, default=None):
            adds special kwconf options, namely: --config, --dumps,
            and --dump. If None, uses the class attribute __special_options__
            if present, otherwise defaults to False. Opt in by setting
            ``__special_options__ = True`` on the class or by passing
            ``special_options=True`` explicitly.

        allow_import (bool):
            Default policy for importable selectors such as
            ``pkg.mod.Container.ClassName``. Individual ``SubConfig``
            fields may explicitly enable or disable imports; fields with
            ``allow_import=None`` inherit this value. Defaults to True.

        allow_subconfig_overrides (bool):
            If True, enable multipass CLI parsing to allow SubConfig
            selection overrides. If False, only the default realized tree
            is parsed and selector args error at parse time.

        localns (dict | None):
            Namespace used to resolve SubConfig class names. If None and
            ``stacklevel`` is not None, a namespace is derived from the
            caller's frame.

        stacklevel (int | None):
            Number of frames above the caller to use when deriving the
            namespace for SubConfig class name resolution. Use None to
            disable caller introspection.

    Note:
        if argv=True, this will create an argument parser.

    Example:
        >>> # Test load works correctly in argv True and False mode
        >>> import kwconf
        >>> class MyConfig(kwconf.Config):
        >>>     __default__ = {
        >>>         'src': kwconf.Value(None, help=('some help msg')),
        >>>     }
        >>> data = {'src': 'hi'}
        >>> self = MyConfig.cli(data=data, argv=False)
        >>> assert self['src'] == 'hi'
        >>> self = MyConfig.cli(default=data, argv=[])
        >>> assert self['src'] == 'hi'
        >>> # In 0.5.8 and previous src fails to populate!
        >>> # This is because argv=True overwrites data with defaults
        >>> self = MyConfig.cli(data=data, argv=False)
        >>> assert self['src'] == 'hi', f'Got: {self}'

    Example:
        >>> # Test load works correctly with alias
        >>> import kwconf
        >>> class MyConfig(kwconf.Config):
        >>>     __default__ = {
        >>>         'opt1': kwconf.Value(None),
        >>>         'opt2': kwconf.Value(None, alias=['arg2']),
        >>>     }
        >>> config1 = MyConfig(**{'opt2': 'foo'})
        >>> assert config1['opt2'] == 'foo'
        >>> config2 = MyConfig(**{'arg2': 'bar'})
        >>> assert config2['opt2'] == 'bar'
        >>> assert 'arg2' not in config2
    """
    if _diagnostic_enabled('DEBUG_CONFIG'):
        print(
            f'[kwconf.config.Config] Call {self.__class__.__name__}.load',
            f'argv={argv}, strict={strict}, special_options={special_options}',
        )

    validate = _normalize_validation_mode(validate)
    structural_validation = _structural_validation_mode(self, validate)

    if special_options is None:
        special_options = getattr(self, '__special_options__', False)

    if default:
        self._update_defaults(default)

    user_config = _coerce_data_to_dict(data, mode=mode)

    has_subconfigs = getattr(self, '_has_subconfigs', False)
    _subcfg_mod: Any
    if has_subconfigs:
        from kwconf import subconfig as _subcfg_mod
    else:
        _subcfg_mod = None
    if not has_subconfigs:
        # Normalize in source order and reject canonical/alias duplicates.
        # The previous set-based pass made the winner hash-seed dependent.
        user_config = self._normalize_alias_dict(user_config)

    # Check unknown values deterministically without destroying aliases or
    # nested mapping shape before the SubConfig boundary sees them.
    unknown_keys = []
    alias_map = self._build_alias_map()
    for raw_key in list(user_config):
        if raw_key in self._default or raw_key in alias_map:
            continue
        if raw_key.startswith('.') or (
            raw_key.startswith('__') and raw_key.endswith('__')
        ):
            user_config.pop(raw_key, None)
        elif has_subconfigs and '.' in raw_key:
            continue
        else:
            unknown_keys.append(raw_key)
    if unknown_keys:
        if strict:
            if _diagnostic_enabled('DEBUG_CONFIG'):
                print(f'[kwconf.config.Config] Error: data={data}')
            raise KeyError(f'Unknown data options {unknown_keys}')
        for key in unknown_keys:
            user_config.pop(key, None)

    if _subcfg_mod is not None:
        localns = _subcfg_mod.resolve_localns(localns, stacklevel)
    if _reset:
        self._reset_data_from_defaults(
            _dont_call_post_init=_dont_call_post_init
        )
    # Provenance is scoped to this load call. Clear both snapshots even
    # when argv=False so reusing a Config cannot satisfy required fields
    # with stale history from a prior parse. Flat configs can update the
    # root directly without importing the nested-config implementation.
    if _subcfg_mod is not None:
        _subcfg_mod.distribute_explicit_argv_keys(self, set())
        _subcfg_mod.distribute_provided_keys(self, set())
    else:
        self._explicit_argv_keys = frozenset()
        self._provided_keys = frozenset()
    provided_keys: set[str] = set()
    pending_updates = None
    if _subcfg_mod is not None:
        if argv:
            # Preserve the original mapping shape until the canonical
            # SubConfig update boundary. Pre-flattening here discards the
            # provenance needed to diagnose nested-vs-dotted conflicts.
            pending_updates = user_config
        else:
            _subcfg_mod.apply_dot_updates(
                self,
                user_config,
                allow_import=allow_import,
                localns=localns,
                stacklevel=None,
                validation_mode=validate,
                structural_validation=structural_validation,
                provided_keys=provided_keys,
            )
    else:
        if validate is None:
            self._update(user_config)
        else:
            for key, value in user_config.items():
                self._setitem(key, value, validation_mode=validate)
        provided_keys.update(user_config)

    if argv or iterable(argv):
        argv = _coerce_argv_common(argv, expand_vars=True)
        next_stacklevel = None if stacklevel is None else stacklevel + 1
        read_argv_kwargs: Dict[str, Any] = {
            'special_options': special_options,
            'strict': strict,
            'autocomplete': autocomplete,
            'argv': None,
            'allow_import': allow_import,
            'allow_subconfig_overrides': allow_subconfig_overrides,
            'pending_updates': pending_updates,
            'localns': localns,
            'stacklevel': next_stacklevel,
            'validation_mode': validate,
            'structural_validation': structural_validation,
        }
        read_argv_kwargs['argv'] = argv
        provided_keys.update(self._read_argv(**read_argv_kwargs))

    if _subcfg_mod is not None:
        _subcfg_mod.distribute_provided_keys(self, provided_keys)
    else:
        self._provided_keys = frozenset(provided_keys)

    if not _dont_call_post_init:
        self._validate_required_fields()
        if _subcfg_mod is not None:
            _subcfg_mod.finalize_post_init(self)
        else:
            self.__post_init__()
    return self


def _read_argv(
    self,
    argv=None,
    special_options=None,
    strict=False,
    autocomplete=False,
    allow_import=True,
    allow_subconfig_overrides=True,
    pending_updates=None,
    localns=None,
    stacklevel=0,
    validation_mode=None,
    structural_validation=False,
):
    """
    Example:
        >>> import kwconf
        >>> class MyConfig(kwconf.Config):
        >>>     'my CLI description'
        >>>     __default__ = {
        >>>         'src':  kwconf.Value(['foo'], position=1, nargs='+'),
        >>>         'dry':  kwconf.Value(False),
        >>>         'approx':  kwconf.Value(False, isflag=True, alias=['a1', 'a2']),
        >>>     }
        >>> self = MyConfig()
        >>> self._read_argv(argv='')
        >>> print('self = {}'.format(self))
        >>> self = MyConfig()
        >>> # nargs='+' makes argparse build a list from each space-separated
        >>> # token. kwconf does not split commas inside an individual token.
        >>> self._read_argv(argv='--src a b')
        >>> print('self = {}'.format(self))
        >>> self = MyConfig()
        >>> self._read_argv(argv='--src a b --a1')
        >>> print('self = {}'.format(self))
        self = <MyConfig({'src': ['foo'], 'dry': False, 'approx': False})>
        self = <MyConfig({'src': ['a', 'b'], 'dry': False, 'approx': False})>
        self = <MyConfig({'src': ['a', 'b'], 'dry': False, 'approx': True})>

        >>> self = MyConfig()
        >>> self._read_argv(argv='p1 p2 p3')
        >>> print('self = {}'.format(self))
        >>> self = MyConfig()
        >>> # ``--src=p4,p5,p6!`` is a single token: kwconf does NOT split it.
        >>> self._read_argv(argv='--src=p4,p5,p6!')
        >>> print('self = {}'.format(self))
        >>> self = MyConfig()
        >>> self._read_argv(argv='p1 p2 p3 --src=p4,p5,p6!')
        >>> print('self = {}'.format(self))
        self = <MyConfig({'src': ['p1', 'p2', 'p3'], 'dry': False, 'approx': False})>
        self = <MyConfig({'src': ['p4,p5,p6!'], 'dry': False, 'approx': False})>
        self = <MyConfig({'src': ['p4,p5,p6!'], 'dry': False, 'approx': False})>

        >>> self = MyConfig()
        >>> self._read_argv(argv='p1')
        >>> print('self = {}'.format(self))
        >>> self = MyConfig()
        >>> self._read_argv(argv='--src=p4')
        >>> print('self = {}'.format(self))
        >>> self = MyConfig()
        >>> self._read_argv(argv='p1 --src=p4')
        >>> print('self = {}'.format(self))
        self = <MyConfig({'src': ['p1'], 'dry': False, 'approx': False})>
        self = <MyConfig({'src': ['p4'], 'dry': False, 'approx': False})>
        self = <MyConfig({'src': ['p4'], 'dry': False, 'approx': False})>

        >>> special_options = False
        >>> parser = self.argparse(special_options=special_options)
        >>> parser.print_help()
        >>> x = parser.parse_known_args()

    Example:
        >>> import kwconf
        >>> import pytest
        >>> class EmptyConfig(kwconf.Config):
        >>>     ...
        >>> self = EmptyConfig()
        >>> with pytest.raises(Exception) as ex:
        >>>     self._read_argv(argv=32132)

    Ignore:
        >>> # Weird cases
        >>> self = MyConfig()
        >>> self._read_argv(argv='--src=[p4,p5,p6!] f of')
        >>> print('self = {}'.format(self))

        >>> self = MyConfig()
        >>> self._read_argv(argv='--src=p4,')
        >>> print('self = {}'.format(self))

        >>> self = MyConfig()
        >>> self._read_argv(argv='a b --src p4 p5 p6!')
        >>> print('self = {}'.format(self))

        >>> self = MyConfig()
        >>> self._read_argv(argv='--src=p4 p5 p6!')
        >>> print('self = {}'.format(self))

        >>> self = MyConfig()
        >>> self._read_argv(argv='p1 p2 p3!')
        >>> print('self = {}'.format(self))

    Example:
        >>> # SubConfig case: staged parsing + dotted overrides
        >>> import kwconf
        >>> import pytest
        >>> class Adam(kwconf.Config):
        ...     __default__ = {'lr': 1e-3}
        >>> class Sgd(kwconf.Config):
        ...     __default__ = {'momentum': 0.9}
        >>> class TrainCfg(kwconf.Config):
        ...     __default__ = {
        ...         'optim': kwconf.SubConfig(Adam, choices={'adam': Adam, 'sgd': Sgd}),
        ...     }
        >>> cfg = TrainCfg()
        >>> cfg._read_argv(argv='--optim=sgd --optim.momentum=0.8')
        >>> assert isinstance(cfg['optim'], Sgd) and cfg['optim']['momentum'] == 0.8
        >>> print('Test error case:')
        >>> with pytest.raises(SystemExit) as ex:
        ...     cfg._read_argv(argv='--optim.unknown=1', strict=True)
        >>> print(f'Got expected error: {ex}')
        >>> print('Test success case:')
        >>> cfg._read_argv(argv='--optim=sgd --optim.momentum=0.8')
        >>> # xdoctest: +REQUIRES(module:yaml)
        >>> print(cfg.dumps())
        >>> assert isinstance(cfg['optim'], Sgd) and cfg['optim']['momentum'] == 0.8
    """
    if special_options is None:
        special_options = getattr(self, '__special_options__', False)

    if argv is not None:
        argv = _coerce_argv_common(argv)

    provided_keys: set[str] = set()

    has_subconfigs = getattr(self, '_has_subconfigs', False)
    parse_result = None
    # Explicit developer-only opt-in. Do not import the experiment, probe an
    # extension, or change completion/help semantics in the ordinary backend.
    mode = os.environ.get('KWCONF_EXPERIMENTAL_FLAT')
    if (
        mode
        and mode != 'off'
        and not has_subconfigs
        and not special_options
        and autocomplete in (False, 'auto')
        and '_ARGCOMPLETE' not in os.environ
    ):
        from kwconf._flat_experiment import try_parse

        parse_result = try_parse(self, argv, mode)
    if parse_result is None:
        # TODO: warn about any unused flags
        if has_subconfigs:
            # Start from a bare root parser. The multipass helper realizes the
            # selected tree and extends this exact parser once; pre-populating it
            # with the default variant would create duplicate/stale arguments.
            from kwconf import subconfig as _subcfg_mod

            parser = self._new_argparse_parser()
            localns = _subcfg_mod.resolve_localns(localns, stacklevel)
            parser, argv = _subcfg_mod.expand_multipass_parser(
                self,
                parser=parser,
                argv=argv,
                special_options=special_options,
                allow_import=allow_import,
                allow_subconfig_overrides=allow_subconfig_overrides,
                pending_updates=pending_updates,
                localns=localns,
                stacklevel=None,
                validation_mode=validation_mode,
                structural_validation=structural_validation,
                provided_keys=provided_keys,
            )
        else:
            parser = self._argparse(special_options=special_options)

        if autocomplete:
            from kwconf._argcomplete import handle_autocomplete

            handle_autocomplete(parser, autocomplete)

        try:
            from kwconf import argparse_ext

            if strict:
                parse_result = argparse_ext.parse_result(parser, argv)
            else:
                parse_result = argparse_ext.parse_known_result(parser, argv)
        except (ValueError, TypeError, KeyError) as ex:
            # For errors where it is probably a programmer error rather than a
            # user error, give the debugger some information about the config.
            from kwconf.util import util_exception

            note = _codeblock(
                f"""
                Error while attempting to parse arguments in _read_argv

                Context:
                    argv = {argv!r}
                    special_options = {special_options!r}
                    strict = {strict!r}
                    autocomplete = {autocomplete!r}
                    self = {self!r}
                """
            )
            print(note)
            ex = util_exception.add_exception_note(ex, note)
            raise ex

    ns = parse_result.values
    explicit_keys = set(parse_result.explicit_keys)

    special_ns_keys = ['config', 'dump', 'dumps']
    if special_options:
        special_ns = {k: ns.pop(k, None) for k in special_ns_keys}
    else:
        special_ns = {}

    if has_subconfigs:
        # Selector options were already applied while realizing the parser
        # schema. The final parse only needs to remove them from the leaf
        # value update set; applying them again would reconstruct the same
        # SubConfig and erase lower-precedence data/config values.
        from kwconf import subconfig as _subcfg_mod

        subconfig_paths = set(_subcfg_mod.find_subconfig_paths(self))
        if explicit_keys:
            selector_keys = {
                k
                for k in explicit_keys
                if k.endswith('.__class__') or k in subconfig_paths
            }
            if selector_keys:
                for key in selector_keys:
                    ns.pop(key, None)
                explicit_keys = explicit_keys - selector_keys
        if subconfig_paths:
            for key in subconfig_paths:
                ns.pop(key, None)
            explicit_keys = {
                key for key in explicit_keys if key not in subconfig_paths
            }
    # Then load config file defaults. Merge (not reset): a full load()
    # would first restore every key to its default, wiping data= values
    # for keys the file never mentions.
    if special_options:
        config_fpath = special_ns['config']
        if config_fpath is not None and not has_subconfigs:
            # Nested configs apply --config during parser realization so
            # selector-dependent arguments exist before the final parse.
            # Flat configs still load the file here.
            self._load(
                config_fpath,
                argv=False,
                _dont_call_post_init=True,
                _reset=False,
                validate=(False if has_subconfigs else validation_mode),
            )
            provided_keys.update(self._provided_keys)

    # Finally load explicit CLI values. The parser action has already
    # coerced the raw token; we just need to store it.
    for key in explicit_keys:
        if key not in special_ns:
            self._setitem(key, ns[key], validation_mode=validation_mode)

    # Record argv provenance once values (and any subconfig class swaps)
    # are finalized. Use the raw ParseResult set so the snapshot faithfully
    # reflects what argv supplied -- including ``.__class__`` selectors --
    # then distribute the dotted keys to the realized subconfig children.
    # Only the special-options destinations (config/dump/dumps) are
    # dropped, since those are CLI plumbing rather than config fields.
    recorded_keys = {
        key for key in parse_result.explicit_keys if key not in special_ns_keys
    }
    if has_subconfigs:
        from kwconf import subconfig as _subcfg_mod

        _subcfg_mod.distribute_explicit_argv_keys(self, recorded_keys)
    else:
        self._explicit_argv_keys = frozenset(recorded_keys)
    provided_keys.update(recorded_keys)

    if special_options:
        dump_fpath = special_ns['dump']
        do_dumps = special_ns['dumps']
        if dump_fpath or do_dumps:
            if dump_fpath:
                # Infer config format from the extension (yaml default).
                if dump_fpath.lower().endswith('.json'):
                    mode = 'json'
                else:
                    mode = 'yaml'
                text = self._dumps(mode=mode)
                with open(dump_fpath, 'w') as file:
                    file.write(text)

            if do_dumps:
                # Always use yaml to dump to stdout
                text = self._dumps(mode='yaml')
                print(text)

            # A successful dump is a success: exit 0 so shell pipelines
            # like ``tool --dumps > config.yaml`` do not report failure.
            sys.exit(0)
    return provided_keys
