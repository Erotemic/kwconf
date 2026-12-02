"""Static-only downstream contract, checked by ty and Pyrefly against
supported Python versions.

Use assert_type rather than assignment: assignment alone also accepts Any.
"""

from argparse import ArgumentParser, Namespace

from typing_extensions import assert_type

import kwconf


class Options(kwconf.Config):
    count: int = kwconf.Value(1)
    verbose: bool = kwconf.Flag(False)


class CustomHelp(Options):
    # Downstream subclasses may compute help text dynamically. The cold
    # descriptors must be seen as read-only properties by both checkers.
    @property
    def _description(self) -> str:
        return f'{super()._description} (custom)'

    @property
    def _epilog(self) -> str | None:
        return None

    @property
    def _prog(self) -> str:
        return f'{super()._prog}-custom'


def check_help_properties(opts: Options, custom: CustomHelp) -> None:
    assert_type(opts._description, str | None)
    assert_type(opts._epilog, str | None)
    assert_type(opts._prog, str | None)
    assert_type(custom._description, str)
    assert_type(custom._epilog, str | None)
    assert_type(custom._prog, str)


def check_public_api(value: int, path: str) -> None:
    # Exercise the public lazy exports, not just the implementation modules.
    assert_type(kwconf.Value(value), int)
    assert_type(kwconf.Flag(False), bool)
    assert_type(kwconf.validate_schema(Options), None)
    assert_type(Options.cli(argv=False), Options)
    assert_type(Options.coerce(count='3'), Options)
    assert_type(Options.from_cli(argv=False), Options)
    assert_type(Options.from_yaml(path), Options)
    assert_type(Options.from_env(prefix='APP_'), Options)
    assert_type(Options.parse_args([]), Options)
    assert_type(Options.parse_known_args([]), Options)
    opts = Options()
    assert_type(opts.load(data={'count': 2}), Options)
    assert_type(opts.count, int)
    assert_type(opts.verbose, bool)
    assert_type(opts.argparse(), ArgumentParser)
    assert_type(opts.namespace, Namespace)
    assert_type(opts.dumps(mode='json'), str)
    assert_type(opts.port_to_pydantic(), str)
    assert_type(opts.port_to_config(), str)
    assert_type(opts.port_to_argparse(), str)
    assert_type(Options.port_from_argparse(ArgumentParser()), str)
    assert_type(
        kwconf.Config.cls_from_argparse(ArgumentParser()), type[kwconf.Config]
    )
    assert_type(Options.cls_from_argparse(ArgumentParser()), type[Options])
