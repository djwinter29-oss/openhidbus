// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class AdapterInformationTests
{
    [Fact]
    public void ReadsAllInformationAndStatusLastWithoutWriting()
    {
        var reader = new FakeFeatureReader();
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
        var reader = new FakeFeatureReader();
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
        var reader = new FakeFeatureReader();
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
        var reader = new FakeFeatureReader();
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
        var reader = new FakeFeatureReader();
        using var session = HostSession.Open(reader);
        reader.Reports[0x22][4] = 43;
        Assert.Throws<SessionChangedException>(() => session.ReadI2cInfo(1));
        Assert.Throws<InvalidOperationException>(() => session.ReadSpiInfo(0));
    }

    [Fact]
    public void ReaderReportedInvalidInfoIsSkippedButTransportErrorsAreNot()
    {
        var reader = new FakeFeatureReader { InvalidReport = 0x20 };
        using var session = HostSession.Open(reader);
        Assert.Single(session.ReadInformation().UnavailableI2c);
        reader.InvalidReport = null;
        reader.FailRead = 0x20;
        Assert.Throws<IOException>(() => session.ReadInformation());
    }

    [Fact]
    public void ValidMismatchedInfoInvalidatesTheSession()
    {
        var reader = new FakeFeatureReader();
        using var session = HostSession.Open(reader);
        reader.Reports[0x40][4] = 43;
        Assert.Throws<SessionChangedException>(() => session.ReadInformation());
        Assert.Throws<InvalidOperationException>(() => session.ReadSystemStatus());
    }

    [Fact]
    public void ReportsRebootingButRejectsInvalidSystemStatus()
    {
        var reader = new FakeFeatureReader();
        reader.Reports[0x02][1] = 1;
        using var session = HostSession.Open(reader);
        Assert.Equal(SystemResetStatus.Rebooting, session.ReadSystemStatus());
        reader.Reports[0x02][1] = 2;
        Assert.Throws<OhbpFormatException>(() => session.ReadSystemStatus());
    }
}
