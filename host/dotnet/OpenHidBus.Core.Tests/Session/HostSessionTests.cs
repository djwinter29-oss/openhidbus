// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class HostSessionTests
{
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
        var reader = new FakeFeatureReader();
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
        var reader = new FakeFeatureReader();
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
    public void FailedOpenClosesReaderAndPreservesBothErrors()
    {
        var reader = new FakeFeatureReader { FailDispose = true };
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
        var reader = new FakeFeatureReader();
        if (shortReport) reader.Reports[0x01] = reader.Reports[0x01][..63];
        else reader.Reports[0x01][0] = 0x02;

        Assert.Throws<OhbpFormatException>(() => HostSession.Open(reader));
        Assert.True(reader.Disposed);
    }

    [Fact]
    public void BackendReadFailureIsPropagatedAndClosesReader()
    {
        var reader = new FakeFeatureReader { FailRead = 0x20 };
        var error = Assert.Throws<IOException>(() => HostSession.Open(reader));
        Assert.Equal("read failed", error.Message);
        Assert.True(reader.Disposed);
    }

    [Fact]
    public void InvalidDescriptorStopsDiscoveryBeforeReadingChannelInfo()
    {
        var reader = new FakeFeatureReader { InvalidDescriptor = true };
        Assert.Throws<OhbpFormatException>(() => HostSession.Open(reader));
        Assert.Equal(new byte[] { 1 }, reader.Reads);
        Assert.True(reader.Disposed);
    }

}
