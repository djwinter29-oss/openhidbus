// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using HidSharp;
using HidSharp.Reports;
using HidSharp.Reports.Encodings;
using OpenHidBus.Host;
using OpenHidBus.Protocol;
using System.Text;

namespace OpenHidBus.HidSharp;

/// <summary>Discovery expired while platform work or cleanup was still settling.</summary>
public sealed class HidDiscoveryTimeoutException(Task completion) : TimeoutException(
    "HID discovery deadline expired; platform work or cleanup may still be pending")
{
    /// <summary>Observe late work and cleanup; this task does not cancel native I/O.</summary>
    public Task Completion { get; } = completion;
}

/// <summary>Discovery was interrupted while platform work or cleanup was still settling.</summary>
public sealed class HidDiscoveryInterruptedException(Task completion, ThreadInterruptedException inner)
    : OperationCanceledException("HID discovery was interrupted; work or cleanup may still be pending", inner)
{
    /// <summary>Observe late work and cleanup.</summary>
    public Task Completion { get; } = completion;
}

/// <summary>An opened session and the candidate properties observed during discovery.</summary>
public sealed record OpenedHidSession(HostSession Session, string DevicePath, string? SystemPath);

/// <summary>Read-only candidate discovery through HidSharp.</summary>
public static class HidDiscovery
{
    private static readonly TimeSpan DiscoveryLimit = TimeSpan.FromSeconds(10);
    private static readonly SemaphoreSlim DiscoveryCapacity = new(4, 4);
    private static readonly SemaphoreSlim OpenCapacity = new(4, 4);

    internal static T RunOpen<T>(Func<long, T> action, Action<T> discard, TimeSpan? timeout = null)
        where T : class =>
        DeadlineOperation<T>.Run(timeout ?? DiscoveryLimit, (deadline, _) => action(deadline), discard,
            null, OpenCapacity, "openhidbus-discovery",
            (completion, _) => new HidDiscoveryTimeoutException(completion),
            (completion, error) => new HidDiscoveryInterruptedException(completion, error));

    internal static void CheckDeadline(long deadline)
    {
        if (Environment.TickCount64 >= deadline)
            throw new TimeoutException("HID discovery deadline expired");
    }

    internal static HidDevice Select(string? devicePath, long deadline)
    {
        void Check() => CheckDeadline(deadline);
        var matches = CandidatesWithinDeadline(devicePath, Check);
        Check();
        if (matches.Count != 1)
            throw new InvalidOperationException(devicePath is not null && matches.Count == 0
                ? "Selected OHBP HID interface was not found"
                : "Select exactly one OHBP interface; use --device PATH when multiple candidates exist");
        return matches[0];
    }

    internal static void ValidatePath(string path)
    {
        if (string.IsNullOrEmpty(path))
            throw new InvalidOperationException("A candidate has no usable HID path");
        try { _ = new UTF8Encoding(false, true).GetByteCount(path); }
        catch (EncoderFallbackException error)
        {
            throw new InvalidOperationException("A candidate HID path cannot be represented", error);
        }
    }

    /// <summary>List candidate paths within one deadline, including property access.</summary>
    public static IReadOnlyList<string> CandidatePaths(string? devicePath = null) =>
        CandidatePaths(check => CandidatesWithinDeadline(devicePath, check), DiscoveryLimit);

    internal static IReadOnlyList<string> CandidatePaths(
        Func<Action, IReadOnlyList<HidDevice>> find, TimeSpan timeout) =>
        RunOpen(deadline =>
        {
            void Check() => CheckDeadline(deadline);
            var paths = new List<string>();
            foreach (var device in find(Check))
            {
                Check();
                string path = device.DevicePath;
                Check();
                ValidatePath(path);
                paths.Add(path);
            }
            return paths.AsReadOnly();
        }, _ => { }, timeout);

    /// <summary>Select and open one Feature-only session under one discovery deadline.</summary>
    public static OpenedHidSession OpenSelected(string? devicePath = null) =>
        RunOpen(deadline =>
        {
            var device = Select(devicePath, deadline);
            string path = device.DevicePath;
            CheckDeadline(deadline);
            ValidatePath(path);
            var reader = FeatureReportReader.Open(device, () => CheckDeadline(deadline));
            var session = HostSession.OpenForRediscovery(reader, null, deadline);
            return new OpenedHidSession(session, path, null);
        }, result => result.Session.DisposeForRediscovery());

    public static IReadOnlyList<HidDevice> Candidates() => Candidates(null);

    /// <summary>
    /// Discover candidates within a finite deadline, optionally inspecting only
    /// the selected HID path. Late calls retain their worker until they return.
    /// </summary>
    public static IReadOnlyList<HidDevice> Candidates(string? devicePath) => Discover(
        check => CandidatesWithinDeadline(devicePath, check), DiscoveryLimit);

    internal static IReadOnlyList<HidDevice> Discover(
        Func<Action, IReadOnlyList<HidDevice>> find, TimeSpan timeout)
    {
        ArgumentNullException.ThrowIfNull(find);
        ArgumentOutOfRangeException.ThrowIfLessThanOrEqual(timeout, TimeSpan.Zero);
        if (!DiscoveryCapacity.Wait(0))
            throw new InvalidOperationException("HID discovery worker capacity is exhausted");
        long deadline = Environment.TickCount64 + (long)Math.Ceiling(timeout.TotalMilliseconds);
        ManagementWorker worker;
        try { worker = new ManagementWorker(); }
        catch
        {
            DiscoveryCapacity.Release();
            throw;
        }
        void CheckDeadline()
        {
            if (Environment.TickCount64 >= deadline)
                throw new TimeoutException("HID discovery deadline expired");
        }
        void Close() => worker.Close(() => DiscoveryCapacity.Release(), deferWhenIdle: true);
        IReadOnlyList<HidDevice> result;
        try
        {
            long remaining = deadline - Environment.TickCount64;
            result = worker.Invoke(() =>
            {
                CheckDeadline();
                var candidates = find(CheckDeadline);
                CheckDeadline();
                return candidates;
            }, TimeSpan.FromMilliseconds(Math.Max(0, remaining)));
            CheckDeadline();
        }
        catch (Exception error)
        {
            try { Close(); }
            catch (Exception cleanup) { throw new AggregateException("HID discovery and cleanup failed", error, cleanup); }
            throw;
        }
        Close();
        return result;
    }

    internal static IReadOnlyList<HidDevice> CandidatesWithinDeadline(string? devicePath, Action checkDeadline)
    {
        checkDeadline();
        IEnumerable<HidDevice> devices = DeviceList.Local.GetHidDevices();
        checkDeadline();
        return Candidates(devices, devicePath, device => device.GetReportDescriptor(), checkDeadline);
    }

    internal static IReadOnlyList<HidDevice> Candidates(IEnumerable<HidDevice> devices, string? devicePath,
        Func<HidDevice, ReportDescriptor> readDescriptor, Action? checkDeadline = null)
    {
        var candidates = new List<HidDevice>();
        foreach (HidDevice device in devices)
        {
            checkDeadline?.Invoke();
            bool excluded = devicePath is not null && device.DevicePath != devicePath
                && !(OperatingSystem.IsLinux() && devicePath.StartsWith("/dev/", StringComparison.Ordinal)
                    && device.GetFileSystemName() == devicePath);
            checkDeadline?.Invoke();
            if (excluded) continue;
            ReportDescriptor descriptor;
            try { descriptor = readDescriptor(device); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or NotSupportedException)
            {
                throw new IOException(devicePath is null
                    ? "Cannot inspect a HID report descriptor; discovery is incomplete"
                    : "Cannot inspect the selected HID report descriptor", error);
            }
            checkDeadline?.Invoke();
            if (IsCandidate(descriptor)) candidates.Add(device);
        }
        return candidates.AsReadOnly();
    }

    public static bool IsCandidate(ReportDescriptor descriptor)
    {
        ArgumentNullException.ThrowIfNull(descriptor);
        return descriptor.DeviceItems.Any(item =>
            item.CollectionType == CollectionType.Application
            && item.Usages.GetAllValues().Contains(0xff4f4842u)
            && item.FeatureReports.Any(report => report.ReportID == 1
                && HasReportSize(report) && report.Length == 64
                && report.GetAllUsages().Any()
                && report.GetAllUsages().All(usage => usage == 0xff4f0004)));
    }

    /// <summary>Validate report declarations against a parsed Device Identity.</summary>
    public static void ValidateDescriptor(ReportDescriptor descriptor, DeviceIdentity identity)
    {
        ArgumentNullException.ThrowIfNull(descriptor);
        ArgumentNullException.ThrowIfNull(identity);
        if (descriptor.DeviceItems.Count != 1
            || descriptor.DeviceItems[0].CollectionType != CollectionType.Application
            || !descriptor.DeviceItems[0].Usages.GetAllValues().SequenceEqual([0xff4f4842u])
            || HasNestedApplication(descriptor.DeviceItems[0]))
            throw new OhbpFormatException("Invalid OHBP application collection");

        var expected = new Dictionary<(ReportType Type, byte Id), uint>
        {
            [(ReportType.Feature, 0x01)] = 0xff4f0004,
            [(ReportType.Feature, 0x02)] = 0xff4f0007
        };
        for (int channel = 0; channel < identity.I2cCount; channel++)
        {
            expected.Add((ReportType.Feature, identity.I2cInfoReportId(channel)), 0xff4f0005);
            expected.Add((ReportType.Output, identity.I2cDataReportId(channel)), 0xff4f0002);
            expected.Add((ReportType.Input, identity.I2cDataReportId(channel)), 0xff4f0003);
        }
        for (int channel = 0; channel < identity.SpiCount; channel++)
        {
            expected.Add((ReportType.Feature, identity.SpiInfoReportId(channel)), 0xff4f0006);
            expected.Add((ReportType.Output, identity.SpiDataReportId(channel)), 0xff4f0002);
            expected.Add((ReportType.Input, identity.SpiDataReportId(channel)), 0xff4f0003);
        }
        if (descriptor.Reports.Count != expected.Count)
            throw new OhbpFormatException("HID report declarations do not match channel counts");
        var application = descriptor.DeviceItems[0];
        foreach (var report in descriptor.Reports)
        {
            if (!expected.Remove((report.ReportType, report.ReportID), out uint usage)
                || !HasReportSize(report) || report.Length != 64
                || !report.GetAllUsages().Any() || report.GetAllUsages().Any(value => value != usage)
                || report.DeviceItem != application || report.DataItems.Any(item => !Inside(item, application)))
                throw new OhbpFormatException("Invalid OHBP report declaration");
        }
        if (expected.Count != 0)
            throw new OhbpFormatException("Missing OHBP report declarations");
    }

    private static bool HasReportSize(Report report)
    {
        long bits = 0;
        foreach (var item in report.DataItems)
        {
            bits += (long)item.ElementCount * item.ElementBits;
            if (bits > 504) return false;
        }
        return bits == 504;
    }

    private static bool Inside(DescriptorItem item, DeviceItem application)
    {
        for (DescriptorCollectionItem? parent = item.ParentItem; parent is not null; parent = parent.ParentItem)
            if (ReferenceEquals(parent, application)) return true;
        return false;
    }

    private static bool HasNestedApplication(DescriptorCollectionItem application)
    {
        var pending = new Stack<DescriptorItem>(application.ChildItems);
        while (pending.TryPop(out var item))
        {
            if (item is DescriptorCollectionItem collection && collection.CollectionType == CollectionType.Application)
                return true;
            foreach (var child in item.ChildItems) pending.Push(child);
        }
        return false;
    }

    /// <summary>Open a Feature-only session on supported Linux and macOS systems.</summary>
    public static HostSession Open(HidDevice device)
    {
        ArgumentNullException.ThrowIfNull(device);
        return RunOpen(deadline =>
        {
            var reader = FeatureReportReader.Open(device, () => CheckDeadline(deadline));
            return HostSession.OpenForRediscovery(reader, null, deadline);
        }, session => session.DisposeForRediscovery());
    }

    /// <summary>Open a Feature-only inspection under an acquired quarantined guard.</summary>
    public static ResetRecoverySession OpenQuarantined(HidDevice device, QuarantinedOwnership ownership)
    {
        ArgumentNullException.ThrowIfNull(device);
        ArgumentNullException.ThrowIfNull(ownership);
        return RunOpen(deadline => ownership.OpenInformation(
            () => FeatureReportReader.Open(device, () => CheckDeadline(deadline)), deadline),
            session => session.DisposeForRediscovery());
    }
}
