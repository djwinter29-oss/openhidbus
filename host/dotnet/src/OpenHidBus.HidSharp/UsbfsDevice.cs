// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace OpenHidBus.HidSharp;

/// <summary>Raw Linux usbfs access for one claimed interface (x64 and arm64 layouts).</summary>
internal sealed unsafe class UsbfsDevice : IUsbfsDevice
{
    private const nuint Control_ = 0xc0185500;
    private const nuint SubmitUrb = 0x8038550a;
    private const nuint ReapUrbNoDelay = 0x4008550d;
    private const nuint ClaimInterface = 0x8004550f;
    private const nuint ReleaseInterface = 0x80045510;
    private const nuint GetSpeed = 0x551f;
    private const int UrbSize = 56;
    private const int ControlTimeoutMs = 2000;
    private const int Enodev = 19, Eagain = 11, Eintr = 4, Eshutdown = 108;
    private const short PollOut = 0x4, PollErr = 0x8, PollHup = 0x10, PollNval = 0x20;

    private readonly SafeFileHandle _handle;
    private readonly uint _interface;
    private readonly Dictionary<nint, (long Id, nint Buffer)> _urbs = [];
    private readonly object _gate = new();
    private bool _closed;

    private UsbfsDevice(SafeFileHandle handle, uint interfaceNumber, UsbSpeed speed)
    {
        _handle = handle;
        _interface = interfaceNumber;
        Speed = speed;
    }

    internal static UsbfsDevice Open(string path, byte interfaceNumber)
    {
        if (!OperatingSystem.IsLinux() || RuntimeInformation.ProcessArchitecture is not (Architecture.X64 or Architecture.Arm64))
            throw new PlatformNotSupportedException("The usbfs backend requires Linux x64 or arm64");
        SafeFileHandle handle = File.OpenHandle(path, FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite);
        try
        {
            uint selected = interfaceNumber;
            if (Ioctl(handle, ClaimInterface, &selected) < 0)
            {
                int error = Marshal.GetLastPInvokeError();
                throw new IOException(error == 16
                    ? "USB interface is in use; unbind the kernel HID driver first"
                    : $"Cannot claim USB interface: {new Win32Exception(error).Message}");
            }
            int speed = Ioctl(handle, GetSpeed, null);
            UsbSpeed parsed = speed switch
            {
                2 => UsbSpeed.Full,
                3 => UsbSpeed.High,
                _ => throw new IOException("OHBP requires a full- or high-speed USB device"),
            };
            return new UsbfsDevice(handle, interfaceNumber, parsed);
        }
        catch
        {
            handle.Dispose();
            throw;
        }
    }

    public UsbSpeed Speed { get; }

    public byte[] ReadDescriptors()
    {
        byte[] buffer = new byte[65536];
        int length;
        fixed (byte* data = buffer)
            length = (int)PRead(_handle, data, (nuint)buffer.Length, 0);
        if (length < 0) throw Failure("Cannot read USB descriptors");
        return buffer.AsSpan(0, length).ToArray();
    }

    public int Control(byte requestType, byte request, ushort value, ushort index, byte[] data)
    {
        ArgumentNullException.ThrowIfNull(data);
        if (data.Length > ushort.MaxValue) throw new ArgumentOutOfRangeException(nameof(data));
        byte* transfer = stackalloc byte[24];
        new Span<byte>(transfer, 24).Clear();
        transfer[0] = requestType;
        transfer[1] = request;
        *(ushort*)(transfer + 2) = value;
        *(ushort*)(transfer + 4) = index;
        *(ushort*)(transfer + 6) = (ushort)data.Length;
        *(uint*)(transfer + 8) = ControlTimeoutMs;
        fixed (byte* buffer = data)
        {
            *(nint*)(transfer + 16) = (nint)buffer;
            int result = Ioctl(_handle, Control_, transfer);
            if (result < 0) throw Failure("USB control transfer failed");
            return result;
        }
    }

    public void Submit(long id, byte endpoint, byte[] data)
    {
        ArgumentNullException.ThrowIfNull(data);
        nint urb = (nint)NativeMemory.AllocZeroed(UrbSize);
        nint buffer = (nint)NativeMemory.Alloc((nuint)data.Length);
        data.AsSpan().CopyTo(new Span<byte>((void*)buffer, data.Length));
        byte* raw = (byte*)urb;
        raw[0] = 1;
        raw[1] = endpoint;
        *(nint*)(raw + 16) = buffer;
        *(int*)(raw + 24) = data.Length;
        lock (_gate)
        {
            if (!_closed && Ioctl(_handle, SubmitUrb, raw) >= 0)
            {
                _urbs.Add(urb, (id, buffer));
                return;
            }
        }
        int error = Marshal.GetLastPInvokeError();
        NativeMemory.Free((void*)buffer);
        NativeMemory.Free((void*)urb);
        ObjectDisposedException.ThrowIf(_closed, this);
        throw error is Enodev or Eshutdown
            ? new UsbDisconnectedException("USB device disconnected")
            : new IOException($"USB transfer submission failed: {new Win32Exception(error).Message}");
    }

    public UsbCompletion? Reap()
    {
        nint urb;
        (long Id, nint Buffer) entry;
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed, this);
            if (Ioctl(_handle, ReapUrbNoDelay, &urb) < 0)
            {
                int error = Marshal.GetLastPInvokeError();
                if (error == Eagain) return null;
                throw error is Enodev or Eshutdown
                    ? new UsbDisconnectedException("USB device disconnected")
                    : new IOException($"USB transfer reap failed: {new Win32Exception(error).Message}");
            }
            if (!_urbs.Remove(urb, out entry)) throw new IOException("Kernel returned an unknown USB transfer");
        }
        byte* raw = (byte*)urb;
        int status = *(int*)(raw + 4);
        int actual = *(int*)(raw + 28);
        int length = *(int*)(raw + 24);
        if (actual < 0 || actual > length) actual = 0;
        byte[] data = new Span<byte>((void*)entry.Buffer, actual).ToArray();
        NativeMemory.Free((void*)entry.Buffer);
        NativeMemory.Free((void*)urb);
        return new UsbCompletion(entry.Id, status, actual, data);
    }

    public UsbWait Wait(TimeSpan timeout)
    {
        PollFd poll = new() { Fd = (int)_handle.DangerousGetHandle(), Events = PollOut };
        int result = Poll(&poll, 1, (int)Math.Clamp(timeout.TotalMilliseconds, 0, int.MaxValue));
        if (result < 0)
        {
            int error = Marshal.GetLastPInvokeError();
            if (error == Eintr) return UsbWait.Timeout;
            throw new IOException($"USB poll failed: {new Win32Exception(error).Message}");
        }
        if ((poll.Revents & (PollErr | PollHup | PollNval)) != 0) return UsbWait.Disconnected;
        return result == 0 ? UsbWait.Timeout : UsbWait.Ready;
    }

    /// <summary>
    /// Closing the descriptor makes the kernel cancel and retire every queued
    /// transfer before returning, so transfer memory is freed afterwards.
    /// </summary>
    public void Dispose()
    {
        lock (_gate)
        {
            if (_closed) return;
            _closed = true;
            uint selected = _interface;
            _ = Ioctl(_handle, ReleaseInterface, &selected);
            _handle.Dispose();
            foreach (var (urb, entry) in _urbs)
            {
                NativeMemory.Free((void*)entry.Buffer);
                NativeMemory.Free((void*)urb);
            }
            _urbs.Clear();
        }
    }

    private static IOException Failure(string message)
    {
        int error = Marshal.GetLastPInvokeError();
        return error is Enodev or Eshutdown
            ? new UsbDisconnectedException("USB device disconnected")
            : new IOException($"{message}: {new Win32Exception(error).Message}");
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PollFd
    {
        public int Fd;
        public short Events;
        public short Revents;
    }

    [DllImport("libc", EntryPoint = "ioctl", SetLastError = true)]
    private static extern int Ioctl(SafeFileHandle handle, nuint request, void* argument);

    [DllImport("libc", EntryPoint = "pread", SetLastError = true)]
    private static extern nint PRead(SafeFileHandle handle, byte* buffer, nuint count, nint offset);

    [DllImport("libc", EntryPoint = "poll", SetLastError = true)]
    private static extern int Poll(PollFd* fds, nuint count, int timeout);
}
