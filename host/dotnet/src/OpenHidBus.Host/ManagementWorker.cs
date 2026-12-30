// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Collections.Concurrent;
using System.Runtime.ExceptionServices;

namespace OpenHidBus.Host;

/// <summary>Reports that a backend management call outlived its independent deadline.</summary>
public sealed class ManagementCallTimeoutException(string message) : TimeoutException(message);

/// <summary>
/// One reserved worker for potentially blocking Feature and management calls.
/// The caller's deadline is enforced independently of the native call. A late
/// call keeps the worker and handle; later calls are rejected rather than
/// queued behind it or given another worker. Disposal of the backend is
/// deferred until the worker has returned.
/// </summary>
internal sealed class ManagementWorker : IDisposable
{
    private readonly BlockingCollection<Action> _work = new(1);
    private readonly Thread _thread;
    private readonly object _gate = new();
    private bool _busy;
    private bool _closed;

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

    internal T Invoke<T>(Func<T> call, TimeSpan limit)
    {
        ArgumentNullException.ThrowIfNull(call);
        if (limit <= TimeSpan.Zero) throw new ManagementCallTimeoutException("Management deadline expired before the call");
        var completion = new TaskCompletionSource<T>(TaskCreationOptions.RunContinuationsAsynchronously);
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed, this);
            if (_busy)
                throw new InvalidOperationException("An earlier management call is still blocked; its handle is retained");
            _busy = true;
        }
        void Execute()
        {
            T result;
            try { result = call(); }
            catch (Exception error)
            {
                lock (_gate) _busy = false;
                completion.TrySetException(error);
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
            throw new ManagementCallTimeoutException("Management call exceeded its deadline; the call and handle are retained");
        if (completion.Task.Exception is { } failure)
            ExceptionDispatchInfo.Capture(failure.InnerException ?? failure).Throw();
        return completion.Task.Result;
    }

    internal void Invoke(Action call, TimeSpan limit) => Invoke(() => { call(); return true; }, limit);

    /// <summary>
    /// Stop accepting calls. Run <paramref name="cleanup"/> now and return true,
    /// or defer it until a late call returns and return false.
    /// </summary>
    internal bool Close(Action cleanup)
    {
        ArgumentNullException.ThrowIfNull(cleanup);
        bool deferred;
        lock (_gate)
        {
            if (_closed) return true;
            _closed = true;
            deferred = _busy;
            if (deferred) _work.Add(cleanup);
            _work.CompleteAdding();
        }
        if (deferred) return false;
        _thread.Join();
        cleanup();
        return true;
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
