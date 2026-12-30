// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.HidSharp;
using OpenHidBus.Protocol;
using V1DeviceIdentity = OpenHidBus.Protocol.V1.DeviceIdentity;

namespace OpenHidBus.Core.Tests;

public class HidSessionTests
{
    private sealed class Reader(byte[] identity, byte status) : IFeatureReportReader
    {
        public byte[] ReadFeatureReport(byte reportId) => reportId switch
        {
            1 => identity.ToArray(),
            2 => [2, status, .. new byte[62]],
            _ => throw new OhbpFormatException("channel INFO is not supplied"),
        };

        public void ValidateDeclaredReports(V1DeviceIdentity identity) { }
        public void Dispose() { }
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
        new(V1DeviceIdentity.Parse(IdentityReport(0x1111)), accepted ? null : new IOException("lost"), 1, null);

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
        var ambiguous = Assert.Throws<TimeoutException>(() => HidSession.OpenAfterSystemReset(Outcome(), "old",
            TimeSpan.FromMilliseconds(100), () => ["a", "b"], path => { opened.Add(path); return Session(0x2222); }));
        Assert.IsType<IOException>(ambiguous.InnerException);
        Assert.Empty(opened);
        var unchanged = Assert.Throws<TimeoutException>(() => HidSession.OpenAfterSystemReset(Outcome(), "old",
            TimeSpan.FromMilliseconds(100), () => ["old"], _ => Session(0x1111)));
        Assert.Contains("prior session ID", unchanged.InnerException!.Message);
        Assert.Throws<InvalidOperationException>(() => HidSession.OpenAfterSystemReset(Outcome(accepted: false),
            "old", TimeSpan.FromSeconds(1), () => ["old"], _ => Session(0x2222)));
    }
}
