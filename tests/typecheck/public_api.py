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
