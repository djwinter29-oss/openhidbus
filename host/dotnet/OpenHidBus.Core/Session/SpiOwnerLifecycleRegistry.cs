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

    internal bool HasOwner(int channel)
    {
        lock (_gate) return _owners.ContainsKey(channel);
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
