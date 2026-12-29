// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using HidSharp.Reports;
using OpenHidBus.Host;
using OpenHidBus.Protocol;
using DeviceIdentity = OpenHidBus.Protocol.V1.DeviceIdentity;

namespace OpenHidBus.HidSharp;

internal enum UsbWait { Ready, Timeout, Disconnected }

/// <summary>Terminal result of one interrupt transfer; <see cref="Data"/> holds Input bytes.</summary>
internal sealed record UsbCompletion(long Id, int Status, int ActualLength, byte[] Data);

internal sealed class UsbDisconnectedException(string message) : IOException(message);

/// <summary>Minimal claimed-interface operations used by <see cref="UsbfsBackend"/>.</summary>
internal interface IUsbfsDevice : IDisposable
{
    UsbSpeed Speed { get; }

    /// <summary>Cached device and configuration descriptors as returned by the kernel.</summary>
    byte[] ReadDescriptors();

    /// <summary>Synchronous bounded control transfer; returns the transferred byte count.</summary>
    int Control(byte requestType, byte request, ushort value, ushort index, byte[] data);

    /// <summary>Queue one asynchronous interrupt transfer without blocking.</summary>
    void Submit(long id, byte endpoint, byte[] data);

    /// <summary>Return one completed transfer, or null when none is ready.</summary>
    UsbCompletion? Reap();

    UsbWait Wait(TimeSpan timeout);
}

/// <summary>
/// OHBP backend over a claimed Linux usbfs interface. One Input transfer stays
/// queued; while it is being delivered the device is NAKed, so Input is held
/// by the device instead of being dropped by a host buffer. Halts, transfer
/// errors and disconnects are reported as interface-wide failures. No driver
/// is detached, no halt is cleared and no USB reset is issued.
/// </summary>
internal sealed class UsbfsBackend : IHostBackend, ISystemResetBackend
{
    private const int ReportSize = 64;
    private static readonly TimeSpan ReaperPoll = TimeSpan.FromMilliseconds(10);

    private readonly IUsbfsDevice _device;
    private readonly byte _interface;
    private readonly ReportDescriptor _descriptor;
    private readonly object _ioGate = new();
    private readonly Queue<UsbCompletion> _reaped = new();
    private readonly Dictionary<long, TaskCompletionSource<OutputDelivery>> _outputs = [];
    private readonly ManualResetEventSlim _gone = new(false);
    private UsbEndpoints _endpoints;
    private Action<ReadOnlyMemory<byte>>? _input;
    private Action<Exception>? _failure;
    private Thread? _reaper;
    private long _nextId;
    private long _inputId = -1;
    private int _undeliveredInput;
    private bool _stopping;
    private Exception? _failed;

    private UsbfsBackend(IUsbfsDevice device, byte interfaceNumber, UsbEndpoints endpoints, ReportDescriptor descriptor)
    {
        _device = device;
        _interface = interfaceNumber;
        _endpoints = endpoints;
        _descriptor = descriptor;
    }

    /// <summary>Validate the interface and report descriptor; the device is disposed on failure.</summary>
    internal static UsbfsBackend Create(IUsbfsDevice device, byte interfaceNumber)
    {
        ArgumentNullException.ThrowIfNull(device);
        try
        {
            var endpoints = ValidateActive(device, interfaceNumber);
            byte[] raw = new byte[4096];
            int length = device.Control(0x81, 0x06, 0x2200, interfaceNumber, raw);
            if (length is < 1 or >= 4096) throw new OhbpFormatException("Invalid HID report descriptor size");
            var descriptor = new ReportDescriptor(raw.AsSpan(0, length).ToArray());
            if (!HidDiscovery.IsCandidate(descriptor))
                throw new OhbpFormatException("Selected USB interface is not an OHBP interface");
            return new UsbfsBackend(device, interfaceNumber, endpoints, descriptor);
        }
        catch
        {
            device.Dispose();
            throw;
        }
    }

    public TimeSpan MaximumEndpointPollInterval => _endpoints.MaximumPollingInterval;

    public void ValidateUsbInterface()
    {
        var endpoints = ValidateActive(_device, _interface);
        lock (_ioGate) _endpoints = endpoints;
    }

    public void ValidateDeclaredReports(DeviceIdentity identity) =>
        HidDiscovery.ValidateDescriptor(_descriptor, identity);

    public byte[] ReadFeatureReport(byte reportId) =>
        LinuxFeatureReader.ReadCounted(reportId,
            report => _device.Control(0xa1, 0x01, (ushort)(0x0300 | reportId), _interface, report));

    public void WriteSystemReset(byte[] report)
    {
        ArgumentNullException.ThrowIfNull(report);
        if (report.Length != ReportSize || report[0] != 0x02)
            throw new ArgumentException("System Reset requires one 64-byte report 0x02", nameof(report));
        if (_device.Control(0x21, 0x09, 0x0302, _interface, report) != ReportSize)
            throw new IOException("System Reset write was not fully transferred");
    }

    public bool WaitForDisconnect(TimeSpan timeout)
    {
        Thread? reaper;
        lock (_ioGate) reaper = _reaper;
        if (reaper is not null) return _gone.Wait(timeout);
        var deadline = DateTime.UtcNow + timeout;
        while (true)
        {
            TimeSpan left = deadline - DateTime.UtcNow;
            if (left <= TimeSpan.Zero) return false;
            try
            {
                if (_device.Wait(left < ReaperPoll ? left : ReaperPoll) == UsbWait.Disconnected) return true;
                while (_device.Reap() is not null) { }
            }
            catch (UsbDisconnectedException) { return true; }
        }
    }

    public void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure)
    {
        ArgumentNullException.ThrowIfNull(input);
        ArgumentNullException.ThrowIfNull(failure);
        lock (_ioGate)
        {
            ObjectDisposedException.ThrowIf(_stopping, this);
            if (_reaper is not null) throw new InvalidOperationException("Channel Input is already started");
            _input = input;
            _failure = failure;
            SubmitInputLocked();
            _reaper = new Thread(Reap) { IsBackground = true, Name = "openhidbus-usbfs" };
            _reaper.Start();
        }
    }

    /// <remarks>
    /// Completed Input is reaped first. If any reaped Input has not yet been
    /// delivered, Output is refused without submission so a response can never
    /// be observed out of order with the handoff.
    /// </remarks>
    public Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report)
    {
        if (report.Length != ReportSize) throw new ArgumentException("Output reports are 64 bytes", nameof(report));
        lock (_ioGate)
        {
            ObjectDisposedException.ThrowIf(_stopping, this);
            if (_failed is not null) throw new IOException("USB interface failed; Output was not submitted", _failed);
            if (_reaper is null) throw new InvalidOperationException("Channel Input is not started");
            ReapLocked();
            if (_undeliveredInput != 0)
                throw new IOException("Input completed before Output handoff; Output was not submitted");
            long id = _nextId++;
            var completion = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
            _device.Submit(id, _endpoints.Output, report.ToArray());
            _outputs.Add(id, completion);
            return completion.Task;
        }
    }

    private static UsbEndpoints ValidateActive(IUsbfsDevice device, byte interfaceNumber)
    {
        byte[] value = new byte[1];
        if (device.Control(0x80, 0x08, 0, 0, value) != 1 || value[0] == 0)
            throw new IOException("USB device is not configured");
        byte[] configuration = ActiveConfiguration(device.ReadDescriptors(), value[0]);
        byte[] alternate = new byte[1];
        if (device.Control(0x81, 0x0a, 0, interfaceNumber, alternate) != 1)
            throw new IOException("Cannot read the active alternate setting");
        return UsbInterfaceDescriptor.Validate(configuration, interfaceNumber, alternate[0], device.Speed);
    }

    internal static byte[] ActiveConfiguration(ReadOnlySpan<byte> descriptors, byte configurationValue)
    {
        if (descriptors.Length < 18 || descriptors[0] != 18 || descriptors[1] != 1)
            throw new OhbpFormatException("Invalid USB device descriptor");
        byte[]? found = null;
        for (int offset = 18; offset < descriptors.Length;)
        {
            if (descriptors.Length - offset < 9 || descriptors[offset + 1] != 2)
                throw new OhbpFormatException("Invalid USB configuration descriptor");
            int total = descriptors[offset + 2] | (descriptors[offset + 3] << 8);
            if (total < 9 || total > descriptors.Length - offset)
                throw new OhbpFormatException("Truncated USB configuration descriptor");
            if (descriptors[offset + 5] == configurationValue)
            {
                if (found is not null) throw new OhbpFormatException("Duplicate USB configuration value");
                found = descriptors.Slice(offset, total).ToArray();
            }
            offset += total;
        }
        return found ?? throw new OhbpFormatException("Active USB configuration descriptor is missing");
    }

    private void SubmitInputLocked()
    {
        _inputId = _nextId++;
        _device.Submit(_inputId, _endpoints.Input, new byte[ReportSize]);
    }

    private void ReapLocked()
    {
        while (_device.Reap() is { } completion)
        {
            _reaped.Enqueue(completion);
            if (completion.Id == _inputId) _undeliveredInput++;
        }
    }

    private void Reap()
    {
        try
        {
            while (true)
            {
                lock (_ioGate) if (_stopping || _failed is not null) return;
                if (_device.Wait(ReaperPoll) == UsbWait.Disconnected)
                    throw new UsbDisconnectedException("USB device disconnected");
                while (true)
                {
                    UsbCompletion? completion;
                    lock (_ioGate)
                    {
                        if (_stopping) return;
                        ReapLocked();
                        if (!_reaped.TryDequeue(out completion)) break;
                    }
                    Handle(completion);
                }
            }
        }
        catch (Exception error)
        {
            if (error is UsbDisconnectedException) _gone.Set();
            Fail(error);
        }
    }

    private void Handle(UsbCompletion completion)
    {
        TaskCompletionSource<OutputDelivery>? output;
        lock (_ioGate) _outputs.Remove(completion.Id, out output);
        if (output is not null)
        {
            if (completion.Status == 0 && completion.ActualLength == ReportSize)
                output.TrySetResult(new OutputDelivery(true));
            else
                output.TrySetException(TransferError("Output", completion.Status));
            return;
        }
        if (completion.Id != Volatile.Read(ref _inputId))
            throw new IOException("Unexpected USB transfer completion");
        if (completion.Status != 0) throw TransferError("Input", completion.Status);
        if (completion.ActualLength != ReportSize) throw new IOException("Short USB Input report; Input was lost");
        _input!(completion.Data);
        lock (_ioGate)
        {
            _undeliveredInput--;
            if (!_stopping && _failed is null) SubmitInputLocked();
        }
    }

    private static Exception TransferError(string direction, int status) => status switch
    {
        -19 or -108 => new UsbDisconnectedException("USB device disconnected"),
        -32 => new IOException($"{direction} endpoint halted; the interface requires recovery"),
        _ => new IOException($"{direction} interrupt transfer failed"),
    };

    private void Fail(Exception error)
    {
        Action<Exception>? failure;
        List<TaskCompletionSource<OutputDelivery>> outputs;
        lock (_ioGate)
        {
            if (_failed is not null || _stopping) return;
            _failed = error;
            failure = _failure;
            outputs = [.. _outputs.Values];
            _outputs.Clear();
        }
        foreach (var output in outputs) output.TrySetException(error);
        failure?.Invoke(error);
    }

    public void Dispose()
    {
        Thread? reaper;
        List<TaskCompletionSource<OutputDelivery>> outputs;
        lock (_ioGate)
        {
            if (_stopping) return;
            _stopping = true;
            reaper = _reaper;
            outputs = [.. _outputs.Values];
            _outputs.Clear();
        }
        if (reaper is not null && reaper != Thread.CurrentThread) reaper.Join();
        _device.Dispose();
        _gone.Dispose();
        foreach (var output in outputs)
            output.TrySetException(new ObjectDisposedException(nameof(UsbfsBackend)));
    }
}

/// <summary>Open OHBP sessions through Linux usbfs.</summary>
public static class UsbfsSession
{
    /// <summary>
    /// Claim interface <paramref name="interfaceNumber"/> of the USB device node
    /// <paramref name="devicePath"/> (for example <c>/dev/bus/usb/001/004</c>)
    /// and open a session. The kernel HID driver must already be unbound from
    /// the interface; no driver is detached automatically.
    /// </summary>
    public static HostSession Open(string devicePath, byte interfaceNumber)
    {
        ArgumentException.ThrowIfNullOrEmpty(devicePath);
        return HostSession.Open(UsbfsBackend.Create(UsbfsDevice.Open(devicePath, interfaceNumber), interfaceNumber));
    }
}
