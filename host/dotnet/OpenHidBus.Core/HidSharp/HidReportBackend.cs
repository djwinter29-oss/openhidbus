// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Host;

namespace OpenHidBus.HidSharp;

/// <summary>Platform HID report operations used by <see cref="HidReportBackend"/>.</summary>
internal interface IHidReportDevice : IFeatureReportReader
{
    /// <summary>
    /// Write one interrupt Output report. Return only after the platform
    /// reported the whole report written; throw otherwise. Bounded by the device.
    /// </summary>
    void WriteOutput(byte[] report);

    /// <summary>Wait one bounded slice for the next Input report; null when none arrived.</summary>
    byte[]? ReadInput();

    /// <summary>Write one Feature report; return only after the platform reported it complete.</summary>
    void WriteFeature(byte[] report);

    /// <summary>Return true once the platform reports that the HID interface was removed.</summary>
    bool WaitForRemoval(TimeSpan timeout);
}

/// <summary>
/// OHBP backend over platform HID reports. One reader thread delivers Input
/// in arrival order. Output is written on a separate thread; a new Output is
/// refused while an earlier write is unresolved. Input is not ordered with
/// Output submission initiation, so fragmented Output is not supported.
/// No USB-level operation, reset, driver detach or halt clearing is performed.
/// </summary>
internal sealed class HidReportBackend : IHostBackend, ISystemResetBackend
{
    private const int ReportSize = 64;

    private readonly IHidReportDevice _device;
    private readonly object _gate = new();
    private Action<ReadOnlyMemory<byte>>? _input;
    private Action<Exception>? _failure;
    private Thread? _reader;
    private Task? _output;
    private bool _stopping;
    private Exception? _failed;

    internal HidReportBackend(IHidReportDevice device)
    {
        ArgumentNullException.ThrowIfNull(device);
        _device = device;
    }

    public bool SupportsFragmentedOutput => false;

    public byte[] ReadFeatureReport(byte reportId) => _device.ReadFeatureReport(reportId);

    public void ValidateDeclaredReports(OpenHidBus.Protocol.V1.DeviceIdentity identity) =>
        _device.ValidateDeclaredReports(identity);

    public void WriteSystemReset(byte[] report)
    {
        ArgumentNullException.ThrowIfNull(report);
        if (report.Length != ReportSize || report[0] != 0x02)
            throw new ArgumentException("System Reset requires one 64-byte report 0x02", nameof(report));
        _device.WriteFeature(report.ToArray());
    }

    public bool WaitForDisconnect(TimeSpan timeout)
    {
        ArgumentOutOfRangeException.ThrowIfLessThan(timeout, TimeSpan.Zero);
        return _device.WaitForRemoval(timeout);
    }

    public void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure)
    {
        ArgumentNullException.ThrowIfNull(input);
        ArgumentNullException.ThrowIfNull(failure);
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_stopping, this);
            if (_reader is not null) throw new InvalidOperationException("Channel Input is already started");
            _input = input;
            _failure = failure;
            _reader = new Thread(Read) { IsBackground = true, Name = "openhidbus-hid-input" };
            _reader.Start();
        }
    }

    public Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report)
    {
        if (report.Length != ReportSize) throw new ArgumentException("Output reports are 64 bytes", nameof(report));
        byte[] copy = report.ToArray();
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_stopping, this);
            if (_failed is not null) throw new IOException("HID interface failed; Output was not submitted", _failed);
            if (_reader is null) throw new InvalidOperationException("Channel Input is not started");
            if (_output is { IsCompleted: false })
                throw new IOException("An earlier Output write is unresolved; Output was not submitted");
            var write = Task.Factory.StartNew(() =>
            {
                _device.WriteOutput(copy);
                return new OutputDelivery(true);
            }, CancellationToken.None, TaskCreationOptions.LongRunning, TaskScheduler.Default);
            _output = write;
            return write;
        }
    }

    private void Read()
    {
        try
        {
            while (true)
            {
                lock (_gate) if (_stopping) return;
                byte[]? report = _device.ReadInput();
                if (report is null) continue;
                if (report.Length != ReportSize) throw new IOException("Invalid HID Input report length; Input was lost");
                Action<ReadOnlyMemory<byte>> input;
                lock (_gate)
                {
                    if (_stopping) return;
                    input = _input!;
                }
                input(report);
            }
        }
        catch (Exception error)
        {
            Fail(error);
        }
    }

    private void Fail(Exception error)
    {
        Action<Exception>? failure;
        lock (_gate)
        {
            if (_failed is not null || _stopping) return;
            _failed = error;
            failure = _failure;
        }
        failure?.Invoke(error);
    }

    public void Dispose()
    {
        Thread? reader;
        lock (_gate)
        {
            if (_stopping) return;
            _stopping = true;
            reader = _reader;
        }
        if (reader is not null && reader != Thread.CurrentThread) reader.Join();
        _device.Dispose();
    }
}
