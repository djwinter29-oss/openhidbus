// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Collections.Concurrent;
using System.Runtime.ExceptionServices;

namespace OpenHidBus.Host;

/// <summary>Reports that a backend management call outlived its independent deadline.</summary>
public sealed class ManagementCallTimeoutException : TimeoutException
{
    public ManagementCallTimeoutException(string message) : base(message) { }

    internal ManagementCallTimeoutException(string message, Task callCompletion, Task cleanupCompletion) : base(message)
    {
        CallCompletion = callCompletion;
        CleanupCompletion = cleanupCompletion;
    }

    /// <summary>The eventual call result; it can fault or be cancelled before handoff.</summary>
    public Task? CallCompletion { get; }

    /// <summary>Backend cleanup after the worker closes; this can remain pending until session disposal.</summary>
    public Task? CleanupCompletion { get; }
}

/// <summary>
/// One reserved worker for potentially blocking Feature and management calls.
/// The caller's deadline is enforced independently of the native call. A late
/// call keeps the worker and handle; later calls are rejected rather than
/// queued behind it or given another worker. Disposal of the backend is
/// deferred until the worker has returned.
/// </summary>
internal sealed class ManagementWorker : IDisposable
{
    // Reserve room for cleanup even when the worker has not dequeued its call.
    private readonly BlockingCollection<Action> _work = new(2);
    private readonly Thread _thread;
    private readonly object _gate = new();
    private readonly TaskCompletionSource _cleanupCompletion = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private bool _busy;
    private bool _closed;
    private Exception? _lateCallFailure;

    internal ManagementWorker()
    {
        _thread = new Thread(Run) { IsBackground = true, Name = "openhidbus-management" };
        _thread.Start();
    }

    /// <summary>Whether a call that missed its deadline is still running.</summary>
    internal bool LateCallOutstanding
    {
        get { lock (_gate) return _busy; }
    }

    internal Task CleanupCompletion => _cleanupCompletion.Task;

    internal T Invoke<T>(Func<T> call, TimeSpan limit)
    {
        ArgumentNullException.ThrowIfNull(call);
        if (limit <= TimeSpan.Zero)
            throw new ManagementCallTimeoutException("Management deadline expired before the call",
                Task.CompletedTask, CleanupCompletion);
        var completion = new TaskCompletionSource<T>(TaskCreationOptions.RunContinuationsAsynchronously);
        bool timedOut = false;
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed, this);
            if (_busy)
                throw new InvalidOperationException("An earlier management call is still blocked; its handle is retained");
            _busy = true;
        }
        void Execute()
        {
            lock (_gate)
            {
                if (timedOut)
                {
                    _busy = false;
                    completion.TrySetCanceled();
                    return;
                }
            }
            T result;
            try { result = call(); }
            catch (Exception error)
            {
                lock (_gate)
                {
                    _busy = false;
                    if (timedOut) _lateCallFailure = error;
                    completion.TrySetException(error);
                }
                return;
            }
            lock (_gate) _busy = false;
            completion.TrySetResult(result);
        }
        if (!_work.TryAdd(Execute))
        {
            lock (_gate) _busy = false;
            throw new InvalidOperationException("Management worker is unavailable");
        }
        if (!((IAsyncResult)completion.Task).AsyncWaitHandle.WaitOne(limit))
        {
            lock (_gate)
            {
                timedOut = true;
                if (completion.Task.Exception is { } lateFailure)
                    _lateCallFailure = lateFailure.InnerException ?? lateFailure;
            }
            throw new ManagementCallTimeoutException("Management call exceeded its deadline; the call and handle are retained",
                ObserveCompletion(completion.Task), CleanupCompletion);
        }
        if (completion.Task.Exception is { } failure)
            ExceptionDispatchInfo.Capture(failure.InnerException ?? failure).Throw();
        return completion.Task.Result;
    }

    internal void Invoke(Action call, TimeSpan limit) => Invoke(() => { call(); return true; }, limit);

    private static async Task ObserveCompletion<T>(Task<T> call) => _ = await call.ConfigureAwait(false);

    /// <summary>
    /// Stop accepting calls. Run <paramref name="cleanup"/> now and return true,
    /// or defer it until a late call returns and return false.
    /// </summary>
    internal bool Close(Action cleanup, bool deferWhenIdle = false)
    {
        ArgumentNullException.ThrowIfNull(cleanup);
        bool deferred;
        lock (_gate)
        {
            if (_closed) return true;
            _closed = true;
            deferred = _busy || deferWhenIdle;
            if (deferred) _work.Add(() => CompleteCleanup(cleanup));
            _work.CompleteAdding();
        }
        if (deferred) return false;
        _thread.Join();
        CompleteCleanup(cleanup);
        return true;
    }

    private void CompleteCleanup(Action cleanup)
    {
        Exception? error;
        lock (_gate) error = _lateCallFailure;
        try
        {
            cleanup();
        }
        catch (Exception cleanupError)
        {
            error = error is null ? cleanupError
                : new AggregateException("Late management call and cleanup failed", error, cleanupError);
        }
        if (error is not null)
        {
            _cleanupCompletion.TrySetException(error);
            ExceptionDispatchInfo.Capture(error).Throw();
        }
        _cleanupCompletion.TrySetResult();
    }

    private void Run()
    {
        foreach (var work in _work.GetConsumingEnumerable())
        {
            try { work(); }
            catch (Exception error) { CleanupFailure ??= error; }
        }
    }

    /// <summary>A deferred cleanup failure observed after the caller stopped waiting.</summary>
    internal Exception? CleanupFailure { get; private set; }

    public void Dispose() => _ = Close(() => { });
}
