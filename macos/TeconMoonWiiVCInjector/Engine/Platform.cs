using System.Diagnostics;

namespace TeconMoonWiiVCInjector;

/// <summary>What differs between macOS and Windows: where the files live, how a tool is named, opening a link, playing a sound.</summary>
internal static class Platform
{
    public static bool IsWindows => OperatingSystem.IsWindows();

    static string Home => Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);

    /// <summary>Executable name: <c>wit</c> on macOS, <c>wit.exe</c> on Windows.</summary>
    public static string Exe(string name) => IsWindows ? name + ".exe" : name;

    /// <summary>Folder of settings.json: <c>~/Library/Application Support/&lt;app&gt;</c> on macOS, <c>%APPDATA%\&lt;app&gt;</c> on Windows.</summary>
    public static string DataDir(string app = "TeconMoonWiiVCInjector") => IsWindows
        ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), app)
        : Path.Combine(Home, "Library", "Application Support", app);

    /// <summary>Folder for what can be downloaded or unpacked again: <c>~/Library/Caches/TeconMoonWiiVCInjector</c> on macOS, <c>%LOCALAPPDATA%\TeconMoonWiiVCInjector\Cache</c> on Windows.</summary>
    public static string CacheDir => IsWindows
        ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "TeconMoonWiiVCInjector", "Cache")
        : Path.Combine(Home, "Library", "Caches", "TeconMoonWiiVCInjector");

    /// <summary>Marks a file executable (rwxr-xr-x). Windows has no such bit, so it does nothing there.</summary>
    public static void MakeExecutable(string path)
    {
        if (!OperatingSystem.IsWindows()) File.SetUnixFileMode(path, (UnixFileMode)0b111_101_101);
    }

    /// <summary>Makes a file readable by its owner only (rw-------). Does nothing on Windows, where the user's profile folder is already private.</summary>
    public static void OwnerOnly(string path)
    {
        if (!OperatingSystem.IsWindows()) File.SetUnixFileMode(path, UnixFileMode.UserRead | UnixFileMode.UserWrite);
    }

    /// <summary>Opens a link or a file with the program the system uses for it.</summary>
    public static void Open(string urlOrPath)
    {
        try
        {
            var psi = IsWindows ? new ProcessStartInfo(urlOrPath) { UseShellExecute = true } : new ProcessStartInfo("open") { ArgumentList = { urlOrPath }, UseShellExecute = false };
            Process.Start(psi);
        }
        catch { }
    }

    /// <summary>Windows PowerShell by its full path, so a program of that name in the current folder is never started instead.</summary>
    public static string PowerShell => Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe");

    /// <summary>Plays a WAV file in a separate process (afplay on macOS, the .NET SoundPlayer through PowerShell on Windows). The caller waits for it or kills it.</summary>
    public static Process? StartSound(string wavPath)
    {
        ProcessStartInfo psi;
        if (IsWindows)
        {
            // the path goes in an environment variable, never into the script text, so no character of a file name can end the string
            psi = new ProcessStartInfo(PowerShell) { UseShellExecute = false, CreateNoWindow = true,
                ArgumentList = { "-NoProfile", "-NonInteractive", "-Command", "(New-Object System.Media.SoundPlayer $env:WIIVC_WAV).PlaySync()" } };
            psi.Environment["WIIVC_WAV"] = wavPath;
        }
        else psi = new ProcessStartInfo("afplay") { ArgumentList = { wavPath }, UseShellExecute = false };
        return Process.Start(psi);
    }

    /// <summary>The disk tool that can format an SD card.</summary>
    public static void OpenDiskTool()
    {
        try
        {
            Process.Start(IsWindows ? new ProcessStartInfo("diskmgmt.msc") { UseShellExecute = true }
                : new ProcessStartInfo("open") { ArgumentList = { "-a", "Disk Utility" }, UseShellExecute = false });
        }
        catch { }
    }

    /// <summary>The volumes an SD card can be on, as (list label, root folder): the folders of /Volumes on macOS, the ready removable drives on Windows (as the original app listed them).</summary>
    public static List<(string Label, string Root)> Volumes()
    {
        var list = new List<(string, string)>();
        if (IsWindows)
        {
            foreach (var d in DriveInfo.GetDrives().Where(d => d.IsReady && d.DriveType == DriveType.Removable))
                list.Add((d.Name + " (" + d.VolumeLabel + ")", d.RootDirectory.FullName));
        }
        else if (Directory.Exists("/Volumes"))
        {
            foreach (var d in new DirectoryInfo("/Volumes").GetDirectories().Where(d => d.LinkTarget == null))
                list.Add((d.Name + " (" + d.FullName + ")", d.FullName + "/"));
        }
        return list;
    }
}
