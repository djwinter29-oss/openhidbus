// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol;

/// <summary>Result status carried in a response message.</summary>
public enum OhbpStatus : byte
{
    Ok = 0x00,
    Malformed = 0x01,
    UnknownCommand = 0x03,
    Unsupported = 0x04,
    Invalid = 0x05,
    Limit = 0x06,
    BusBusy = 0x07,
    Duplicate = 0x08,
    ResourceBusy = 0x09,
    ControllerInhibited = 0x0a,
    ClockNotSet = 0x0b,
    AddressNack = 0x10,
    DataNack = 0x11,
    ArbitrationLost = 0x12,
    BusTimeout = 0x13,
    BusError = 0x14,
    Internal = 0x15,
    CountError = 0x16,
}
