"""Explicit opt-in transport for the separately run local simulator."""

from ._adapter import SimulatorAdapter, open_simulator

__all__ = ["SimulatorAdapter", "open_simulator"]
