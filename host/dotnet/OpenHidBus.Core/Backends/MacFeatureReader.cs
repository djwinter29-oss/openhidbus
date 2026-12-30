// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Runtime.InteropServices;
using HidSharp;
using HidSharp.Reports;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.HidSharp;

/// <summary>Feature-only macOS IOKit reader with a returned report length.</summary>
internal sealed class MacFeatureReader(
    ReportDescriptor descriptor, Func<byte[], int> getFeature, Action close) : IFeatureReportReader
{
    private const string IOKit = "/System/Library/Frameworks/IOKit.framework/IOKit";
    private const string CoreFoundation = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation";
    private readonly ReportDescriptor _descriptor = descriptor;
    private readonly Func<byte[], int> _getFeature = getFeature;
    private readonly Action _close = close;
    private int _disposed;

    internal static MacFeatureReader Open(HidDevice device, Action? checkDeadline = null)
    {
        ArgumentNullException.ThrowIfNull(device);
        if (!OperatingSystem.IsMacOS())
            throw new PlatformNotSupportedException("IOKit Feature reads require macOS");
        checkDeadline?.Invoke();
        string path = device.DevicePath;
        checkDeadline?.Invoke();
        if (string.IsNullOrEmpty(path) || path.IndexOf('\0') >= 0)
            throw new IOException("Selected HID interface has no usable registry path");

        uint service = IORegistryEntryFromPath(0, path);
        if (service == 0) throw new IOException("Selected HID registry entry is unavailable");
        IntPtr handle = IntPtr.Zero;
        bool opened = false;
        try
        {
            checkDeadline?.Invoke();
            byte[] raw = ReadDescriptor(service);
            checkDeadline?.Invoke();
            var descriptor = new ReportDescriptor(raw);
            byte[] discovered = device.GetRawReportDescriptor();
            checkDeadline?.Invoke();
            if (!raw.AsSpan().SequenceEqual(discovered) || !HidDiscovery.IsCandidate(descriptor))
                throw new IOException("Selected HID interface changed or no longer matches OHBP");
            handle = IOHIDDeviceCreate(IntPtr.Zero, service);
            if (handle == IntPtr.Zero) throw new IOException("Cannot create the selected HID device");
            checkDeadline?.Invoke();
            int result = IOHIDDeviceOpen(handle, 0);
            if (result != 0) throw NativeError("open", result);
            opened = true;
            checkDeadline?.Invoke();
            IntPtr owned = handle;
            var reader = new MacFeatureReader(descriptor, report => GetFeature(owned, report),
                () => Close(owned, true));
            handle = IntPtr.Zero;
            return reader;
        }
        catch (Exception error)
        {
            if (handle != IntPtr.Zero)
            {
                try { Close(handle, opened); }
                catch (Exception cleanup) { throw new AggregateException("Feature open and cleanup failed", error, cleanup); }
            }
            throw;
        }
        finally { IOObjectRelease(service); }
    }

    public byte[] ReadFeatureReport(byte reportId)
    {
        ObjectDisposedException.ThrowIf(Volatile.Read(ref _disposed) != 0, this);
        return FeatureReportReader.ReadCounted(reportId, _getFeature);
    }

    public void ValidateDeclaredReports(DeviceIdentity identity) =>
        HidDiscovery.ValidateDescriptor(_descriptor, identity);

    public void Dispose()
    {
        if (Interlocked.Exchange(ref _disposed, 1) == 0) _close();
    }

    private static int GetFeature(IntPtr device, byte[] report)
    {
        nint length = report.Length;
        int result = IOHIDDeviceGetReport(device, 2, report[0], report, ref length);
        if (result != 0) throw NativeError("Feature read", result);
        return checked((int)length);
    }

    private static byte[] ReadDescriptor(uint service)
    {
        IntPtr key = CFStringCreateWithCString(IntPtr.Zero, "ReportDescriptor", 0x08000100);
        if (key == IntPtr.Zero) throw new IOException("Cannot create the HID descriptor property key");
        IntPtr property = IntPtr.Zero;
        try
        {
            property = IORegistryEntryCreateCFProperty(service, key, IntPtr.Zero, 0);
            if (property == IntPtr.Zero || CFGetTypeID(property) != CFDataGetTypeID())
                throw new IOException("Selected HID interface has no report descriptor");
            nint length = CFDataGetLength(property);
            if (length is < 1 or > 4095) throw new IOException("Invalid HID report descriptor size");
            byte[] raw = new byte[(int)length];
            IntPtr data = CFDataGetBytePtr(property);
            if (data == IntPtr.Zero) throw new IOException("HID report descriptor data is unavailable");
            Marshal.Copy(data, raw, 0, raw.Length);
            return raw;
        }
        finally
        {
            if (property != IntPtr.Zero) CFRelease(property);
            CFRelease(key);
        }
    }

    private static void Close(IntPtr device, bool opened)
    {
        int result = 0;
        try { if (opened) result = IOHIDDeviceClose(device, 0); }
        finally { CFRelease(device); }
        if (result != 0) throw NativeError("close", result);
    }

    private static IOException NativeError(string operation, int result) =>
        new($"IOKit HID {operation} failed (0x{unchecked((uint)result):x8})");

    [DllImport(IOKit)]
    private static extern uint IORegistryEntryFromPath(uint mainPort, [MarshalAs(UnmanagedType.LPUTF8Str)] string path);

    [DllImport(IOKit)]
    private static extern int IOObjectRelease(uint obj);

    [DllImport(IOKit)]
    private static extern IntPtr IORegistryEntryCreateCFProperty(uint entry, IntPtr key, IntPtr allocator, uint options);

    [DllImport(IOKit)]
    private static extern IntPtr IOHIDDeviceCreate(IntPtr allocator, uint service);

    [DllImport(IOKit)]
    private static extern int IOHIDDeviceOpen(IntPtr device, uint options);

    [DllImport(IOKit)]
    private static extern int IOHIDDeviceClose(IntPtr device, uint options);

    [DllImport(IOKit)]
    private static extern int IOHIDDeviceGetReport(IntPtr device, int reportType, nint reportId,
        [In, Out] byte[] report, ref nint reportLength);

    [DllImport(CoreFoundation)]
    private static extern IntPtr CFStringCreateWithCString(IntPtr allocator,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string value, uint encoding);

    [DllImport(CoreFoundation)]
    private static extern nuint CFGetTypeID(IntPtr value);

    [DllImport(CoreFoundation)]
    private static extern nuint CFDataGetTypeID();

    [DllImport(CoreFoundation)]
    private static extern nint CFDataGetLength(IntPtr data);

    [DllImport(CoreFoundation)]
    private static extern IntPtr CFDataGetBytePtr(IntPtr data);

    [DllImport(CoreFoundation)]
    private static extern void CFRelease(IntPtr value);
}
