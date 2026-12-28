"""Compatibility imports for the HIDAPI backend."""

from openhidbus.backends.hidapi import (
    Candidate,
    HidDevice,
    HidModule,
    InvalidFeatureReportError,
    enumerate_candidates,
    read_feature_report,
    select_candidate,
)

__all__ = [
    "Candidate",
    "HidDevice",
    "HidModule",
    "InvalidFeatureReportError",
    "enumerate_candidates",
    "read_feature_report",
    "select_candidate",
]
