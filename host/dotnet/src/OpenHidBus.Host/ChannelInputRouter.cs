// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using OpenHidBus.Protocol;
using OpenHidBus.Protocol.V1;

namespace OpenHidBus.Host;

internal sealed record EncodedChannelRequest<T>(byte[] Message, Func<byte[], T> ParseResponse);
internal sealed record PreparedChannelRequest<T>(
    ushort Sequence, IReadOnlyList<byte[]> Frames, PendingChannelResponse<T> Response);

/// <summary>Routes observed Input to independently tracked channel requests.</summary>
internal sealed class ChannelInputRouter
{
    private sealed class Route(int maximum)
    {
        internal readonly int Maximum = maximum;
        internal IPendingChannelResponse? Pending;
        internal long RegisteredAt;
        internal bool Failed;
        internal bool InfoCheckPending;
        internal object Generation = new();
        internal ushort LastSequence;
        internal int FrameCount;
        internal int NextFrame;
        internal byte Command;
        internal bool InternalFailure;
        internal bool RecoveryResetAccepted;
    }

    private readonly object _gate = new();
    private readonly Dictionary<byte, Route> _routes = [];
    private readonly HashSet<byte> _unavailableReports;
    private readonly SortedSet<long> _observations = [];
    private long _events;

    internal ChannelInputRouter(IEnumerable<(byte ReportId, int MaxMessageSize)> channels,
        IReadOnlyDictionary<byte, ushort> lastSequences, IEnumerable<byte>? unavailableReports = null)
    {
        ArgumentNullException.ThrowIfNull(channels);
        ArgumentNullException.ThrowIfNull(lastSequences);
        _unavailableReports = unavailableReports?.ToHashSet() ?? [];
        foreach (var (reportId, maximum) in channels)
        {
            _ = new ResponseReassembler(reportId, maximum);
            if (!lastSequences.TryGetValue(reportId, out ushort last))
                throw new ArgumentException("Sequence history is required for every channel", nameof(lastSequences));
            if (!_routes.TryAdd(reportId, new Route(maximum) { LastSequence = last }))
                throw new ArgumentException("Duplicate channel report ID", nameof(channels));
        }
        if (lastSequences.Keys.Any(id => !_routes.ContainsKey(id)))
            throw new ArgumentException("Sequence history contains an unknown channel", nameof(lastSequences));
    }

    private long NextEvent() => Interlocked.Increment(ref _events);

    /// <summary>
    /// Reserve a nonzero sequence and register the request before Output.
    /// Without <paramref name="fragmentedOutput"/>, a request needing more than
    /// one Output frame is refused before any state changes.
    /// </summary>
    internal PreparedChannelRequest<T> Prepare<T>(byte reportId,
        Func<ushort, EncodedChannelRequest<T>> createRequest, bool recoveryReset = false,
        bool fragmentedOutput = true)
    {
        ArgumentNullException.ThrowIfNull(createRequest);
        lock (_gate)
        {
            var route = Find(reportId);
            if (route.Failed) throw new InvalidOperationException("Channel has a transport failure");
            if (route.Pending is not null) throw new InvalidOperationException("Channel already has a request");
            if (route.InfoCheckPending) throw new InvalidOperationException("Post-command INFO check is required");
            if (_observations.Count != 0) throw new InvalidOperationException("Observed Input must be dispatched first");
            ushort sequence = route.LastSequence == ushort.MaxValue ? (ushort)1 : (ushort)(route.LastSequence + 1);
            var request = createRequest(sequence);
            ArgumentNullException.ThrowIfNull(request);
            ArgumentNullException.ThrowIfNull(request.Message);
            ArgumentNullException.ThrowIfNull(request.ParseResponse);
            byte[] message = request.Message;
            if (message.Length < 10 || BinaryPrimitives.ReadUInt16LittleEndian(message) != sequence || message[3] != 0
                || !(reportId < 0x40 ? message[2] is >= 0x20 and <= 0x22 : message[2] is >= 0x40 and <= 0x43))
                throw new ArgumentException("Request does not match its channel or sequence", nameof(createRequest));
            bool isReset = message[2] == (reportId < 0x40 ? 0x22 : 0x42);
            if (recoveryReset && !isReset)
                throw new ArgumentException("Recovery requires a channel reset", nameof(createRequest));
            if (route.InternalFailure && (!recoveryReset || !isReset))
                throw new InvalidOperationException("Channel requires explicit recovery");
            IReadOnlyList<byte[]> frames = Frames.Fragment(reportId, message, route.Maximum);
            if (frames.Count > 1 && !fragmentedOutput)
                throw new NotSupportedException(
                    "The backend cannot order Input with fragmented Output; the request was not sent");
            byte command = message[2];
            ushort target = BinaryPrimitives.ReadUInt16LittleEndian(message.AsSpan(8));
            var pending = Register(reportId, response =>
            {
                if (BinaryPrimitives.ReadUInt16LittleEndian(response) != sequence || response[2] != command
                    || BinaryPrimitives.ReadUInt16LittleEndian(response.AsSpan(8)) != target)
                    throw new OhbpFormatException("Response does not match request");
                return request.ParseResponse(response);
            });
            route.LastSequence = sequence;
            route.FrameCount = frames.Count;
            route.NextFrame = 0;
            route.Command = command;
            return new PreparedChannelRequest<T>(sequence, frames, pending);
        }
    }

    private PendingChannelResponse<T> Register<T>(byte reportId, Func<byte[], T> parse)
    {
        lock (_gate)
        {
            var route = Find(reportId);
            if (route.Failed) throw new InvalidOperationException("Channel has a transport failure");
            if (route.Pending is not null) throw new InvalidOperationException("Channel already has a request");
            if (route.InfoCheckPending) throw new InvalidOperationException("Post-command INFO check is required");
            var pending = new PendingChannelResponse<T>(reportId, route.Maximum, parse, NextEvent);
            route.RegisteredAt = NextEvent();
            route.Generation = new object();
            route.Pending = pending;
            return pending;
        }
    }

    /// <summary>Record Input in the same admission order as Output handoffs.</summary>
    internal long ObserveInput()
    {
        lock (_gate)
        {
            long observed = NextEvent();
            _observations.Add(observed);
            return observed;
        }
    }

    /// <summary>Atomically begin END submission after earlier observed Input is dispatched.</summary>
    internal void HandoffEnd<T>(byte reportId, PendingChannelResponse<T> pending, Action beginSubmission)
    {
        ArgumentNullException.ThrowIfNull(beginSubmission);
        lock (_gate)
        {
            var route = EnsureHandoff(reportId, pending);
            if (route.NextFrame != route.FrameCount - 1)
                throw new InvalidOperationException("Earlier request fragments have not been submitted");
            pending.HandoffEnd(() =>
            {
                route.NextFrame++;
                beginSubmission();
            });
        }
    }

    internal void HandoffFragment<T>(byte reportId, PendingChannelResponse<T> pending, Action beginSubmission)
    {
        ArgumentNullException.ThrowIfNull(beginSubmission);
        lock (_gate)
        {
            var route = EnsureHandoff(reportId, pending);
            if (route.NextFrame >= route.FrameCount - 1)
                throw new InvalidOperationException("No non-END fragment is available");
            pending.HandoffFragment(() =>
            {
                route.NextFrame++;
                beginSubmission();
            });
        }
    }

    private Route EnsureHandoff<T>(byte reportId, PendingChannelResponse<T> pending)
    {
        var route = Find(reportId);
        if (route.Failed || !ReferenceEquals(route.Pending, pending))
            throw new InvalidOperationException("Channel request is not eligible for Output");
        if (_observations.Count != 0)
            throw new InvalidOperationException("Observed Input must be dispatched before Output handoff");
        return route;
    }

    internal void Dispatch(ReadOnlySpan<byte> report) => DispatchObserved(report, ObserveInput());

    internal void DispatchForSession(ReadOnlySpan<byte> report) =>
        DispatchObserved(report, ObserveInput(), throwChannelFailure: false);

    internal void DispatchObserved(ReadOnlySpan<byte> report, long observed, bool throwChannelFailure = true)
    {
        lock (_gate)
        {
            if (!_observations.Contains(observed))
                throw new InvalidOperationException("Input observation is not pending");
            if (_observations.Min != observed)
                throw new InvalidOperationException("Input must be dispatched in observation order");
            _observations.Remove(observed);
            if (!report.IsEmpty && _unavailableReports.Contains(report[0])) return;
            if (report.IsEmpty || !_routes.TryGetValue(report[0], out var route))
            {
                var error = new CompletionUnknownException("Input channel cannot be identified; completion is unknown");
                foreach (var affected in _routes.Values) Fail(affected, error);
                throw error;
            }
            if (route.Failed)
            {
                if (route.Pending is { IsAbandoned: true } abandoned)
                    abandoned.FeedObserved(report, observed);
                return;
            }
            if (route.Pending is null || observed < route.RegisteredAt)
            {
                var error = new CompletionUnknownException("Unsolicited Input; completion is unknown");
                Fail(route, error);
                if (throwChannelFailure) throw error;
                return;
            }
            try { route.Pending.FeedObserved(report, observed); }
            catch (CompletionUnknownException error)
            {
                Fail(route, error);
                if (throwChannelFailure) throw;
            }
        }
    }

    internal bool IsFailed(byte reportId)
    {
        lock (_gate) { return Find(reportId).Failed; }
    }

    /// <summary>Block reuse while retaining a timed-out request for late reconciliation.</summary>
    internal void Abandon(byte reportId)
    {
        lock (_gate)
        {
            var route = Find(reportId);
            if (route.Failed || route.Pending is null)
                throw new InvalidOperationException("No eligible request is outstanding");
            route.Pending.Abandon();
            route.Failed = true;
            route.Generation = new object();
        }
    }

    internal bool TryAbandon<T>(byte reportId, PendingChannelResponse<T> pending)
    {
        lock (_gate)
        {
            var route = Find(reportId);
            if (route.Failed) return false;
            if (!ReferenceEquals(route.Pending, pending))
                throw new InvalidOperationException("Request does not belong to this channel");
            bool retained = pending.TryAbandon();
            route.Failed = true;
            route.Generation = new object();
            return retained;
        }
    }

    internal void FailAll(CompletionUnknownException error)
    {
        ArgumentNullException.ThrowIfNull(error);
        lock (_gate)
        {
            foreach (var route in _routes.Values) Fail(route, error);
        }
    }

    internal bool InfoCheckRequired(byte reportId)
    {
        lock (_gate) { return Find(reportId).InfoCheckPending; }
    }

    internal bool TryTakeResult<T>(byte reportId, PendingChannelResponse<T> pending,
        bool additionalInfoCheck, out T? result, Action? checkDeadline = null)
    {
        lock (_gate)
        {
            checkDeadline?.Invoke();
            var route = Find(reportId);
            if (route.Failed) throw new CompletionUnknownException("Channel has a transport failure");
            if (!ReferenceEquals(route.Pending, pending))
                throw new InvalidOperationException("Request does not belong to this channel");
            if (_observations.Count != 0)
            {
                result = default;
                return false;
            }
            if (!pending.TryGetResult(out result)) return false;
            byte status = pending.ResponseStatus;
            bool control = route.Command is 0x21 or 0x22 or 0x41 or 0x42 or 0x43;
            route.InfoCheckPending = additionalInfoCheck || (control && status == 0)
                || status is 0x13 or 0x14 or 0x15;
            if (status == 0x15) route.InternalFailure = true;
            route.RecoveryResetAccepted = route.InternalFailure && status == 0
                && route.Command is 0x22 or 0x42;
            route.Pending = null;
            if (status == 0x0b)
            {
                var error = new CompletionUnknownException("Clock state changed; other outstanding completions are unknown");
                foreach (var affected in _routes.Values) Fail(affected, error);
            }
            return true;
        }
    }

    /// <summary>Verify fresh INFO without holding the shared routing lock.</summary>
    internal void ConfirmInfo(byte reportId, Action verify)
    {
        ArgumentNullException.ThrowIfNull(verify);
        object generation;
        lock (_gate)
        {
            var route = Find(reportId);
            if (route.Failed || !route.InfoCheckPending)
                throw new InvalidOperationException("No eligible INFO check is pending");
            generation = route.Generation;
        }
        verify();
        lock (_gate)
        {
            var route = Find(reportId);
            if (route.Failed || !ReferenceEquals(route.Generation, generation))
                throw new InvalidOperationException("Channel changed during the INFO check");
            route.InfoCheckPending = false;
            if (route.RecoveryResetAccepted)
            {
                route.InternalFailure = false;
                route.RecoveryResetAccepted = false;
            }
        }
    }

    private Route Find(byte reportId)
    {
        if (_routes.TryGetValue(reportId, out var route)) return route;
        if (_unavailableReports.Contains(reportId))
            throw new InvalidOperationException("Channel INFO is unavailable");
        throw new ArgumentOutOfRangeException(nameof(reportId));
    }

    private static void Fail(Route route, CompletionUnknownException error)
    {
        route.Failed = true;
        route.Generation = new object();
        route.Pending?.FailExternal(error);
    }
}
