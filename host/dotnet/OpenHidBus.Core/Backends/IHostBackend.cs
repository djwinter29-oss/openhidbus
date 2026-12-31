// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Host;

/// <summary>Feature and tracked interrupt report access to the same OHBP HID interface.</summary>
/// <remarks>
/// Backends are thin HID wrappers: they carry OHBP reports through the
/// platform HID API and cannot check USB interface or endpoint properties
/// that the API hides. Input observation must be ordered with actual Output
/// submission initiation before any channel Output is allowed. A successful
/// submission proves exactly-once, in-order delivery with no later arrival;
/// faults and timeouts make no delivery claim.
/// Starting a submission must not block. Continuously deliver Input in arrival
/// order and report disconnects or proven loss through the failure callback.
/// Feature reads must be safe while the interrupt stream is active. Dispose
/// must stop the backend and its callbacks. Backend implementations and
/// callbacks must not re-enter the host session. These guarantees are backend
/// responsibilities, not established by a caller's declaration or a matching
/// device path.
/// </remarks>
public interface IHostBackend : IFeatureReportReader
{
    /// <summary>
    /// True only when Input observation is ordered with actual Output
    /// submission initiation. False disables all channel Output.
    /// </summary>
    bool SupportsOutputInputInitiationOrdering => false;

    /// <summary>
    /// True only when Input callbacks are ordered with actual Output
    /// submission initiation and fragmented Output is delivered exactly once
    /// in order. Otherwise the session refuses fragmented requests before
    /// Output.
    /// </summary>
    bool SupportsFragmentedOutput { get; }

    /// <summary>Start one ordered Input stream and report fatal transport failures.</summary>
    void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure);

    /// <summary>Initiate one Output submission without blocking and return its terminal result.</summary>
    Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report);
}

/// <summary>Feature-report write access for an explicitly authorized System Reset.</summary>
public interface ISystemResetBackend : IFeatureReportReader
{
    /// <summary>
    /// Send one 64-byte System Reset Feature report. Return only after the
    /// platform reported the Feature write complete; throw if that is not
    /// known. The call must be bounded by the backend.
    /// </summary>
    void WriteSystemReset(byte[] report);

    /// <summary>
    /// Wait up to <paramref name="timeout"/> for the HID interface to be removed.
    /// Return true only when the old interface is gone and no Output
    /// submitted through this backend can still reach the adapter.
    /// </summary>
    bool WaitForDisconnect(TimeSpan timeout);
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
    public bool SupportsOutputInputInitiationOrdering => backend.SupportsOutputInputInitiationOrdering;
    public bool SupportsFragmentedOutput => backend.SupportsFragmentedOutput;
    public void Start(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure) =>
        backend.StartChannelInput(input, failure);
    public Task<OutputDelivery> SubmitOutput(ReadOnlyMemory<byte> report) =>
        backend.SubmitChannelOutput(report);
    public void Dispose() { }
}
