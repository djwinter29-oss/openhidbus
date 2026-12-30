// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol.V1;

namespace OpenHidBus.Host;

/// <summary>Reports that an unanswered channel request may or may not have executed.</summary>
public sealed class CompletionUnknownException(string message, Exception? inner = null) : IOException(message, inner);

internal interface IPendingChannelResponse
{
    bool IsAbandoned { get; }
    void Abandon();
    void FeedObserved(ReadOnlySpan<byte> report, long observed);
    void FailExternal(CompletionUnknownException error);
}

/// <summary>Tracks response admission and END-submission evidence for one request.</summary>
internal sealed class PendingChannelResponse<T> : IPendingChannelResponse
{
    private readonly object _gate = new();
    private readonly ResponseReassembler _reassembler;
    private readonly Func<byte[], T> _parse;
    private readonly Func<long> _nextEvent;
    private long _eventSequence;
    private long _endHandoff;
    private bool _fragmentInFlight;
    private bool _endTerminal;
    private bool _completionPossible;
    private bool _hasResponse;
    private bool _abandoned;
    private T? _response;
    private byte _responseStatus;
    private CompletionUnknownException? _failure;

    internal PendingChannelResponse(byte reportId, int maxMessageSize, Func<byte[], T> parse,
        Func<long>? nextEvent = null)
    {
        ArgumentNullException.ThrowIfNull(parse);
        _reassembler = new ResponseReassembler(reportId, maxMessageSize);
        _parse = parse;
        _nextEvent = nextEvent ?? (() => Interlocked.Increment(ref _eventSequence));
    }

    /// <summary>
    /// Begin one non-END submission; a later fragment is blocked until delivery
    /// is established exactly once and in order.
    /// </summary>
    internal void HandoffFragment(Action beginSubmission)
    {
        ArgumentNullException.ThrowIfNull(beginSubmission);
        lock (_gate)
        {
            EnsureActive();
            if (_endHandoff != 0 || _fragmentInFlight)
                throw new InvalidOperationException("Earlier Output has not been resolved");
            _fragmentInFlight = true;
            try { beginSubmission(); }
            catch (Exception error)
            {
                throw new CompletionUnknownException("Fragment submission failed; completion is unknown", error);
            }
        }
    }

    /// <summary>Retain an uncertain fragment until reliable ordering evidence is available.</summary>
    internal void CompleteFragment(bool deliveredExactlyOnceInOrder)
    {
        lock (_gate)
        {
            EnsureValid();
            if (!_fragmentInFlight) throw new InvalidOperationException("No fragment is outstanding");
            if (deliveredExactlyOnceInOrder) _fragmentInFlight = false;
        }
    }

    /// <summary>
    /// Begin END handoff atomically with Input admission. The callback must initiate
    /// submission synchronously; it must not wait for write completion.
    /// </summary>
    internal void HandoffEnd(Action beginSubmission)
    {
        ArgumentNullException.ThrowIfNull(beginSubmission);
        lock (_gate)
        {
            EnsureActive();
            if (_endHandoff != 0) throw new InvalidOperationException("END handoff already began");
            if (_fragmentInFlight) throw new InvalidOperationException("Earlier Output has not been resolved");
            _endHandoff = _nextEvent();
            try { beginSubmission(); }
            catch (Exception error)
            {
                throw new CompletionUnknownException("END submission failed; completion is unknown", error);
            }
        }
    }

    /// <summary>Observe an Input report before acquiring the admission lock.</summary>
    internal void Feed(ReadOnlySpan<byte> report)
    {
        FeedObserved(report, _nextEvent());
    }

    /// <summary>Process a report whose observation was recorded before dispatch acquired its lock.</summary>
    internal void FeedObserved(ReadOnlySpan<byte> report, long observed)
    {
        lock (_gate)
        {
            EnsureValid();
            if (_endHandoff == 0 || observed < _endHandoff)
                throw Fail("Input arrived before END handoff; completion is unknown");
            if (_hasResponse) throw Fail("Unexpected additional Input; completion is unknown");
            try
            {
                byte[]? message = _reassembler.Feed(report);
                if (message is null) return;
                byte status = message[3];
                _response = _parse(message);
                _responseStatus = status;
                _hasResponse = true;
            }
            catch (Exception error)
            {
                throw Fail("Invalid Input response; completion is unknown", error);
            }
            if (_endTerminal && !_completionPossible)
                throw Fail("Submission evidence excludes response attribution; completion is unknown");
        }
    }

    void IPendingChannelResponse.FeedObserved(ReadOnlySpan<byte> report, long observed) =>
        FeedObserved(report, observed);

    bool IPendingChannelResponse.IsAbandoned
    {
        get { lock (_gate) { return _abandoned; } }
    }

    void IPendingChannelResponse.Abandon() => Abandon();

    void IPendingChannelResponse.FailExternal(CompletionUnknownException error)
    {
        lock (_gate) { _failure ??= error; }
    }

    /// <summary>
    /// Record a terminal END-submission result. The evidence must include any
    /// stale END that could have completed the request before the response.
    /// </summary>
    internal void CompleteEndSubmission(bool couldHaveCompletedBeforeResponse)
    {
        lock (_gate)
        {
            EnsureValid();
            if (_endHandoff == 0 || _endTerminal)
                throw new InvalidOperationException("END submission is not pending");
            _endTerminal = true;
            _completionPossible = couldHaveCompletedBeforeResponse;
            if (_hasResponse && !_completionPossible)
                throw Fail("Submission evidence excludes response attribution; completion is unknown");
        }
    }

    /// <summary>End the caller's wait without claiming that the request stopped.</summary>
    internal void Abandon()
    {
        lock (_gate)
        {
            EnsureActive();
            _abandoned = true;
        }
    }

    internal bool TryAbandon()
    {
        lock (_gate)
        {
            if (_failure is not null || _abandoned) return false;
            _abandoned = true;
            return true;
        }
    }

    internal bool TryGetResult(out T? result)
    {
        lock (_gate)
        {
            EnsureActive();
            if (!_endTerminal || !_hasResponse)
            {
                result = default;
                return false;
            }
            result = _response;
            return true;
        }
    }

    internal byte ResponseStatus
    {
        get
        {
            lock (_gate)
            {
                EnsureValid();
                if (!_hasResponse) throw new InvalidOperationException("No response has been validated");
                return _responseStatus;
            }
        }
    }

    /// <summary>Retrieve late evidence internally without changing the caller's unknown outcome.</summary>
    internal bool TryGetReconciledResult(out T? result)
    {
        lock (_gate)
        {
            EnsureValid();
            if (!_abandoned)
                throw new InvalidOperationException("Request has not been abandoned");
            if (!_endTerminal || !_hasResponse)
            {
                result = default;
                return false;
            }
            result = _response;
            return true;
        }
    }

    private void EnsureActive()
    {
        EnsureValid();
        if (_abandoned) throw new CompletionUnknownException("Request was abandoned; completion is unknown");
    }

    private void EnsureValid()
    {
        if (_failure is not null) throw _failure;
    }

    private CompletionUnknownException Fail(string message, Exception? inner = null) =>
        _failure = new CompletionUnknownException(message, inner);
}
