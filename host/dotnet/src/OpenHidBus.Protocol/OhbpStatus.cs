// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol;

/// <summary>Result status carried in a response's <c>cmd</c> byte.</summary>
public enum OhbpStatus : byte
{
    Ok = 0x00,
    Malformed = 0x01,
    StaleEpoch = 0x02,
    UnknownCommand = 0x03,
    Unsupported = 0x04,
    Invalid = 0x05,
    Limit = 0x06,
    BusBusy = 0x07,
    Duplicate = 0x08,
    ControllerInhibited = 0x0a,
    AddressNack = 0x10,
    DataNack = 0x11,
    ArbitrationLost = 0x12,
    BusTimeout = 0x13,
    BusError = 0x14,
    Internal = 0x15,
}

/// <summary>What a device does with an Output report before execution.</summary>
public readonly record struct DeviceDecision(DeviceAction Action, OhbpStatus Status)
{
    public static readonly DeviceDecision Discard = new(DeviceAction.Discard, OhbpStatus.Ok);
    public static readonly DeviceDecision Execute = new(DeviceAction.Execute, OhbpStatus.Ok);

    public static DeviceDecision Respond(OhbpStatus status) => new(DeviceAction.Respond, status);
}

public enum DeviceAction
{
    /// <summary>No response and no ID record.</summary>
    Discard,

    /// <summary>A pre-execution result with no bus access.</summary>
    Respond,

    /// <summary>The request passed validation and is executed once.</summary>
    Execute,
}

public static class Commands
{
    public const byte I2cTransfer = 0x20;
    public const byte SpiExchange = 0x40;

    internal static bool IsKnownStatus(byte status) =>
        Enum.IsDefined(typeof(OhbpStatus), status);

    /// <summary>Errors 0x10..0x14 carry progress; all others carry zero counts.</summary>
    internal static bool CarriesProgress(OhbpStatus status) =>
        status is >= OhbpStatus.AddressNack and <= OhbpStatus.BusError;
}
