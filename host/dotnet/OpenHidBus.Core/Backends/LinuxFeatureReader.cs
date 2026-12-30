// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.ComponentModel;
using System.Runtime.InteropServices;
using HidSharp;
using HidSharp.Reports;
using Microsoft.Win32.SafeHandles;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.HidSharp;

/// <summary>Read-only Linux hidraw Feature access using the kernel's returned byte count.</summary>
internal sealed unsafe class LinuxFeatureReader(SafeFileHandle handle, ReportDescriptor descriptor) : IFeatureReportReader
{
    private const uint GetDescriptorSize = 0x80044801;
    private const uint GetDescriptor = 0x90044802;
    private const uint GetFeature = 0xc0404807;
    private const short PollErr = 0x8, PollHup = 0x10, PollNval = 0x20;
    private const int Eintr = 4;
    private readonly SafeFileHandle _handle = handle;
    private readonly ReportDescriptor _descriptor = descriptor;

    internal static LinuxFeatureReader Open(HidDevice device, Action? checkDeadline = null)
    {
        if (!OperatingSystem.IsLinux() || RuntimeInformation.ProcessArchitecture is not (Architecture.X64 or Architecture.Arm64))
            throw new PlatformNotSupportedException("Counted Feature reads require Linux x64 or arm64");
        checkDeadline?.Invoke();
        string path = device.GetFileSystemName();
        checkDeadline?.Invoke();
        if (string.IsNullOrEmpty(path))
            throw new IOException("Selected HID interface has no filesystem path");
        SafeFileHandle handle = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
        try
        {
            checkDeadline?.Invoke();
            byte[] sizeBuffer = new byte[4];
            Invoke(handle, GetDescriptorSize, sizeBuffer);
            checkDeadline?.Invoke();
            int size = BinaryPrimitives.ReadInt32LittleEndian(sizeBuffer);
            if (size is < 1 or > 4095)
                throw new IOException("Invalid hidraw report descriptor size");
            byte[] descriptor = new byte[4100];
            BinaryPrimitives.WriteInt32LittleEndian(descriptor, size);
            Invoke(handle, GetDescriptor, descriptor);
            checkDeadline?.Invoke();
            ReadOnlySpan<byte> raw = descriptor.AsSpan(4, size);
            var parsed = new ReportDescriptor(raw.ToArray());
            byte[] discovered = device.GetRawReportDescriptor();
            checkDeadline?.Invoke();
            if (!raw.SequenceEqual(discovered) || !HidDiscovery.IsCandidate(parsed))
                throw new IOException("Selected HID interface changed or no longer matches OHBP");
            return new LinuxFeatureReader(handle, parsed);
        }
        catch (Exception error)
        {
            try { handle.Dispose(); }
            catch (Exception cleanup) { throw new AggregateException("Feature open and cleanup failed", error, cleanup); }
            throw;
        }
    }

    public byte[] ReadFeatureReport(byte reportId) =>
        ReadCounted(reportId, report => Invoke(_handle, GetFeature, report));

    public void ValidateDeclaredReports(DeviceIdentity identity) =>
        HidDiscovery.ValidateDescriptor(_descriptor, identity);

    /// <summary>
    /// Wait up to <paramref name="timeout"/> for hidraw to report that this
    /// interface was removed. Only removal sets hangup on a hidraw descriptor.
    /// </summary>
    internal bool WaitForRemoval(TimeSpan timeout)
    {
        bool added = false;
        try
        {
            _handle.DangerousAddRef(ref added);
            PollFd poll = new() { Fd = (int)_handle.DangerousGetHandle() };
            long deadline = Environment.TickCount64 + (long)Math.Ceiling(Math.Clamp(timeout.TotalMilliseconds, 0, int.MaxValue));
            while (true)
            {
                int left = (int)Math.Max(0, deadline - Environment.TickCount64);
                poll.Revents = 0;
                int result = Poll(&poll, 1, left);
                if (result < 0)
                {
                    int error = Marshal.GetLastPInvokeError();
                    if (error != Eintr) throw new IOException($"hidraw poll failed: {new Win32Exception(error).Message}");
                }
                else if ((poll.Revents & (PollErr | PollHup | PollNval)) != 0) return true;
                if (left == 0) return false;
            }
        }
        finally
        {
            if (added) _handle.DangerousRelease();
        }
    }

    internal static byte[] ReadCounted(byte reportId, Func<byte[], int> getFeature)
    {
        byte[] report = new byte[64];
        report[0] = reportId;
        int length = getFeature(report);
        if (length != report.Length || report[0] != reportId)
            throw new OhbpFormatException("Invalid HID Feature report length or ID");
        return report;
    }

    private static int Invoke(SafeFileHandle handle, uint request, byte[] buffer)
    {
        int result = Ioctl(handle, request, buffer);
        if (result < 0)
        {
            int error = Marshal.GetLastPInvokeError();
            throw new IOException($"hidraw ioctl failed: {new Win32Exception(error).Message}");
        }
        return result;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PollFd
    {
        public int Fd;
        public short Events;
        public short Revents;
    }

    [DllImport("libc", EntryPoint = "ioctl", SetLastError = true)]
    private static extern int Ioctl(SafeFileHandle handle, nuint request, [In, Out] byte[] buffer);

    [DllImport("libc", EntryPoint = "poll", SetLastError = true)]
    private static extern int Poll(PollFd* fds, nuint count, int timeout);

    public void Dispose() => _handle.Dispose();
}
