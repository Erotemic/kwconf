"""Optional shell completion integration shared by Config and ModalCLI."""

from __future__ import annotations


def _collapse_fuzzy_candidates(candidates, owners, *, options=False):
    """Keep the first matching spelling for each equivalent name and owner.

    Candidates have already been prefix-filtered by argcomplete. Collapsing
    before that step would prevent a user who typed a hyphen from completing
    a name whose canonical spelling uses an underscore.
    """
    from kwconf.argparse_ext import BooleanFlagOrKeyValAction

    seen = set()
    result = []
    for name in candidates:
        owner = owners[name]
        normalized = name
        if not options or name.startswith('--'):
            normalized = name.replace('_', '-')
        # A kwconf flag's --no- prefix changes its meaning, not just its
        # spelling. In particular, don't merge --no_foo with --no-foo if
        # they happen to be registered on the same boolean action.
        negative = (
            options
            and isinstance(owner, BooleanFlagOrKeyValAction)
            and name.startswith('--no-')
        )
        key = (id(owner), normalized, negative)
        if key not in seen:
            seen.add(key)
            result.append(name)
    return result


def handle_autocomplete(parser, autocomplete):
    """Run argcomplete, preserving the optional-dependency policy."""
    if not autocomplete:
        return
    try:
        import argcomplete
    except ImportError:
        if autocomplete != 'auto':
            raise
        return

    import os

    if '_ARGCOMPLETE' not in os.environ:
        # Keep the ordinary invocation on argcomplete's no-op fast path.
        argcomplete.autocomplete(parser)
        return

    class CompletionFinder(argcomplete.CompletionFinder):
        # Override the two name-collection stages, not the final completion
        # list: value choices, filenames, and custom completers may use both
        # spellings to mean different things. Leave parser registries intact
        # so previously typed aliases still participate in completion parsing.
        def _get_option_completions(self, parser, cword_prefix):
            candidates = super()._get_option_completions(parser, cword_prefix)
            if not getattr(parser, '_kwconf_fuzzy_hyphens', True):
                return candidates
            return _collapse_fuzzy_candidates(
                candidates, parser._option_string_actions, options=True
            )

        def _get_subparser_completions(self, action, cword_prefix):
            candidates = super()._get_subparser_completions(action, cword_prefix)
            if not getattr(action, '_kwconf_fuzzy_hyphens', True):
                return candidates
            return _collapse_fuzzy_candidates(candidates, action.choices)

    CompletionFinder()(parser)
