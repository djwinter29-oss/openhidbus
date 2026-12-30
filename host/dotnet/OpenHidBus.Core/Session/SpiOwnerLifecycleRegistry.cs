// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Host;

internal sealed class SpiOwnerLifecycleRegistry(HostSession session)
{
    private readonly object _gate = new();
    private readonly Dictionary<int, SpiExternalSelectOwner> _owners = [];
    private bool _unavailable;

    internal void Register(int channel, SpiExternalSelectOwner owner)
    {
        lock (_gate)
        {
            if (_unavailable)
                throw new InvalidOperationException("The session is unavailable; an owner cannot be registered");
            if (_owners.TryGetValue(channel, out SpiExternalSelectOwner? current))
            {
                if (!ReferenceEquals(current, owner))
                    throw new InvalidOperationException("A different owner is already registered for this SPI channel");
                return;
            }
            _owners.Add(channel, owner);
        }
    }

    internal SpiExternalSelectOwner[] Snapshot()
    {
        lock (_gate)
        {
            return _owners.Values.Distinct().ToArray();
        }
    }

    internal SpiExternalSelectOwner? GetOwner(int channel)
    {
        lock (_gate) return _owners.GetValueOrDefault(channel);
    }

    internal void Replace(int channel, SpiExternalSelectOwner? previous, SpiExternalSelectOwner owner)
    {
        lock (_gate)
        {
            if (_unavailable || !_owners.TryGetValue(channel, out var current)
                || !ReferenceEquals(current, previous))
                throw new InvalidOperationException("The registered external-select owner changed or the session is unavailable");
            _owners[channel] = owner;
        }
    }

    internal void QueueUnavailable()
    {
        lock (_gate)
        {
            if (_unavailable) return;
            _unavailable = true;
            foreach (SpiExternalSelectOwner owner in _owners.Values.Distinct())
                owner.QueueSessionUnavailable(session);
        }
    }
}
