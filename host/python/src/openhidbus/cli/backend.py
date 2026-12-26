"""Load an explicitly selected channel provider."""

import importlib
from collections.abc import Callable
from typing import cast

from ..i2c import I2cChannel
from ..spi import SpiChannel


def _resolve_factory(specification: str) -> object:
    module_name, separator, name = specification.partition(":")
    if not separator or not module_name or not name:
        raise ValueError("backend must be MODULE:FACTORY")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise ValueError(f"cannot import backend {module_name!r}: {exc}") from exc
    factory = getattr(module, name, None)
    if not callable(factory):
        raise ValueError("backend factory is not callable")
    return factory


def _load_factory(specification: str) -> Callable[[str, int], I2cChannel]:
    return cast(Callable[[str, int], I2cChannel], _resolve_factory(specification))


def _load_spi_factory(specification: str) -> Callable[[str, int], SpiChannel]:
    return cast(Callable[[str, int], SpiChannel], _resolve_factory(specification))
