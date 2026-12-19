using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace TeconMoonWiiVCInjector;

/// <summary>What a Wii U Pro Controller stands for in a Wii game, in the order of the window's list.</summary>
public enum ProControllerMode
{
    /// <summary>Whatever the game supports, looked up by its disc ID.</summary>
    Auto,
    /// <summary>A Wii Remote with a Classic Controller.</summary>
    Classic,
    /// <summary>A Wii Remote alone, held sideways.</summary>
    SidewaysRemote,
    /// <summary>A Wii Remote with a Nunchuk, the right stick as the pointer.</summary>
    RemoteAndNunchuk,
    /// <summary>A Wii Remote alone, pointed at the screen.</summary>
    UprightRemote,
    /// <summary>The package is not patched.</summary>
    Off,
    /// <summary>
    /// A Wii Remote with a Nunchuk for a game that does not turn on the aiming mode of KPAD (the pointer rests in the middle of
    /// the camera). Not in the window's list: only the table of games picks it.
    /// </summary>
    RemoteAndNunchukWithoutAiming,
    /// <summary>A Wii Remote with a Nunchuk and an emulated MotionPlus whose gyroscopes follow the right stick (Skyward Sword).</summary>
    RemoteAndNunchukWithMotionPlus,
    /// <summary>A Wii Remote alone, held sideways, aimed with the right stick and turned upright with Y (Metroid: Other M).</summary>
    SidewaysRemoteForOtherM,
}

/// <summary>
/// The fw.img patches that make a Wii U Pro Controller work in Wii games, one per <see cref="ProControllerMode"/>. They are built
/// by <c>macos/procon/build.py</c>, and the table of which game needs which by <c>gen_controls.py</c>; see
/// <c>macos/procon/README.md</c>.
/// </summary>
public static class ProControllerPatch
{
    /// <summary>One run of bytes to replace; the bytes replaced are known by their SHA-1 only.</summary>
    internal sealed record Edit(
        [property: JsonPropertyName("offset")] int Offset,
        [property: JsonPropertyName("old_sha1")] string OldSha1,
        [property: JsonPropertyName("new")] string New);

    /// <summary>The patch file.</summary>
    internal sealed record Doc(
        [property: JsonPropertyName("size")] int Size,
        [property: JsonPropertyName("edits")] List<Edit> Edits);

    static string Asset(string name) => Path.Combine(AppContext.BaseDirectory, "Assets", "procon", name);

    /// <summary>The patch shipped with the app for one mode.</summary>
    /// <exception cref="ArgumentOutOfRangeException">The mode has no patch of its own.</exception>
    public static string ShippedPath(ProControllerMode mode) => Asset(mode switch
    {
        ProControllerMode.Classic => "fw-procon.json",
        ProControllerMode.SidewaysRemote => "fw-procon-remote.json",
        ProControllerMode.RemoteAndNunchuk => "fw-procon-nunchuk.json",
        ProControllerMode.UprightRemote => "fw-procon-upright.json",
        ProControllerMode.RemoteAndNunchukWithoutAiming => "fw-procon-nunchuk-noaim.json",
        ProControllerMode.RemoteAndNunchukWithMotionPlus => "fw-procon-motionplus.json",
        ProControllerMode.SidewaysRemoteForOtherM => "fw-procon-otherm.json",
        _ => throw new ArgumentOutOfRangeException(nameof(mode), mode, "this mode has no patch"),
    });

    /// <summary>The mode a disc needs: <see cref="ProControllerMode.Off"/> when the table says "m" (it gives "p", the emulated MotionPlus, to a disc that requires MotionPlus).</summary>
    /// <param name="gameId">Disc ID; its first four characters count.</param>
    /// <returns><see cref="ProControllerMode.Classic"/> for a disc the table does not know.</returns>
    public static ProControllerMode ModeFor(string gameId)
    {
        if (gameId.Length < 4) return ProControllerMode.Classic;
        var line = File.ReadLines(Asset("wii-controls.txt")).FirstOrDefault(l => l.StartsWith(gameId[..4] + " ", StringComparison.Ordinal));
        return line?[5..] switch
        {
            "r" => ProControllerMode.SidewaysRemote,
            "n" => ProControllerMode.RemoteAndNunchuk,
            "u" => ProControllerMode.UprightRemote,
            "f" => ProControllerMode.RemoteAndNunchukWithoutAiming,
            "p" => ProControllerMode.RemoteAndNunchukWithMotionPlus,
            "o" => ProControllerMode.SidewaysRemoteForOtherM,
            "m" => ProControllerMode.Off,
            _ => ProControllerMode.Classic,
        };
    }

    /// <summary>Patches a fw.img in place, all edits or none.</summary>
    /// <param name="fwImg">The <c>code/fw.img</c> of a Wii VC package.</param>
    /// <param name="patchPath">Patch file, the shipped Classic Controller one by default.</param>
    /// <returns>False when the file already carries the patch and was not written.</returns>
    /// <exception cref="InvalidDataException">The file is not the fw.img the patch was built for.</exception>
    public static bool Apply(string fwImg, string? patchPath = null)
    {
        var doc = JsonSerializer.Deserialize<Doc>(File.ReadAllText(patchPath ?? ShippedPath(ProControllerMode.Classic)))
            ?? throw new InvalidDataException("empty fw.img patch");
        var fw = File.ReadAllBytes(fwImg);
        if (fw.Length != doc.Size)
            throw new InvalidDataException($"fw.img is {fw.Length} bytes, the Pro Controller patch is for {doc.Size}");
        var changed = false;
        foreach (var e in doc.Edits)
        {
            var bytes = Convert.FromHexString(e.New);
            var at = fw.AsSpan(e.Offset, bytes.Length);
            if (at.SequenceEqual(bytes)) continue;
            if (!Convert.ToHexString(SHA1.HashData(at)).Equals(e.OldSha1, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException($"fw.img differs at 0x{e.Offset:X}: not the firmware the Pro Controller patch is for");
            bytes.CopyTo(at);
            changed = true;
        }
        if (changed) File.WriteAllBytes(fwImg, fw);
        return changed;
    }
}
