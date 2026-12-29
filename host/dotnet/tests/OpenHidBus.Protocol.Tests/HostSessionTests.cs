// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Protocol.Tests;

public class HostSessionTests
{
    private sealed class FakeReader : IFeatureReportReader
    {
        public readonly Dictionary<byte, byte[]> Reports;
        public readonly List<byte> Reads = [];
        public bool Disposed;
        public bool FailDispose;
        public byte? FailRead;
        public byte? InvalidReport;
        public bool InvalidDescriptor;
        public Action<byte, byte[]>? OnReport;

        public FakeReader()
        {
            string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            byte[] Report(string name) =>
                Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
            byte[] secondI2c = Report("i2c_info");
            secondI2c[0] = 0x22;
            Reports = new Dictionary<byte, byte[]>
            {
                [0x01] = Report("identity"),
                [0x02] = new byte[64],
                [0x20] = Report("i2c_info"),
                [0x22] = secondI2c,
                [0x40] = Report("spi_info"),
            };
            Reports[0x02][0] = 0x02;
        }

        public byte[] ReadFeatureReport(byte reportId)
        {
            Reads.Add(reportId);
            if (reportId == FailRead) throw new IOException("read failed");
            if (reportId == InvalidReport) throw new OhbpFormatException("invalid report");
            var report = Reports[reportId].ToArray();
            OnReport?.Invoke(reportId, report);
            return report;
        }

        public void ValidateDeclaredReports(OpenHidBus.Protocol.V1.DeviceIdentity identity)
        {
            if (InvalidDescriptor) throw new OhbpFormatException("invalid descriptor");
        }

        public void Dispose()
        {
            Disposed = true;
            if (FailDispose) throw new IOException("close failed");
        }
    }

    private sealed class DiscoveryClock : TimeProvider
    {
        internal TimeSpan Elapsed;
        public override long TimestampFrequency => TimeSpan.TicksPerSecond;
        public override long GetTimestamp() => Elapsed.Ticks;
    }

    [Theory]
    [InlineData(9_999, true)]
    [InlineData(10_000, false)]
    public void DiscoveryRestartsFromIdentityWithoutRenewingItsDeadline(int finalMilliseconds, bool opens)
    {
        var reader = new FakeReader();
        var clock = new DiscoveryClock();
        bool mismatch = true;
        reader.OnReport = (id, report) =>
        {
            if (id == 0x20 && mismatch)
            {
                mismatch = false;
                report[4] ^= 1;
                clock.Elapsed = TimeSpan.FromSeconds(9);
            }
            if (id == 2) clock.Elapsed = TimeSpan.FromMilliseconds(finalMilliseconds);
        };
        if (opens)
        {
            using var session = HostSession.Open(reader, clock);
            Assert.Equal(42, session.Identity.SessionId);
        }
        else
        {
            Assert.Throws<TimeoutException>(() => HostSession.Open(reader, clock));
            Assert.True(reader.Disposed);
        }
        Assert.Equal(new byte[] { 1, 1, 0x20, 1, 1, 0x20, 0x22, 0x40, 2 }, reader.Reads);
    }

    [Fact]
    public void BlockedFeatureCallReturnsAtItsDeadlineAndDefersReaderDisposal()
    {
        var reader = new FakeReader();
        using var release = new ManualResetEventSlim(false);
        reader.OnReport = (id, _) => { if (id == 2) release.Wait(); };
        Assert.Throws<ManagementCallTimeoutException>(() =>
            HostSession.Open(reader, TimeProvider.System, TimeSpan.FromMilliseconds(50)));
        Assert.False(reader.Disposed);
        release.Set();
        Assert.True(SpinWait.SpinUntil(() => reader.Disposed, TimeSpan.FromSeconds(5)));
    }

    [Fact]
    public void LateManagementCallKeepsTheWorkerAndRejectsLaterCalls()
    {
        using var worker = new ManagementWorker();
        using var release = new ManualResetEventSlim(false);
        Assert.Throws<ManagementCallTimeoutException>(() =>
            worker.Invoke(() => release.Wait(), TimeSpan.FromMilliseconds(20)));
        Assert.True(worker.LateCallOutstanding);
        Assert.Throws<InvalidOperationException>(() => worker.Invoke(() => 1, TimeSpan.FromSeconds(1)));
        release.Set();
        Assert.True(SpinWait.SpinUntil(() => !worker.LateCallOutstanding, TimeSpan.FromSeconds(5)));
        Assert.Equal(2, worker.Invoke(() => 2, TimeSpan.FromSeconds(1)));
    }

    [Fact]
    public void ReadsAllInformationAndStatusLastWithoutWriting()
    {
        var reader = new FakeReader();
        using (var session = HostSession.Open(reader))
        {
            Assert.Equal(new byte[] { 1, 1, 0x20, 0x22, 0x40, 2 }, reader.Reads);
            var information = session.ReadInformation();
            Assert.Equal(2, information.I2cChannels.Count);
            Assert.Single(information.SpiChannels);
            Assert.Empty(information.UnavailableI2c);
            Assert.Equal(SystemResetStatus.Ready, information.ResetStatus);
        }
        Assert.True(reader.Disposed);
    }

    [Fact]
    public void InvalidInfoIsSkippedBeforeComparingItsSessionId()
    {
        var reader = new FakeReader();
        reader.Reports[0x20][1] = 4;
        reader.Reports[0x20][4] = 43;
        using var session = HostSession.Open(reader);
        var information = session.ReadInformation();
        Assert.Single(information.I2cChannels);
        Assert.Single(information.UnavailableI2c);
        Assert.Equal(0, information.UnavailableI2c[0].Channel);
    }

    [Fact]
    public void IndividualInfoReadsUseIdentityChannelIdsAndFreshReports()
    {
        var reader = new FakeReader();
        using var session = HostSession.Open(reader);
        reader.Reads.Clear();
        Assert.Equal(1, session.ReadI2cInfo(1).Channel);
        Assert.Equal(0, session.ReadSpiInfo(0).Channel);
        Assert.Equal(new byte[] { 0x22, 0x40 }, reader.Reads);
        Assert.Throws<ArgumentOutOfRangeException>(() => session.ReadI2cInfo(2));
        Assert.Throws<ArgumentOutOfRangeException>(() => session.ReadSpiInfo(-1));
        Assert.Equal(new byte[] { 0x22, 0x40 }, reader.Reads);
    }

    [Fact]
    public void IndividualInfoReadRejectsInvalidReportsWithoutInvalidatingOtherChannels()
    {
        var reader = new FakeReader();
        using var session = HostSession.Open(reader);
        reader.Reports[0x20][1] = 4;
        reader.Reports[0x20][4] = 43;
        Assert.Throws<OhbpFormatException>(() => session.ReadI2cInfo(0));
        Assert.Equal(0, session.ReadSpiInfo(0).Channel);
        reader.FailRead = 0x40;
        Assert.Throws<IOException>(() => session.ReadSpiInfo(0));
    }

    [Fact]
    public void IndividualInfoReadInvalidatesSessionOnValidSessionMismatch()
    {
        var reader = new FakeReader();
        using var session = HostSession.Open(reader);
        reader.Reports[0x22][4] = 43;
        Assert.Throws<SessionChangedException>(() => session.ReadI2cInfo(1));
        Assert.Throws<InvalidOperationException>(() => session.ReadSpiInfo(0));
    }

    [Fact]
    public void ReaderReportedInvalidInfoIsSkippedButTransportErrorsAreNot()
    {
        var reader = new FakeReader { InvalidReport = 0x20 };
        using var session = HostSession.Open(reader);
        Assert.Single(session.ReadInformation().UnavailableI2c);
        reader.InvalidReport = null;
        reader.FailRead = 0x20;
        Assert.Throws<IOException>(() => session.ReadInformation());
    }

    [Fact]
    public void ValidMismatchedInfoInvalidatesTheSession()
    {
        var reader = new FakeReader();
        using var session = HostSession.Open(reader);
        reader.Reports[0x40][4] = 43;
        Assert.Throws<SessionChangedException>(() => session.ReadInformation());
        Assert.Throws<InvalidOperationException>(() => session.ReadSystemStatus());
    }

    [Fact]
    public void FailedOpenClosesReaderAndPreservesBothErrors()
    {
        var reader = new FakeReader { FailDispose = true };
        reader.Reports[0x01][5] = 0;
        var error = Assert.Throws<AggregateException>(() => HostSession.Open(reader));
        Assert.IsType<OhbpFormatException>(error.InnerExceptions[0]);
        Assert.IsType<IOException>(error.InnerExceptions[1]);
        Assert.True(reader.Disposed);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void OpenRejectsShortOrMisidentifiedIdentity(bool shortReport)
    {
        var reader = new FakeReader();
        if (shortReport) reader.Reports[0x01] = reader.Reports[0x01][..63];
        else reader.Reports[0x01][0] = 0x02;

        Assert.Throws<OhbpFormatException>(() => HostSession.Open(reader));
        Assert.True(reader.Disposed);
    }

    [Fact]
    public void BackendReadFailureIsPropagatedAndClosesReader()
    {
        var reader = new FakeReader { FailRead = 0x20 };
        var error = Assert.Throws<IOException>(() => HostSession.Open(reader));
        Assert.Equal("read failed", error.Message);
        Assert.True(reader.Disposed);
    }

    [Fact]
    public void InvalidDescriptorStopsDiscoveryBeforeReadingChannelInfo()
    {
        var reader = new FakeReader { InvalidDescriptor = true };
        Assert.Throws<OhbpFormatException>(() => HostSession.Open(reader));
        Assert.Equal(new byte[] { 1 }, reader.Reads);
        Assert.True(reader.Disposed);
    }

    [Fact]
    public void ReportsRebootingButRejectsInvalidSystemStatus()
    {
        var reader = new FakeReader();
        reader.Reports[0x02][1] = 1;
        using var session = HostSession.Open(reader);
        Assert.Equal(SystemResetStatus.Rebooting, session.ReadSystemStatus());
        reader.Reports[0x02][1] = 2;
        Assert.Throws<OhbpFormatException>(() => session.ReadSystemStatus());
    }
}
