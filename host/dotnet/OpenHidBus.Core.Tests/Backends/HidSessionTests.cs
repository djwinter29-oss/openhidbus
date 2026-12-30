// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using System.Diagnostics;
using OpenHidBus.Host;
using OpenHidBus.HidSharp;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class HidSessionTests
{
    private static readonly CooperativeOwnershipAssurance Assured = new(true, true, true, true);

    private sealed class Reader(byte[] identity, byte status, bool failDispose = false) : IFeatureReportReader
    {
        internal bool Disposed { get; private set; }
        internal Action? OnStatusRead { get; set; }
        internal Action? OnIdentityRead { get; set; }
        internal int ReadCount;
        internal TaskCompletionSource DisposedSignal { get; } =
            new(TaskCreationOptions.RunContinuationsAsynchronously);

        public byte[] ReadFeatureReport(byte reportId)
        {
            Interlocked.Increment(ref ReadCount);
            if (reportId == 1) OnIdentityRead?.Invoke();
            if (reportId == 2) OnStatusRead?.Invoke();
            return reportId switch
            {
                1 => identity.ToArray(),
                2 => [2, status, .. new byte[62]],
                _ => throw new OhbpFormatException("channel INFO is not supplied"),
            };
        }

        public void ValidateDeclaredReports(DeviceIdentity identity) { }
        public void Dispose()
        {
            Disposed = true;
            DisposedSignal.TrySetResult();
            if (failDispose) throw new IOException("reader cleanup failed");
        }
    }

    private static byte[] IdentityReport(ushort sessionId)
    {
        string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
        using var document = JsonDocument.Parse(File.ReadAllText(path));
        byte[] report = Convert.FromHexString(
            document.RootElement.GetProperty("identity").GetProperty("report").GetString()!);
        report[6] = (byte)sessionId;
        report[7] = (byte)(sessionId >> 8);
        return report;
    }

    private static HostSession Session(ushort sessionId, byte status = 0) =>
        HostSession.Open(new Reader(IdentityReport(sessionId), status));

    private static SystemResetOutcome Outcome(bool accepted = true) =>
        new(DeviceIdentity.Parse(IdentityReport(0x1111)), accepted ? null : new IOException("lost"), 1, null);

    private static void ObserveTimeout(TimeoutException error)
    {
        if (error is ResetRediscoveryTimeoutException pending)
            Assert.ThrowsAny<TimeoutException>(() => pending.Completion.WaitAsync(TimeSpan.FromSeconds(5)).GetAwaiter().GetResult());
    }

    [Fact]
    public void FollowsAChangedPathOnlyForTheSoleCandidateAndConfirmsANewSession()
    {
        var opened = new List<string>();
        using var session = HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromSeconds(5),
            () => ["new"], path => { opened.Add(path); return Session(0x2222); });
        Assert.Equal(["new"], opened);
        Assert.Equal(0x2222, session.Identity.SessionId);
    }

    [Fact]
    public void PrefersThePriorPathAndRetriesUntilTheAdapterIsReady()
    {
        var opened = new List<string>();
        using var session = HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromSeconds(5),
            () => ["other", "old"],
            path => { opened.Add(path); return Session(0x2222, status: opened.Count == 1 ? (byte)1 : (byte)0); });
        Assert.Equal(["old", "old"], opened);
    }

    [Fact]
    public void RefusesAmbiguousCandidatesAnUnchangedSessionAndUnknownAcceptance()
    {
        var opened = new List<string>();
        var ambiguous = Assert.ThrowsAny<TimeoutException>(() => HidSession.OpenAfterSystemReset(Outcome(), "old",
            TimeSpan.FromSeconds(1), () => ["a", "b"], path => { opened.Add(path); return Session(0x2222); }));
        Assert.IsType<IOException>(ambiguous.InnerException);
        ObserveTimeout(ambiguous);
        Assert.Empty(opened);
        var unchanged = Assert.ThrowsAny<TimeoutException>(() => HidSession.OpenAfterSystemReset(Outcome(), "old",
            TimeSpan.FromSeconds(1), () => ["old"], _ => Session(0x1111)));
        Assert.Contains("prior session ID", unchanged.InnerException!.Message);
        ObserveTimeout(unchanged);
        Assert.Throws<InvalidOperationException>(() => HidSession.OpenAfterSystemReset(Outcome(accepted: false),
            "old", TimeSpan.FromSeconds(1), () => ["old"], _ => Session(0x2222)));
    }

    [Fact]
    public void RediscoveryDoesNotOpenCandidatesReturnedAfterDeadline()
    {
        bool opened = false;
        var error = Assert.ThrowsAny<TimeoutException>(() => HidSession.OpenAfterSystemReset(Outcome(), "old",
            TimeSpan.FromMilliseconds(100), () => { Thread.Sleep(200); return ["old"]; },
            _ => { opened = true; return Session(0x2222); }));
        ObserveTimeout(error);
        Assert.False(opened);
    }

    [Fact]
    public void RediscoveryRejectsAndClosesSessionOpenedAfterDeadline()
    {
        var reader = new Reader(IdentityReport(0x2222), 0);
        var error = Assert.ThrowsAny<TimeoutException>(() => HidSession.OpenAfterSystemReset(Outcome(), "old",
            TimeSpan.FromMilliseconds(100), () => ["old"], _ =>
            {
                var session = HostSession.Open(reader);
                Thread.Sleep(200);
                return session;
            }));
        ObserveTimeout(error);
        Assert.True(reader.Disposed);
    }

    [Fact]
    public void RediscoveryRejectsAndClosesSessionWhenStatusReturnsAfterDeadline()
    {
        var reader = new Reader(IdentityReport(0x2222), 0)
        {
            OnStatusRead = () => Thread.Sleep(200)
        };
        var error = Assert.ThrowsAny<TimeoutException>(() => HidSession.OpenAfterSystemReset(Outcome(), "old",
            TimeSpan.FromMilliseconds(100), () => ["old"], _ => HostSession.Open(reader)));
        ObserveTimeout(error);
        Assert.True(reader.Disposed);
    }

    [Fact]
    public void GuardedRecoveryKeepsFenceWhenOpeningFinishesAfterDeadline()
    {
        string path = Path.Combine(Path.GetTempPath(), "openhidbus-" + Guid.NewGuid().ToString("N"));
        try
        {
            using (var guard = CooperativeOwnership.Initialize(path, Assured))
            {
                using (HostSession.Open(new Reader(IdentityReport(0x1111), 0), guard)) { }
                var reader = new Reader(IdentityReport(0x2222), 0);
                var error = Assert.ThrowsAny<TimeoutException>(() => HidSession.BeginResetRecovery(Outcome(), "old",
                    TimeSpan.FromMilliseconds(100), guard, () => ["old"], (_, reservation) =>
                    {
                        reservation.Attach();
                        var session = HostSession.OpenAttached(reader, guard);
                        Thread.Sleep(200);
                        return session;
                    }));
                ObserveTimeout(error);
                Assert.True(reader.Disposed);
                Assert.Throws<InvalidOperationException>(() =>
                    HostSession.Open(new Reader(IdentityReport(0x2222), 0), guard));
            }
            Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(path));
        }
        finally { File.Delete(path); }
    }

    [Fact]
    public void BlockedDiscoveryReturnsAtDeadlineAndDoesNotOpenLateCandidate()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        bool opened = false;
        var clock = Stopwatch.StartNew();
        ResetRediscoveryTimeoutException error;
        try
        {
            error = Assert.Throws<ResetRediscoveryTimeoutException>(() =>
                HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromMilliseconds(200),
                    () => { entered.Set(); release.Wait(); return ["old"]; },
                    _ => { opened = true; return Session(0x2222); }));
            Assert.True(entered.IsSet);
            Assert.True(clock.Elapsed < TimeSpan.FromSeconds(2));
            Assert.False(error.Completion.IsCompleted);
        }
        finally { release.Set(); }
        ObserveTimeout(error);
        Assert.False(opened);
    }

    [Fact]
    public void BlockedGuardedOpenRetainsFenceAndReportsLateCleanupFailure()
    {
        string path = Path.Combine(Path.GetTempPath(), "openhidbus-" + Guid.NewGuid().ToString("N"));
        using var release = new ManualResetEventSlim();
        try
        {
            using (var guard = CooperativeOwnership.Initialize(path, Assured))
            {
                using (HostSession.Open(new Reader(IdentityReport(0x1111), 0), guard)) { }
                var reader = new Reader(IdentityReport(0x2222), 0, failDispose: true);
                ResetRediscoveryTimeoutException error;
                try
                {
                    error = Assert.Throws<ResetRediscoveryTimeoutException>(() =>
                        HidSession.BeginResetRecovery(Outcome(), "old", TimeSpan.FromMilliseconds(200),
                            guard, () => ["old"], (_, reservation) =>
                            {
                                reservation.Attach();
                                var session = HostSession.OpenAttached(reader, guard);
                                release.Wait();
                                return session;
                            }));
                    guard.Dispose();
                    Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(path));
                    Assert.False(error.Completion.IsCompleted);
                }
                finally { release.Set(); }
                var late = Assert.Throws<AggregateException>(() =>
                    error.Completion.WaitAsync(TimeSpan.FromSeconds(5)).GetAwaiter().GetResult());
                Assert.Contains("reader cleanup failed", late.ToString());
                Assert.True(reader.Disposed);
            }
            Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(path));
        }
        finally { release.Set(); File.Delete(path); }
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task BlockedStatusReadRetainsGuardUntilDeferredCleanup(bool failDispose)
    {
        string path = Path.Combine(Path.GetTempPath(), "openhidbus-" + Guid.NewGuid().ToString("N"));
        using var release = new ManualResetEventSlim();
        try
        {
            using (var guard = CooperativeOwnership.Initialize(path, Assured))
            {
                using (HostSession.Open(new Reader(IdentityReport(0x1111), 0), guard)) { }
                var reader = new Reader(IdentityReport(0x2222), 0, failDispose);
                try
                {
                    var error = Assert.Throws<ResetRediscoveryTimeoutException>(() =>
                        HidSession.BeginResetRecovery(Outcome(), "old", TimeSpan.FromMilliseconds(200),
                            guard, () => ["old"], (_, reservation) =>
                            {
                                reservation.Attach();
                                var session = HostSession.OpenAttached(reader, guard);
                                reader.OnStatusRead = () => release.Wait();
                                return session;
                            }));
                    guard.Dispose();
                    Assert.False(reader.Disposed);
                    Assert.False(error.Completion.IsCompleted);
                    Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(path));
                    release.Set();
                    if (failDispose)
                    {
                        var failure = await Assert.ThrowsAsync<AggregateException>(async () =>
                            await error.Completion.WaitAsync(TimeSpan.FromSeconds(5)));
                        Assert.Contains("reader cleanup failed", failure.ToString());
                    }
                    else
                        ObserveTimeout(error);
                }
                finally { release.Set(); }
                await reader.DisposedSignal.Task.WaitAsync(TimeSpan.FromSeconds(5));
            }
            Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(path));
        }
        finally { release.Set(); File.Delete(path); }
    }

    [Fact]
    public void ExpiredRediscoveryOpenDoesNotReadFeatureReports()
    {
        var reader = new Reader(IdentityReport(0x2222), 0);
        Assert.Throws<TimeoutException>(() =>
            HostSession.OpenForRediscovery(reader, null, Environment.TickCount64 - 1));
        Assert.True(reader.Disposed);
        Assert.Equal(0, reader.ReadCount);
    }

    [Fact]
    public async Task BlockedInitialFeatureReadRetainsWorkerAndReportsCleanupFailure()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        var reader = new Reader(IdentityReport(0x2222), 0, failDispose: true)
        {
            OnIdentityRead = () => { entered.Set(); release.Wait(); }
        };
        try
        {
            var error = Assert.Throws<ResetRediscoveryTimeoutException>(() =>
                ResetRediscoveryOperation.Run(TimeSpan.FromMilliseconds(200),
                    (deadline, _) => HostSession.OpenForRediscovery(reader, null, deadline), null));
            Assert.True(entered.IsSet);
            Assert.False(error.Completion.IsCompleted);
            release.Set();
            var failure = await Assert.ThrowsAsync<AggregateException>(async () =>
                await error.Completion.WaitAsync(TimeSpan.FromSeconds(5)));
            Assert.Contains("reader cleanup failed", failure.ToString());
            Assert.Equal(1, reader.ReadCount);
        }
        finally { release.Set(); }
    }

    [Fact]
    public async Task LateFeatureAndCleanupFailuresAreBothObservable()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        var reader = new Reader(IdentityReport(0x2222), 0, failDispose: true)
        {
            OnIdentityRead = () =>
            {
                entered.Set();
                release.Wait();
                throw new IOException("late feature failure");
            }
        };
        try
        {
            var error = Assert.Throws<ResetRediscoveryTimeoutException>(() =>
                ResetRediscoveryOperation.Run(TimeSpan.FromMilliseconds(200),
                    (deadline, _) => HostSession.OpenForRediscovery(reader, null, deadline), null));
            Assert.True(entered.IsSet);
            release.Set();
            var failure = await Assert.ThrowsAsync<AggregateException>(async () =>
                await error.Completion.WaitAsync(TimeSpan.FromSeconds(5)));
            Assert.Contains("late feature failure", failure.ToString());
            Assert.Contains("reader cleanup failed", failure.ToString());
        }
        finally { release.Set(); }
    }

    [Fact]
    public void BlockedRediscoveryWorkersExhaustBoundedCapacity()
    {
        using var release = new ManualResetEventSlim();
        var pending = new List<ResetRediscoveryTimeoutException>();
        try
        {
            for (int i = 0; i < 4; i++)
            {
                using var entered = new ManualResetEventSlim();
                var error = Assert.Throws<ResetRediscoveryTimeoutException>(() =>
                    HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromMilliseconds(200),
                        () => { entered.Set(); release.Wait(); return ["old"]; }, _ => Session(0x2222)));
                pending.Add(error);
                Assert.True(entered.IsSet);
            }
            var exhausted = Assert.Throws<InvalidOperationException>(() =>
                HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromSeconds(1),
                    () => ["old"], _ => Session(0x2222)));
            Assert.Contains("capacity", exhausted.Message);
        }
        finally { release.Set(); }
        foreach (var error in pending) ObserveTimeout(error);
        using var session = HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromSeconds(2),
            () => ["old"], _ => Session(0x2222));
    }

    [Fact]
    public async Task LateSuccessfulWorkerResultIsClosedAndNotPublished()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        var reader = new Reader(IdentityReport(0x2222), 0);
        ResetRediscoveryTimeoutException error;
        try
        {
            error = Assert.Throws<ResetRediscoveryTimeoutException>(() =>
                ResetRediscoveryOperation.Run(TimeSpan.FromMilliseconds(200), (_, _) =>
                {
                    var session = HostSession.Open(reader);
                    entered.Set();
                    release.Wait();
                    return session;
                }, null));
            Assert.True(entered.IsSet);
        }
        finally { release.Set(); }
        await error.Completion.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.True(reader.Disposed);
    }

    [Fact]
    public async Task InterruptedWaitRetainsWorkerAndClosesItsLateSession()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        var reader = new Reader(IdentityReport(0x2222), 0);
        var outcome = new TaskCompletionSource<ResetRediscoveryInterruptedException>(
            TaskCreationOptions.RunContinuationsAsynchronously);
        var caller = new Thread(() =>
        {
            try
            {
                using var session = ResetRediscoveryOperation.Run(TimeSpan.FromSeconds(10), (_, _) =>
                {
                    var opened = HostSession.Open(reader);
                    entered.Set();
                    release.Wait();
                    return opened;
                }, null);
                outcome.TrySetException(new InvalidOperationException("Rediscovery unexpectedly completed"));
            }
            catch (ResetRediscoveryInterruptedException error) { outcome.TrySetResult(error); }
            catch (Exception error) { outcome.TrySetException(error); }
        }) { IsBackground = true };
        caller.Start();
        try
        {
            Assert.True(entered.Wait(TimeSpan.FromSeconds(5)));
            caller.Interrupt();
            var interrupted = await outcome.Task.WaitAsync(TimeSpan.FromSeconds(5));
            Assert.False(interrupted.Completion.IsCompleted);
            release.Set();
            await interrupted.Completion.WaitAsync(TimeSpan.FromSeconds(5));
            Assert.True(reader.Disposed);
        }
        finally { release.Set(); }
    }

    [Fact]
    public void GuardedRediscoveryRetainsReservationThroughRetriesAndReturningSession()
    {
        string path = Path.Combine(Path.GetTempPath(), "openhidbus-" + Guid.NewGuid().ToString("N"));
        try
        {
            using var guard = CooperativeOwnership.Initialize(path, Assured);
            using (HostSession.Open(new Reader(IdentityReport(0x1111), 0), guard)) { }
            int attempts = 0;
            using (var session = HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromSeconds(5),
                guard, Assured, () => ["old"], (_, reservation) =>
                {
                    Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(path));
                    Assert.Throws<InvalidOperationException>(() => guard.Release(Assured));
                    Assert.Throws<InvalidOperationException>(() =>
                        HostSession.Open(new Reader(IdentityReport(0x2222), 0), guard));
                    reservation.Attach();
                    attempts++;
                    return HostSession.OpenAttached(new Reader(IdentityReport(0x2222),
                        attempts == 1 ? (byte)1 : (byte)0), guard);
                }))
            {
                Assert.Equal(2, attempts);
                Assert.Equal(0x2222, session.Identity.SessionId);
                Assert.Throws<InvalidOperationException>(() => guard.Release(Assured));
                Assert.Throws<InvalidOperationException>(() => session.I2c(0));
            }
            guard.Release(Assured);
        }
        finally { File.Delete(path); }
    }

    [Fact]
    public void GuardedRediscoveryFailureLeavesFenceAndRequiresNewAuthorization()
    {
        string path = Path.Combine(Path.GetTempPath(), "openhidbus-" + Guid.NewGuid().ToString("N"));
        try
        {
            using (var guard = CooperativeOwnership.Initialize(path, Assured))
            {
                using (HostSession.Open(new Reader(IdentityReport(0x1111), 0), guard)) { }
                Assert.Throws<InvalidOperationException>(() =>
                    HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromSeconds(1),
                        guard, Assured with { NoUnresolvedReset = false }, () => ["old"],
                        (_, _) => throw new InvalidOperationException("unexpected open")));
                var error = Assert.ThrowsAny<TimeoutException>(() =>
                    HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromMilliseconds(100),
                        guard, Assured, () => ["other", "another"],
                        (_, _) => throw new InvalidOperationException("unexpected open")));
                ObserveTimeout(error);
                Assert.Throws<InvalidOperationException>(() =>
                    HostSession.Open(new Reader(IdentityReport(0x2222), 0), guard));
            }
            Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(path));
        }
        finally { File.Delete(path); }
    }

    [Fact]
    public void GuardedRediscoveryPreservesValidationAndCleanupFailures()
    {
        string path = Path.Combine(Path.GetTempPath(), "openhidbus-" + Guid.NewGuid().ToString("N"));
        try
        {
            using var guard = CooperativeOwnership.Initialize(path, Assured);
            using (HostSession.Open(new Reader(IdentityReport(0x1111), 0), guard)) { }
            int attempts = 0;
            var error = Assert.Throws<AggregateException>(() =>
                HidSession.OpenAfterSystemReset(Outcome(), "old", TimeSpan.FromSeconds(1),
                    guard, Assured, () => ["old"], (_, reservation) =>
                    {
                        attempts++;
                        reservation.Attach();
                        return HostSession.OpenAttached(new Reader(IdentityReport(0x1111), 0,
                            failDispose: true), guard);
                    }));
            Assert.Equal(1, attempts);
            Assert.Contains("prior session ID", error.InnerExceptions[0].Message);
            Assert.Contains("reader cleanup failed", error.InnerExceptions[1].Message);
            Assert.Throws<InvalidOperationException>(() =>
                HostSession.Open(new Reader(IdentityReport(0x2222), 0), guard));
        }
        finally { File.Delete(path); }
    }

    [Fact]
    public void ReadOnlyRecoveryRequiresSafetyAndBoardContinuityBeforeSessionTransfer()
    {
        string path = Path.Combine(Path.GetTempPath(), "openhidbus-" + Guid.NewGuid().ToString("N"));
        try
        {
            using var guard = CooperativeOwnership.Initialize(path, Assured);
            using (HostSession.Open(new Reader(IdentityReport(0x1111), 0), guard)) { }
            using var recovery = HidSession.BeginResetRecovery(Outcome(), "old", TimeSpan.FromSeconds(1),
                guard, () => ["old"], (_, reservation) =>
                {
                    reservation.Attach();
                    return HostSession.OpenAttached(new Reader(IdentityReport(0x2222), 0), guard);
                });
            Assert.Equal(0x2222, recovery.Identity.SessionId);
            Assert.Equal(SystemResetStatus.Ready, recovery.ReadSystemStatus());
            Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(path));
            Assert.Throws<InvalidOperationException>(() =>
                recovery.Complete(new ResetRecoveryAssurance(Assured, false)));
            Assert.Throws<InvalidOperationException>(() =>
                recovery.Complete(new ResetRecoveryAssurance(Assured with { NoUnresolvedReset = false }, true)));
            Assert.Equal(SystemResetStatus.Ready, recovery.ReadSystemStatus());
            using (HostSession session = recovery.Complete(new ResetRecoveryAssurance(Assured, true)))
            {
                Assert.Throws<InvalidOperationException>(() => session.I2c(0));
                Assert.Throws<ObjectDisposedException>(() => recovery.ReadSystemStatus());
                Assert.Throws<ObjectDisposedException>(() =>
                    recovery.Complete(new ResetRecoveryAssurance(Assured, true)));
                Assert.Throws<InvalidOperationException>(() => guard.Release(Assured));
            }
            guard.Release(Assured);
        }
        finally { File.Delete(path); }
    }

    [Fact]
    public void AbandonedReadOnlyRecoveryKeepsThePersistentFence()
    {
        string path = Path.Combine(Path.GetTempPath(), "openhidbus-" + Guid.NewGuid().ToString("N"));
        try
        {
            using (var guard = CooperativeOwnership.Initialize(path, Assured))
            {
                using (HostSession.Open(new Reader(IdentityReport(0x1111), 0), guard)) { }
                using var recovery = HidSession.BeginResetRecovery(Outcome(), "old", TimeSpan.FromSeconds(1),
                    guard, () => ["old"], (_, reservation) =>
                    {
                        reservation.Attach();
                        return HostSession.OpenAttached(new Reader(IdentityReport(0x2222), 0), guard);
                    });
                guard.Dispose();
                Assert.Throws<ObjectDisposedException>(() =>
                    recovery.Complete(new ResetRecoveryAssurance(Assured, true)));
                Assert.Equal(SystemResetStatus.Ready, recovery.ReadSystemStatus());
                Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(path));
            }
            Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(path));
        }
        finally { File.Delete(path); }
    }
}
