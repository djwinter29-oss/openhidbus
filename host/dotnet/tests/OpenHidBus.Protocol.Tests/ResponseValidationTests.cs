using OpenHidBus.Protocol;

namespace OpenHidBus.Protocol.Tests;

/// <summary>Responses the host must reject although their framing looks plausible.</summary>
public class ResponseValidationTests
{
    private static byte[] Report(string hex) => Convert.FromHexString(hex.PadRight(128, '0'));

    // Write-read of register 0x10 at address 0x50, seq 0x34 epoch 0, two bytes read.
    private static readonly byte[] WriteRead = Report("21340020500001000200" + "10");

    // SPI 1 full-duplex exchange: mode 3, LSB first, active-high select 1, two bytes.
    private static readonly byte[] SpiRequest = Report("430200403f0102009f00");

    // SPI 1 write-only and read-only exchanges of two bytes; 0xff is the fill byte.
    private static readonly byte[] SpiWriteOnly = Report("430300401f0102009f00");
    private static readonly byte[] SpiReadOnly = Report("430400402f010200ff");

    [Theory]
    [InlineData("21350000500001000200abcd")] // wrong seq
    [InlineData("21340100500001000200abcd")] // wrong epoch
    [InlineData("21340000510001000200abcd")] // address not echoed
    [InlineData("21340000500001000200abcdee")] // byte after the read data
    [InlineData("21340000500001000100ab")] // OK with short read
    [InlineData("21340001500001000000")] // pre-execution error with progress
    [InlineData("2134000b500000000000")] // unassigned status
    [InlineData("21340010500001000100")] // ADDRESS_NACK with read progress
    [InlineData("21340011500001000000")] // DATA_NACK after every write byte
    [InlineData("21340013500000000100")] // read progress before the write completed
    [InlineData("21340013500001000300")] // read progress above the request
    [InlineData("21340013500001000000ab")] // error response carrying data
    public void I2cRejects(string response) =>
        Assert.Throws<OhbpFormatException>(() => I2cTransfer.ValidateResponse(WriteRead, Report(response)));

    [Theory]
    [InlineData("21340010500000000000", OhbpStatus.AddressNack)] // write address NACKed
    [InlineData("21340010500001000000", OhbpStatus.AddressNack)] // read address NACKed after Sr
    [InlineData("21340011500000000000", OhbpStatus.DataNack)] // register byte NACKed
    [InlineData("213400145000ffff0000", OhbpStatus.BusError)]
    public void I2cAccepts(string response, OhbpStatus status) =>
        Assert.Equal(status, I2cTransfer.ValidateResponse(WriteRead, Report(response)));

    [Theory]
    [InlineData(0x50, false, (ushort)0x0050)]
    [InlineData(0x2ab, true, (ushort)0x82ab)]
    public void EncodesAddress(int address, bool tenBit, ushort expected) =>
        Assert.Equal(expected, I2cTransfer.EncodeAddress(address, tenBit));

    [Theory]
    [InlineData(0x07, false)]
    [InlineData(0x78, false)]
    [InlineData(0x400, true)]
    public void RejectsUnencodableAddress(int address, bool tenBit) =>
        Assert.Throws<ArgumentOutOfRangeException>(() => I2cTransfer.EncodeAddress(address, tenBit));

    [Theory]
    [InlineData("430200000701020000ef")] // flags not echoed
    [InlineData("430200003f00020000ef")] // select not echoed
    [InlineData("430200073f010000")] // BUS_BUSY is impossible on SPI
    [InlineData("430200103f010000")] // ADDRESS_NACK is impossible on SPI
    [InlineData("430200133f010300")] // progress above the request
    [InlineData("430200043f010100")] // pre-execution error with progress
    public void SpiRejects(string response) =>
        Assert.Throws<OhbpFormatException>(() => SpiExchange.ValidateResponse(SpiRequest, Report(response)));

    [Fact]
    public void SpiOkBodyFollowsRx()
    {
        Assert.Equal(OhbpStatus.Ok, SpiExchange.ValidateResponse(SpiWriteOnly, Report("430300001f010200")));
        Assert.Throws<OhbpFormatException>(() =>
            SpiExchange.ValidateResponse(SpiWriteOnly, Report("430300001f010200ab")));
        Assert.Equal(OhbpStatus.Ok, SpiExchange.ValidateResponse(SpiReadOnly, Report("430400002f0102001200")));
        Assert.Throws<OhbpFormatException>(() =>
            SpiExchange.ValidateResponse(SpiReadOnly, Report("430400002f010200123456")));
    }

    [Fact]
    public void TransactionIdBindsSeqToEpoch()
    {
        Assert.Equal((ushort)0x0401, TransactionId.Compose(1, 4));
        Assert.Throws<ArgumentOutOfRangeException>(() => TransactionId.Compose(0, 4));
        Assert.Equal((byte)1, TransactionId.NextSeq(0));
        Assert.Equal((byte)1, TransactionId.NextSeq(255));
        Assert.Equal((byte)0x34, TransactionId.Seq(WriteRead));
        Assert.Equal((byte)0, TransactionId.Epoch(WriteRead));
    }

    [Fact]
    public void I2cInfoNewerMinorStillRejectsUnknownTopology()
    {
        var info = Report("20020020002000e80300000000a08601000f02");
        Assert.Throws<OhbpFormatException>(() => I2cInfo.Parse(info, 0x20, newerMinor: true));
    }
}
