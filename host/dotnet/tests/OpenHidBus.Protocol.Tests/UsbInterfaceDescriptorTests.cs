// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using OpenHidBus.HidSharp;
using OpenHidBus.Protocol;

namespace OpenHidBus.Protocol.Tests;

public class UsbInterfaceDescriptorTests
{
    private static byte[] Configuration() =>
    [
        9, 2, 32, 0, 1, 1, 0, 0x80, 50,
        9, 4, 0, 0, 2, 3, 0, 0, 0,
        7, 5, 0x81, 3, 64, 0, 1,
        7, 5, 0x01, 3, 64, 0, 1
    ];

    [Fact]
    public void ValidatesTheSelectedInterfaceWithinACompositeConfiguration()
    {
        byte[] source = Configuration();
        byte[] composite =
        [
            .. source[..9],
            9, 4, 1, 0, 1, 0xff, 0, 0, 0,
            7, 5, 0x82, 2, 64, 0, 1,
            .. source[9..]
        ];
        BinaryPrimitives.WriteUInt16LittleEndian(composite.AsSpan(2), (ushort)composite.Length);
        composite[4] = 2;
        var result = UsbInterfaceDescriptor.Validate(composite, 0, 0, UsbSpeed.Full);
        Assert.Equal(0x81, result.Input);
        Assert.Equal(1, result.Output);
        Assert.Equal(TimeSpan.FromMilliseconds(1), result.MaximumPollingInterval);
    }

    [Theory]
    [InlineData(1, 1250)]
    [InlineData(2, 2500)]
    [InlineData(3, 5000)]
    [InlineData(4, 10000)]
    public void ComputesHighSpeedPollingIntervals(byte interval, long expectedTicks)
    {
        byte[] descriptor = Configuration();
        descriptor[24] = interval;
        descriptor[31] = interval;
        var endpoints = UsbInterfaceDescriptor.Validate(descriptor, 0, 0, UsbSpeed.High);
        Assert.Equal(TimeSpan.FromTicks(expectedTicks), endpoints.MaximumPollingInterval);
    }

    [Theory]
    [InlineData(13, 1)]
    [InlineData(14, 2)]
    [InlineData(15, 1)]
    [InlineData(16, 1)]
    [InlineData(20, 0x80)]
    [InlineData(21, 2)]
    [InlineData(22, 63)]
    [InlineData(24, 2)]
    [InlineData(27, 0x81)]
    [InlineData(29, 65)]
    public void RejectsMismatchedInterfaceOrEndpointProperties(int offset, byte value)
    {
        byte[] descriptor = Configuration();
        descriptor[offset] = value;
        Assert.Throws<OhbpFormatException>(() =>
            UsbInterfaceDescriptor.Validate(descriptor, 0, 0, UsbSpeed.Full));
    }

    [Fact]
    public void RejectsMalformedDescriptorsAndMissingAlternateSetting()
    {
        byte[] descriptor = Configuration();
        descriptor[18] = 0;
        Assert.Throws<OhbpFormatException>(() =>
            UsbInterfaceDescriptor.Validate(descriptor, 0, 0, UsbSpeed.Full));
        descriptor = Configuration();
        descriptor[2]--;
        Assert.Throws<OhbpFormatException>(() =>
            UsbInterfaceDescriptor.Validate(descriptor, 0, 0, UsbSpeed.Full));
        descriptor = Configuration();
        Assert.Throws<OhbpFormatException>(() =>
            UsbInterfaceDescriptor.Validate(descriptor, 0, 1, UsbSpeed.Full));
    }
}
