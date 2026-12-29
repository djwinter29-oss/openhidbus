// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Collections.Concurrent;
using OpenHidBus.Host;
using OpenHidBus.HidSharp;

namespace OpenHidBus.Protocol.Tests;

public class UsbfsBackendTests
{
    private sealed class FakeDevice : IUsbfsDevice
    {
        internal readonly ConcurrentQueue<UsbCompletion> Completed = new();
        internal readonly ConcurrentQueue<(long Id, byte Endpoint, byte[] Data)> Submitted = new();
        internal readonly List<(byte Type, byte Request, ushort Value)> Controls = [];
        internal readonly ManualResetEventSlim ReaperGate = new(false);
        internal byte[] ReportDescriptor = Convert.FromHexString(
            "064fff0a4248a101150026ff00750885010904953fb102" +
            "85020907953fb10285200905953fb10285210902953f9102" +
            "0903953f8102c0");
        internal volatile bool Disconnected;
        internal int DisposeCount;

        public UsbSpeed Speed => UsbSpeed.Full;

        public byte[] ReadDescriptors() =>
        [
            18, 1, 0, 2, 0, 0, 0, 64, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1,
            9, 2, 32, 0, 1, 1, 0, 0x80, 50,
            9, 4, 0, 0, 2, 3, 0, 0, 0,
            7, 5, 0x81, 3, 64, 0, 1,
            7, 5, 0x01, 3, 64, 0, 1
        ];

        public int Control(byte requestType, byte request, ushort value, ushort index, byte[] data)
        {
            lock (Controls) Controls.Add((requestType, request, value));
            switch ((requestType, request))
            {
                case (0x80, 0x08): data[0] = 1; return 1;
                case (0x81, 0x0a): data[0] = 0; return 1;
                case (0x81, 0x06):
                    ReportDescriptor.CopyTo(data, 0);
                    return ReportDescriptor.Length;
                case (0xa1, 0x01):
                    data[0] = (byte)value;
                    return 64;
                case (0x21, 0x09): return data.Length;
                default: throw new IOException("unexpected control request");
            }
        }

        public void Submit(long id, byte endpoint, byte[] data) => Submitted.Enqueue((id, endpoint, data));

        public UsbCompletion? Reap() => Completed.TryDequeue(out var completion) ? completion : null;

        public UsbWait Wait(TimeSpan timeout)
        {
            if (Disconnected) return UsbWait.Disconnected;
            ReaperGate.Wait();
            Thread.Sleep(1);
            return Disconnected ? UsbWait.Disconnected : UsbWait.Ready;
        }

        internal (long Id, byte Endpoint, byte[] Data) LastSubmitted(byte endpoint) =>
            Submitted.Last(entry => entry.Endpoint == endpoint);

        public void Dispose() => DisposeCount++;
    }

    private static (UsbfsBackend Backend, FakeDevice Device, List<byte[]> Input, List<Exception> Failures) Started()
    {
        var device = new FakeDevice();
        var backend = UsbfsBackend.Create(device, 0);
        var input = new List<byte[]>();
        var failures = new List<Exception>();
        backend.StartChannelInput(report => { lock (input) input.Add(report.ToArray()); },
            error => { lock (failures) failures.Add(error); });
        return (backend, device, input, failures);
    }

    private static UsbCompletion InputCompletion(FakeDevice device, int status = 0)
    {
        long id = device.LastSubmitted(0x81).Id;
        byte[] data = new byte[64];
        data[0] = 0x21;
        return new UsbCompletion(id, status, status == 0 ? 64 : 0, data);
    }

    [Fact]
    public void OpenValidatesTheActiveInterfaceAndReportDescriptor()
    {
        using var backend = UsbfsBackend.Create(new FakeDevice(), 0);
        Assert.Equal(TimeSpan.FromMilliseconds(1), backend.MaximumEndpointPollInterval);
        Assert.Equal(0x02, backend.ReadFeatureReport(0x02)[0]);

        var device = new FakeDevice { ReportDescriptor = [0x06, 0x00, 0xff, 0xc0] };
        Assert.ThrowsAny<Exception>(() => UsbfsBackend.Create(device, 0));
        Assert.Equal(1, device.DisposeCount);
        Assert.Throws<OhbpFormatException>(() => UsbfsBackend.Create(new FakeDevice(), 1));
    }

    [Fact]
    public async Task OutputIsRefusedUntilEarlierCompletedInputIsDelivered()
    {
        var (backend, device, input, failures) = Started();
        using var owned = backend;
        device.Completed.Enqueue(InputCompletion(device));
        Assert.Throws<IOException>(() => { _ = backend.SubmitChannelOutput(new byte[64]); });
        Assert.DoesNotContain(device.Submitted, entry => entry.Endpoint == 0x01);

        device.ReaperGate.Set();
        Assert.True(SpinWait.SpinUntil(() => { lock (input) return input.Count == 1; }, TimeSpan.FromSeconds(5)));
        Assert.True(SpinWait.SpinUntil(() => device.Submitted.Count(e => e.Endpoint == 0x81) == 2,
            TimeSpan.FromSeconds(5)));
        Task<OutputDelivery> output = backend.SubmitChannelOutput(new byte[64]);
        long id = device.LastSubmitted(0x01).Id;
        device.Completed.Enqueue(new UsbCompletion(id, 0, 64, []));
        Assert.True((await output.WaitAsync(TimeSpan.FromSeconds(5))).CouldHaveCompletedBeforeResponse);
        Assert.Empty(failures);
    }

    [Fact]
    public async Task HaltedInputFailsTheInterfaceAndBlocksOutput()
    {
        var (backend, device, input, failures) = Started();
        using var owned = backend;
        Task<OutputDelivery> pending = backend.SubmitChannelOutput(new byte[64]);
        device.Completed.Enqueue(InputCompletion(device, -32));
        device.ReaperGate.Set();
        Assert.True(SpinWait.SpinUntil(() => { lock (failures) return failures.Count == 1; }, TimeSpan.FromSeconds(5)));
        Assert.Contains("halted", failures[0].Message);
        Assert.Empty(input);
        await Assert.ThrowsAsync<IOException>(() => pending);
        Assert.Throws<IOException>(() => { _ = backend.SubmitChannelOutput(new byte[64]); });
    }

    [Fact]
    public void DisconnectIsReportedAndObservable()
    {
        var (backend, device, _, failures) = Started();
        using var owned = backend;
        device.Disconnected = true;
        device.ReaperGate.Set();
        Assert.True(backend.WaitForDisconnect(TimeSpan.FromSeconds(5)));
        Assert.True(SpinWait.SpinUntil(() => { lock (failures) return failures.Count == 1; }, TimeSpan.FromSeconds(5)));
        Assert.IsType<UsbDisconnectedException>(failures[0]);
    }

    [Fact]
    public async Task FailedOutputTransferMakesNoDeliveryClaim()
    {
        var (backend, device, _, _) = Started();
        using var owned = backend;
        Task<OutputDelivery> output = backend.SubmitChannelOutput(new byte[64]);
        device.Completed.Enqueue(new UsbCompletion(device.LastSubmitted(0x01).Id, -71, 0, []));
        device.ReaperGate.Set();
        await Assert.ThrowsAsync<IOException>(() => output.WaitAsync(TimeSpan.FromSeconds(5)));
    }

    [Fact]
    public void SystemResetUsesOneSetReportFeatureTransfer()
    {
        var device = new FakeDevice();
        using var backend = UsbfsBackend.Create(device, 0);
        byte[] report = new byte[64];
        report[0] = 2;
        report[1] = 1;
        backend.WriteSystemReset(report);
        Assert.Single(device.Controls, control => control == (0x21, 0x09, 0x0302));
        Assert.Throws<ArgumentException>(() => backend.WriteSystemReset(new byte[63]));
    }

    [Fact]
    public void ActiveConfigurationIsSelectedByValue()
    {
        byte[] descriptors = new FakeDevice().ReadDescriptors();
        Assert.Equal(32, UsbfsBackend.ActiveConfiguration(descriptors, 1).Length);
        Assert.Throws<OhbpFormatException>(() => UsbfsBackend.ActiveConfiguration(descriptors, 2));
    }
}
