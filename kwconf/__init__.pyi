"""Static public exports for the lazily initialized package."""

from . import _ingest as _ingest
from . import _ubelt_repr_extension as _ubelt_repr_extension
from . import annotations as annotations
from . import argparse_ext as argparse_ext
from . import coerce as coerce
from . import config as config
from . import dataconfig as dataconfig
from . import diagnostics as diagnostics
from . import modal as modal
from . import subconfig as subconfig
from . import value as value
from .coerce import register_parser as register_parser
from .config import Config as Config
from .config import ConfigValidationError as ConfigValidationError
from .config import define as define
from .config import validate_schema as validate_schema
from .dataconfig import dataconf as dataconf
from .modal import ModalCLI as ModalCLI
from .modal import ModalValue as ModalValue
from .subconfig import SubConfig as SubConfig
from .value import Flag as Flag
from .value import Value as Value

__version__: str
__submodules__: dict[str, list[str]]
__all__ = [
    'Config',
    'ConfigValidationError',
    'Value',
    'Flag',
    'dataconf',
    'define',
    'validate_schema',
    'ModalCLI',
    'ModalValue',
    'SubConfig',
    'register_parser',
]
