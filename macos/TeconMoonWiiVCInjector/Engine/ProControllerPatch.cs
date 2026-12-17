using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace TeconMoonWiiVCInjector;

/// <summary>
/// The fw.img patch that makes a Wii U Pro Controller act as a Classic Controller in Wii games. The patch is built by
/// <c>macos/procon/build.py</c>; see <c>macos/procon/README.md</c>.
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

    /// <summary>The patch shipped with the app.</summary>
    public static string ShippedPath => Path.Combine(AppContext.BaseDirectory, "Assets", "procon", "fw-procon.json");

    /// <summary>Patches a fw.img in place, all edits or none.</summary>
    /// <param name="fwImg">The <c>code/fw.img</c> of a Wii VC package.</param>
    /// <param name="patchPath">Patch file, the shipped one by default.</param>
    /// <returns>False when the file already carries the patch and was not written.</returns>
    /// <exception cref="InvalidDataException">The file is not the fw.img the patch was built for.</exception>
    public static bool Apply(string fwImg, string? patchPath = null)
    {
        var doc = JsonSerializer.Deserialize<Doc>(File.ReadAllText(patchPath ?? ShippedPath))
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
