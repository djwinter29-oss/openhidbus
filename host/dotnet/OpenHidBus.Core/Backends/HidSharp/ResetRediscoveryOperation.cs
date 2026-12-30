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
    private readonly object _gate = new();
    private readonly TaskCompletionSource _completion = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private readonly long _deadline;
    private bool _abandoned;
    private bool _finished;
    private HostSession? _result;
    private Exception? _error;
    private Exception? _lastFailure;

    private ResetRediscoveryOperation(long deadline) => _deadline = deadline;

    internal static HostSession Run(TimeSpan timeout, Func<long, Action<Exception>, HostSession> search, IDisposable? reservation)
    {
        if (!Capacity.Wait(0))
        {
            var error = new InvalidOperationException("Reset rediscovery worker capacity is exhausted");
            try { reservation?.Dispose(); }
            catch (Exception cleanup) { throw new AggregateException("Rediscovery admission and cleanup failed", error, cleanup); }
            throw error;
        }

        var operation = new ResetRediscoveryOperation(
            Environment.TickCount64 + (long)Math.Ceiling(timeout.TotalMilliseconds));
        try
        {
            var thread = new Thread(() => operation.Execute(search, reservation))
            {
                IsBackground = true,
                Name = "openhidbus-reset-rediscovery"
            };
            thread.Start();
        }
        catch (Exception error)
        {
            Capacity.Release();
            try { reservation?.Dispose(); }
            catch (Exception cleanup) { throw new AggregateException("Rediscovery startup and cleanup failed", error, cleanup); }
            throw;
        }
        return operation.Wait();
    }

    private HostSession Wait()
    {
        lock (_gate)
        {
            while (!_finished)
            {
                long remaining = _deadline - Environment.TickCount64;
                if (remaining <= 0)
                {
                    _abandoned = true;
                    throw new ResetRediscoveryTimeoutException(_completion.Task, _lastFailure);
                }
                try { Monitor.Wait(_gate, (int)Math.Min(remaining, int.MaxValue)); }
                catch (ThreadInterruptedException error)
                {
                    _abandoned = true;
                    throw new ResetRediscoveryInterruptedException(_completion.Task, error);
                }
            }
            if (_error is not null) ExceptionDispatchInfo.Capture(_error).Throw();
            return _result!;
        }
    }

    private void ReportFailure(Exception failure)
    {
        lock (_gate) _lastFailure = failure;
    }

    private void Execute(Func<long, Action<Exception>, HostSession> search, IDisposable? reservation)
    {
        HostSession? result = null;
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
            try { result.DisposeForRediscovery(); }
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
            }
            else
            {
                _abandoned = true;
            }
        }
        if (!publish && result is not null)
        {
            try { result.DisposeForRediscovery(); }
            catch (Exception cleanup)
            {
                error = error is null ? cleanup : new AggregateException("Rediscovery and session cleanup failed", error, cleanup);
            }
        }
        Capacity.Release();
        if (!publish)
        {
            if (error is null) _completion.TrySetResult();
            else _completion.TrySetException(error);
        }
    }
}
