// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

/// <summary>Availability and binding of read-only USB interface evidence.</summary>
public enum UsbMetadataStatus { Observed, Unavailable, Ambiguous }

public enum UsbDeviceSpeed { Unknown, Full, High }

/// <summary>USB endpoint properties observed for the selected interface.</summary>
public sealed record UsbEndpointMetadata(byte Address, byte Attributes, ushort MaxPacketSize, byte Interval);

/// <summary>USB properties observed for the selected HID interface.</summary>
public sealed record UsbInterfaceMetadata(
    UsbDeviceSpeed Speed, byte InterfaceClass, byte InterfaceSubclass, byte InterfaceProtocol,
    IReadOnlyList<UsbEndpointMetadata> Endpoints);

/// <summary>One read-only inspection result; unavailable evidence is not verification.</summary>
public sealed record UsbMetadataObservation(UsbMetadataStatus Status, UsbInterfaceMetadata? Interface, string? Detail);

/// <summary>Separately enabled, read-only inspector for an already opened HID interface.</summary>
/// <remarks>
/// Implementations must bind evidence unambiguously to the supplied reader's
/// actual open interface, not just its path or Identity. They must report
/// ambiguous binding explicitly and recheck the binding on every inspection.
/// Evidence must remain bound through the subsequent Output handoff, or the
/// backend must reject that handoff after a relevant device change. Inspection
/// must not perform USB transfers, detach drivers, clear halts or reset a device.
/// Inspector and backend calls must not re-enter the host session. The caller
/// owns the inspector and must keep it usable until the session closes.
/// </remarks>
public interface IUsbMetadataInspector
{
    UsbMetadataObservation Inspect(IFeatureReportReader reader);
}

internal static class UsbMetadataValidation
{
    internal static UsbMetadataObservation Check(UsbMetadataObservation observation, bool acceptUnavailable)
    {
        ArgumentNullException.ThrowIfNull(observation);
        if (observation.Status == UsbMetadataStatus.Ambiguous)
            throw new InvalidOperationException("USB metadata cannot be bound unambiguously to the open interface");
        if (observation.Status == UsbMetadataStatus.Unavailable)
        {
            if (observation.Interface is not null)
                throw new InvalidOperationException("Unavailable USB metadata must not contain interface properties");
            if (!acceptUnavailable)
                throw new InvalidOperationException("USB metadata is unavailable; explicit acceptance is required");
            return observation;
        }
        if (observation.Status != UsbMetadataStatus.Observed || observation.Interface is not { } metadata)
            throw new InvalidOperationException("USB metadata inspection returned an invalid observation");
        if (metadata.Endpoints is null)
            throw new InvalidOperationException("USB metadata is missing endpoint properties");

        if (metadata.Endpoints.Count != 2)
            throw new OhbpFormatException("USB interface must expose exactly two endpoints");
        UsbEndpointMetadata[] endpoints = [metadata.Endpoints[0], metadata.Endpoints[1]];
        if (metadata.Speed is not (UsbDeviceSpeed.Full or UsbDeviceSpeed.High)
            || metadata.InterfaceClass != 3 || metadata.InterfaceSubclass != 0 || metadata.InterfaceProtocol != 0
            || endpoints.Any(endpoint => endpoint is null)
            || endpoints.Count(endpoint => (endpoint.Address & 0x80) != 0) != 1
            || endpoints.Any(endpoint => (endpoint.Address & 0x70) != 0 || (endpoint.Address & 0x0f) == 0
                || (endpoint.Attributes & 0x03) != 0x03 || endpoint.MaxPacketSize != 64
                || endpoint.Interval == 0 || (metadata.Speed == UsbDeviceSpeed.Full
                    ? endpoint.Interval != 1 : endpoint.Interval > 4)))
            throw new OhbpFormatException("USB interface or endpoint properties do not match OpenHIDBus");

        return observation with { Interface = metadata with { Endpoints = Array.AsReadOnly(endpoints) } };
    }
}
