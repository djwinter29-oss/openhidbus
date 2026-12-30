// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Host;

internal sealed class ChannelHandleLifetime(HostSession? session = null) : IDisposable
{
    private readonly SemaphoreSlim _gate = new(1, 1);
    private bool _closed;

    internal async Task<T> RunAsync<T>(Func<Task<T>> operation, CancellationToken cancellationToken = default)
    {
        if (session is not null) SpiExternalSelectCallbackScope.ThrowIfReentrant(session);
        await _gate.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            ObjectDisposedException.ThrowIf(_closed, this);
            return await operation().ConfigureAwait(false);
        }
        finally { _gate.Release(); }
    }

    internal async Task RunAsync(Func<Task> operation, CancellationToken cancellationToken = default)
    {
        if (session is not null) SpiExternalSelectCallbackScope.ThrowIfReentrant(session);
        await _gate.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            ObjectDisposedException.ThrowIf(_closed, this);
            await operation().ConfigureAwait(false);
        }
        finally { _gate.Release(); }
    }

    internal T Run<T>(Func<T> operation)
    {
        if (session is not null) SpiExternalSelectCallbackScope.ThrowIfReentrant(session);
        _gate.Wait();
        try
        {
            ObjectDisposedException.ThrowIf(_closed, this);
            return operation();
        }
        finally { _gate.Release(); }
    }

    public void Dispose()
    {
        if (session is not null) SpiExternalSelectCallbackScope.ThrowIfReentrant(session);
        _gate.Wait();
        try { _closed = true; }
        finally { _gate.Release(); }
    }
}
