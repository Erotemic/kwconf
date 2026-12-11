"""Optional shell completion integration shared by Config and ModalCLI."""

from __future__ import annotations

import os


def _complete_fuzzy_candidates(candidates, owners, prefix, *, options=False):
    """Yield (completion, source spelling) pairs without expanding aliases.

    Exact registered spellings always win in the parser. When a normalized
    name has multiple meanings, only offer literal prefix matches. Otherwise
    keep the typed prefix and extend it using its last separator (or the
    declared spelling if the user has not indicated a preference yet).
    """
    from kwconf.argparse_ext import (
        _fuzzy_name_key,
        _fuzzy_option_identity,
        _unique_fuzzy_name,
    )

    def key(name):
        if options and not name.startswith('--'):
            return name
        return _fuzzy_name_key(name)

    groups = {}
    for name in owners:
        groups.setdefault(key(name), []).append(name)

    seen = set()
    normalized_prefix = _fuzzy_name_key(prefix)
    for name in candidates:
        if options and not name.startswith('--'):
            if name.startswith(prefix):
                yield name, name
            continue
        normalized = key(name)
        if not normalized.startswith(normalized_prefix):
            continue
        group = groups[normalized]
        if _unique_fuzzy_name(group, owners, options=options) is None:
            if name.startswith(prefix):
                yield name, name
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        # Leading option dashes, and the conventional --no- negation marker,
        # are syntax rather than a preference for separators in the name.
        style_prefix = prefix[2:] if options else prefix
        if (
            options
            and _fuzzy_option_identity(name, owners[name])[1]
            and style_prefix.startswith('no-')
        ):
            style_prefix = style_prefix[3:]
        last = max(style_prefix.rfind('_'), style_prefix.rfind('-'))
        suffix = name[len(prefix) :]
        if last >= 0:
            separator = style_prefix[last]
            suffix = suffix.replace('_', separator).replace('-', separator)
        yield prefix + suffix, name


def handle_autocomplete(parser, autocomplete):
    """Run argcomplete, preserving the optional-dependency policy."""
    if not autocomplete:
        return
    requested = '_ARGCOMPLETE' in os.environ
    if autocomplete == 'auto' and not requested:
        return
    try:
        import argcomplete
    except ImportError:
        if autocomplete != 'auto':
            raise
        return

    if not requested:
        # Keep the ordinary invocation on argcomplete's no-op fast path.
        argcomplete.autocomplete(parser)
        return

    class CompletionFinder(argcomplete.CompletionFinder):
        # Override the two name-collection stages, not the final completion
        # list: value choices, filenames, and custom completers may use both
        # spellings to mean different things. Leave parser registries intact
        # so previously typed aliases still participate in completion parsing.
        def _get_option_completions(self, parser, cword_prefix):
            if not getattr(parser, '_kwconf_fuzzy_hyphens', True):
                return super()._get_option_completions(parser, cword_prefix)
            # Ask upstream for all eligible long options before prefix
            # matching; this retains its suppression and conflict policies.
            search_prefix = (
                '--' if cword_prefix.startswith('--') else cword_prefix
            )
            candidates = super()._get_option_completions(parser, search_prefix)
            return self._render_fuzzy_candidates(
                candidates,
                parser._option_string_actions,
                cword_prefix,
                options=True,
            )

        def _get_subparser_completions(self, parser, cword_prefix):
            if not getattr(parser, '_kwconf_fuzzy_hyphens', True):
                return super()._get_subparser_completions(parser, cword_prefix)
            candidates = super()._get_subparser_completions(parser, '')
            return self._render_fuzzy_candidates(
                candidates, parser.choices, cword_prefix
            )

        def _render_fuzzy_candidates(
            self, candidates, owners, prefix, *, options=False
        ):
            result = []
            for name, source in _complete_fuzzy_candidates(
                candidates, owners, prefix, options=options
            ):
                # Zsh displays the description alongside each spelling.
                self._display_completions[name] = self._display_completions.get(
                    source, ''
                )
                result.append(name)
            return result

    CompletionFinder()(parser)
