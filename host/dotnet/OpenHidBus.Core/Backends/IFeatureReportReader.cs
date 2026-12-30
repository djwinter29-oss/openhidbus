// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

/// <summary>A backend that reads canonical 64-byte Feature reports from one interface.</summary>
/// <remarks>
/// Report IDs are included in the returned bytes. Implementations must establish
/// the received length and throw OhbpFormatException for an invalid length or ID,
/// surface I/O errors, and document native calls that cannot be bounded.
/// </remarks>
public interface IFeatureReportReader : IDisposable
{
    byte[] ReadFeatureReport(byte reportId);

    /// <summary>Reject report declarations inconsistent with the validated identity.</summary>
    /// <remarks>Called on the management worker; it must not re-enter its owning session.</remarks>
    void ValidateDeclaredReports(DeviceIdentity identity);
}
