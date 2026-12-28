// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Host;

/// <summary>Feature and tracked interrupt access to the same OHBP interface.</summary>
/// <remarks>
/// Implementations must validate the active USB interface, speed, endpoint
/// directions, packet sizes and polling intervals before channel I/O. Input
/// callbacks must be ordered with actual Output submission initiation. A
/// successful submission proves exactly-once, in-order delivery with no later
/// arrival; faults and timeouts make no delivery claim. Starting a submission
/// must not block. Continuously deliver Input and report disconnects or proven
/// loss through the failure callback. Feature reads must be safe while the
/// interrupt stream is active. Dispose must stop the backend and its callbacks.
/// Backend implementations and callbacks must not re-enter the host session.
/// These guarantees are backend responsibilities, not established by a caller's
/// declaration or a matching device path.
/// </remarks>
public interface IHostBackend : IFeatureReportReader
{
    /// <summary>Reject an interface or endpoints that do not match OHBP v1.</summary>
    void ValidateUsbInterface();

    /// <summary>The larger validated Input or Output endpoint polling interval.</summary>
    TimeSpan MaximumEndpointPollInterval { get; }

    /// <summary>Start one ordered Input stream and report fatal transport failures.</summary>
    void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure);

    /// <summary>Synchronously initiate one Output submission and return its terminal result.</summary>
    Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report);
}

/// <summary>Terminal Output evidence from a backend.</summary>
/// <param name="CouldHaveCompletedBeforeResponse">
/// Whether the current or a stale END could have completed the request before
/// an already observed response. If no response was observed by completion,
/// this must be true for a later response.
/// </param>
public readonly record struct OutputDelivery(bool CouldHaveCompletedBeforeResponse);

internal sealed class HostBackendAdapter(IHostBackend backend) : IChannelStreamBackend
{
    public TimeSpan MaximumEndpointPollInterval => backend.MaximumEndpointPollInterval;
    public void Start(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure) =>
        backend.StartChannelInput(input, failure);
    public Task<OutputDelivery> SubmitOutput(ReadOnlyMemory<byte> report) =>
        backend.SubmitChannelOutput(report);
    public void Dispose() { }
}
