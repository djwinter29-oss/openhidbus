"""Read and validate OHBP Identity, channel INFO, and reset status."""

import logging

from ...errors import SessionMismatchError
from ...i2c.info import I2cInfo
from ...protocol.identity import DeviceIdentity
from ...protocol.reset import _validate_reset_ready
from ...spi.info import SpiInfo
from .backend import HidDevice, InvalidFeatureReportError, read_feature_report

_logger = logging.getLogger(__name__)


def discover(
    device: HidDevice,
) -> tuple[DeviceIdentity, dict[int, I2cInfo], dict[int, SpiInfo]]:
    identity = DeviceIdentity.from_report(read_feature_report(device, 0x01))
    i2c_infos: dict[int, I2cInfo] = {}
    spi_infos: dict[int, SpiInfo] = {}

    for channel in range(identity.i2c_count):
        report_id = 0x20 + 2 * channel
        try:
            i2c_infos[channel] = I2cInfo.from_report(
                identity, channel, read_feature_report(device, report_id)
            )
        except SessionMismatchError:
            raise
        except (ValueError, InvalidFeatureReportError) as exc:
            _logger.warning("Skipping invalid I2C INFO report 0x%02x: %s", report_id, exc)
            continue

    for channel in range(identity.spi_count):
        report_id = 0x40 + 2 * channel
        try:
            spi_infos[channel] = SpiInfo.from_report(
                identity, channel, read_feature_report(device, report_id)
            )
        except SessionMismatchError:
            raise
        except (ValueError, InvalidFeatureReportError) as exc:
            _logger.warning("Skipping invalid SPI INFO report 0x%02x: %s", report_id, exc)
            continue

    _validate_reset_ready(read_feature_report(device, 0x02))
    return identity, i2c_infos, spi_infos
