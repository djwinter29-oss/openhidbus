// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

public sealed record UnavailableChannel(int Channel, string Reason);

/// <summary>Feature snapshots collected sequentially, not one atomic adapter snapshot.</summary>
public sealed record AdapterInformation(
    DeviceIdentity Identity,
    IReadOnlyList<I2cInfo> I2cChannels,
    IReadOnlyList<SpiInfo> SpiChannels,
    IReadOnlyList<UnavailableChannel> UnavailableI2c,
    IReadOnlyList<UnavailableChannel> UnavailableSpi,
    SystemResetStatus ResetStatus);
