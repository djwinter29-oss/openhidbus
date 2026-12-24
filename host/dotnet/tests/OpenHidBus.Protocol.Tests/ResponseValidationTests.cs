using OpenHidBus.Protocol;

namespace OpenHidBus.Protocol.Tests;

/// <summary>Responses the host must reject although their framing looks plausible.</summary>
public class ResponseValidationTests
{
    private static byte[] Report(string hex) => Convert.FromHexString(hex.PadRight(128, '0'));

    // Write-read of register 0x10 at address 0x50, ID 0x1234, two bytes read.
    private static readonly byte[] WriteRead = Report("21341215500001000200" + "10");

    // SPI 1 exchange: mode 3, LSB first, active-high select 1, two bytes.
    private static readonly byte[] SpiRequest = Report("430200200f0102009f00");

    [Theory]
    [InlineData("21351200500001000200abcd")] // wrong ID
    [InlineData("21341200510001000200abcd")] // address not echoed
    [InlineData("21341200500001000200abcdee")] // byte after the read data
    [InlineData("21341200500001000100ab")] // OK with short read
    [InlineData("21341201500001000000")] // pre-execution error with progress
    [InlineData("2134120b500000000000")] // unassigned status
    [InlineData("21341210500001000100")] // ADDRESS_NACK with read progress
    [InlineData("21341211500001000000")] // DATA_NACK after every write byte
    [InlineData("21341213500000000100")] // read progress before the write completed
    [InlineData("21341213500001000300")] // read progress above the request
    [InlineData("21341213500001000000ab")] // error response carrying data
    public void I2cRejects(string response) =>
        Assert.Throws<OhbpFormatException>(() => I2cTransfer.ValidateResponse(WriteRead, Report(response)));

    [Theory]
    [InlineData("21341210500000000000", OhbpStatus.AddressNack)] // write address NACKed
    [InlineData("21341210500001000000", OhbpStatus.AddressNack)] // read address NACKed after Sr
    [InlineData("21341211500000000000", OhbpStatus.DataNack)] // register byte NACKed
    [InlineData("213412145000ffff0000", OhbpStatus.BusError)]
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
    [InlineData("430200000f00020000ef")] // select not echoed
    [InlineData("430200070f010000")] // BUS_BUSY is impossible on SPI
    [InlineData("430200100f010000")] // ADDRESS_NACK is impossible on SPI
    [InlineData("430200130f010300")] // progress above the request
    [InlineData("430200040f010100")] // pre-execution error with progress
    public void SpiRejects(string response) =>
        Assert.Throws<OhbpFormatException>(() => SpiExchange.ValidateResponse(SpiRequest, Report(response)));

    [Fact]
    public void I2cInfoNewerMinorStillRejectsUnknownTopology()
    {
        var info = Report("20020020002000e803640000000f0200008300");
        Assert.Throws<OhbpFormatException>(() => I2cInfo.Parse(info, 0x20, newerMinor: true));
    }
}
