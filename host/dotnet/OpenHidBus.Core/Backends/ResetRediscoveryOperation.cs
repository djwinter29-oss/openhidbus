// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Runtime.ExceptionServices;
using OpenHidBus.Host;

namespace OpenHidBus.HidSharp;

/// <summary>A rediscovery deadline expired while its worker was still settling.</summary>
public sealed class ResetRediscoveryTimeoutException : TimeoutException
{
    internal ResetRediscoveryTimeoutException(Task completion, Exception? lastFailure)
        : base("System Reset rediscovery timed out; the worker and any guarded resources may still be retained", lastFailure) =>
        Completion = completion;

    /// <summary>
    /// Observe the late worker's result and cleanup errors. Completion does not
    /// prove that old traffic is resolved.
    /// </summary>
    public Task Completion { get; }
}

/// <summary>Waiting for rediscovery was interrupted while its worker remained active.</summary>
public sealed class ResetRediscoveryInterruptedException : OperationCanceledException
{
    internal ResetRediscoveryInterruptedException(Task completion, ThreadInterruptedException inner)
        : base("System Reset rediscovery wait was interrupted; the worker and any guarded resources may still be retained", inner) =>
        Completion = completion;

    /// <summary>Observe the late worker's result and cleanup errors.</summary>
    public Task Completion { get; }
}

internal sealed class ResetRediscoveryOperation
{
    private static readonly SemaphoreSlim Capacity = new(4, 4);
    internal static HostSession Run(TimeSpan timeout, Func<long, Action<Exception>, HostSession> search, IDisposable? reservation) =>
        DeadlineOperation<HostSession>.Run(timeout, search, session => session.DisposeForRediscovery(), reservation,
            Capacity, "openhidbus-reset-rediscovery",
            (completion, failure) => new ResetRediscoveryTimeoutException(completion, failure),
            (completion, error) => new ResetRediscoveryInterruptedException(completion, error));
}

internal sealed class DeadlineOperation<T> where T : class
{
    private readonly object _gate = new();
    private readonly TaskCompletionSource _completion = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private readonly long _deadline;
    private readonly Func<Task, Exception?, Exception> _timeout;
    private readonly Func<Task, ThreadInterruptedException, Exception> _interrupted;
    private bool _abandoned;
    private bool _finished;
    private bool _claimed;
    private T? _result;
    private Exception? _error;
    private Exception? _lastFailure;

    private DeadlineOperation(long deadline, Func<Task, Exception?, Exception> timeout,
        Func<Task, ThreadInterruptedException, Exception> interrupted) =>
        (_deadline, _timeout, _interrupted) = (deadline, timeout, interrupted);

    internal static T Run(TimeSpan timeout, Func<long, Action<Exception>, T> search, Action<T> discard,
        IDisposable? reservation, SemaphoreSlim capacity, string name,
        Func<Task, Exception?, Exception> timeoutError,
        Func<Task, ThreadInterruptedException, Exception> interruptedError)
    {
        if (!capacity.Wait(0))
        {
            var error = new InvalidOperationException("HID discovery worker capacity is exhausted");
            try { reservation?.Dispose(); }
            catch (Exception cleanup) { throw new AggregateException("Rediscovery admission and cleanup failed", error, cleanup); }
            throw error;
        }

        var operation = new DeadlineOperation<T>(
            Environment.TickCount64 + (long)Math.Ceiling(timeout.TotalMilliseconds), timeoutError, interruptedError);
        try
        {
            var thread = new Thread(() => operation.Execute(search, discard, reservation, capacity))
            {
                IsBackground = true,
                Name = name
            };
            thread.Start();
        }
        catch (Exception error)
        {
            capacity.Release();
            try { reservation?.Dispose(); }
            catch (Exception cleanup) { throw new AggregateException("Rediscovery startup and cleanup failed", error, cleanup); }
            throw;
        }
        return operation.Wait();
    }

    private T Wait()
    {
        lock (_gate)
        {
            while (!_finished)
            {
                long remaining = _deadline - Environment.TickCount64;
                if (remaining <= 0)
                {
                    _abandoned = true;
                    throw _timeout(_completion.Task, _lastFailure);
                }
                try { Monitor.Wait(_gate, (int)Math.Min(remaining, int.MaxValue)); }
                catch (ThreadInterruptedException error)
                {
                    _abandoned = true;
                    Monitor.PulseAll(_gate);
                    throw _interrupted(_completion.Task, error);
                }
            }
            _claimed = true;
            Monitor.PulseAll(_gate);
            if (_error is not null) ExceptionDispatchInfo.Capture(_error).Throw();
            return _result!;
        }
    }

    private void ReportFailure(Exception failure)
    {
        lock (_gate) _lastFailure = failure;
    }

    private void Execute(Func<long, Action<Exception>, T> search, Action<T> discard,
        IDisposable? reservation, SemaphoreSlim capacity)
    {
        T? result = null;
        Exception? error = null;
        try { result = search(_deadline, ReportFailure); }
        catch (Exception failure) { error = failure; }
        try { reservation?.Dispose(); }
        catch (Exception cleanup)
        {
            error = error is null ? cleanup : new AggregateException("Rediscovery and reservation cleanup failed", error, cleanup);
        }
        if (error is not null && result is not null)
        {
            try { discard(result); }
            catch (Exception cleanup) { error = new AggregateException("Rediscovery and session cleanup failed", error, cleanup); }
            result = null;
        }

        bool publish;
        lock (_gate)
        {
            publish = !_abandoned && Environment.TickCount64 < _deadline;
            if (publish)
            {
                _result = result;
                _error = error;
                _finished = true;
                Monitor.PulseAll(_gate);
                while (!_claimed && !_abandoned) Monitor.Wait(_gate);
                publish = _claimed;
            }
            else
            {
                _abandoned = true;
            }
        }
        if (!publish && result is not null)
        {
            try { discard(result); }
            catch (Exception cleanup)
            {
                error = error is null ? cleanup : new AggregateException("Rediscovery and session cleanup failed", error, cleanup);
            }
        }
        capacity.Release();
        if (!publish)
        {
            if (error is null) _completion.TrySetResult();
            else _completion.TrySetException(error);
        }
    }
}
