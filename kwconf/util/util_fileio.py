from __future__ import annotations

import os
from contextlib import contextmanager
from os.path import exists
from typing import IO, Any, Generator, Union, cast

_CONFIG_FILE_SUFFIXES = ('.yaml', '.yml', '.json')


def looks_like_config_path(text: str) -> bool:
    """
    Heuristic: does ``text`` look like a filesystem path to a config file
    rather than raw inline YAML/JSON content?

    True when it is single-line and either ends with a known config suffix
    (``.yaml`` / ``.yml`` / ``.json``) or contains a path separator. Used to
    turn a mistyped ``--config typo.yaml`` into a clear ``FileNotFoundError``
    instead of silently parsing the path string as YAML content.
    """
    if '\n' in text:
        return False
    stripped = text.strip()
    if not stripped:
        return False
    lowered = stripped.lower()
    if lowered.endswith(_CONFIG_FILE_SUFFIXES):
        return True
    return os.sep in stripped or (
        os.altsep is not None and os.altsep in stripped
    )


@contextmanager
def open_text_input(
    path_or_file: Union[str, os.PathLike[str], IO[Any]], mode: str = 'r'
) -> Generator[IO[Any], None, None]:
    """
    Yield a readable file object from either a path or an already-open file.

    A path is opened (and closed on exit). An already-open file object is
    yielded as-is and left open, so a caller-supplied stream is never closed by
    us. ``mode`` must be readable.

    Args:
        path_or_file (str | os.PathLike | IO): a path to open or a readable file
        mode (str): file mode; must contain ``'r'``

    Yields:
        IO: the readable file object
    """
    if 'r' not in mode:
        raise ValueError('file must be readable')
    if isinstance(path_or_file, (str, os.PathLike)):
        # The cast keeps the path branch textual: a file object could also
        # satisfy os.PathLike structurally, which leaves the checkers unable
        # to pick between fspath's str and bytes overloads.
        # Pyrefly already narrows this branch, unlike ty and mypy.
        # pyrefly: ignore[redundant-cast]
        fspath = os.fspath(cast('str | os.PathLike[str]', path_or_file))
        if not exists(fspath):
            raise FileNotFoundError(f'config file does not exist: {fspath!r}')
        with open(fspath, mode) as file:
            yield file
    elif hasattr(path_or_file, 'readable'):
        if not path_or_file.readable():
            raise ValueError('file must be readable')
        yield path_or_file
    else:
        raise TypeError('input must be a path or readable file')
