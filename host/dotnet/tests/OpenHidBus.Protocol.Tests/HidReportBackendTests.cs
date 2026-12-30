// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Collections.Concurrent;
using OpenHidBus.Host;
using OpenHidBus.HidSharp;
using V1DeviceIdentity = OpenHidBus.Protocol.V1.DeviceIdentity;

namespace OpenHidBus.Protocol.Tests;

public class HidReportBackendTests
{
    private sealed class FakeDevice : IHidReportDevice
    {
        internal readonly BlockingCollection<object> Input = [];
        internal readonly ConcurrentQueue<byte[]> Outputs = new();
        internal readonly List<byte[]> Features = [];
        internal ManualResetEventSlim WriteGate = new(true);
        internal bool Removed;
        internal int DisposeCount;

        public byte[] ReadFeatureReport(byte reportId) => throw new NotSupportedException();
        public void ValidateDeclaredReports(V1DeviceIdentity identity) { }

        public void WriteOutput(byte[] report)
        {
            if (!WriteGate.Wait(TimeSpan.FromSeconds(5))) throw new TimeoutException();
            Outputs.Enqueue(report);
        }

        public byte[]? ReadInput()
        {
            if (!Input.TryTake(out object? item, 10)) return null;
            return item as byte[] ?? throw (Exception)item;
        }

        public void WriteFeature(byte[] report) => Features.Add(report);
        public bool WaitForRemoval(TimeSpan timeout) => Removed;
        public void Dispose() => DisposeCount++;
    }

    private static void Refused<T>(HidReportBackend backend, byte[] report) where T : Exception
    {
        Task<OutputDelivery>? submitted = null;
        Assert.Throws<T>(() => { submitted = backend.SubmitChannelOutput(report); });
        Assert.Null(submitted);
    }

    private static byte[] Report(byte id, int length = 64)
    {
        byte[] report = new byte[length];
        report[0] = id;
        return report;
    }

    [Fact]
    public void DeliversInputInArrivalOrderAndReportsInvalidLengthAsFailure()
    {
        var device = new FakeDevice();
        using var backend = new HidReportBackend(device);
        var received = new BlockingCollection<byte>();
        var failures = new BlockingCollection<Exception>();
        backend.StartChannelInput(report => received.Add(report.Span[0]), failures.Add);
        device.Input.Add(Report(0x21));
        device.Input.Add(Report(0x41));
        device.Input.Add(Report(0x21, 63));
        Assert.True(failures.TryTake(out var failure, TimeSpan.FromSeconds(5)));
        Assert.IsType<IOException>(failure);
        Assert.Equal(new byte[] { 0x21, 0x41 }, received.ToArray());
        Refused<IOException>(backend, Report(0x21));
        Assert.Empty(device.Outputs);
    }

    [Fact]
    public async Task OutputIsRefusedBeforeStartAndWhileAnEarlierWriteIsUnresolved()
    {
        var device = new FakeDevice { WriteGate = new ManualResetEventSlim(false) };
        using var backend = new HidReportBackend(device);
        Assert.False(backend.SupportsFragmentedOutput);
        Refused<InvalidOperationException>(backend, Report(0x21));
        backend.StartChannelInput(_ => { }, _ => { });
        Refused<ArgumentException>(backend, Report(0x21, 63));
        var first = backend.SubmitChannelOutput(Report(0x21));
        Refused<IOException>(backend, Report(0x41));
        device.WriteGate.Set();
        Assert.True((await first.WaitAsync(TimeSpan.FromSeconds(5))).CouldHaveCompletedBeforeResponse);
        await backend.SubmitChannelOutput(Report(0x41)).WaitAsync(TimeSpan.FromSeconds(5));
        Assert.Equal(new byte[] { 0x21, 0x41 }, device.Outputs.Select(report => report[0]).ToArray());
    }

    [Fact]
    public void SystemResetUsesOneFeatureWriteAndRemovalComesFromTheHidInterface()
    {
        var device = new FakeDevice();
        var backend = new HidReportBackend(device);
        Assert.Throws<ArgumentException>(() => backend.WriteSystemReset(Report(0x01)));
        byte[] reset = Report(0x02);
        reset[1] = 0x01;
        backend.WriteSystemReset(reset);
        Assert.Equal(reset, Assert.Single(device.Features));
        Assert.False(backend.WaitForDisconnect(TimeSpan.Zero));
        device.Removed = true;
        Assert.True(backend.WaitForDisconnect(TimeSpan.Zero));
        backend.StartChannelInput(_ => { }, _ => { });
        backend.Dispose();
        backend.Dispose();
        Assert.Equal(1, device.DisposeCount);
        Refused<ObjectDisposedException>(backend, Report(0x21));
    }
}
