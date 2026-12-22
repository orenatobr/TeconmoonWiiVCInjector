using System.Text;

namespace TeconMoonWiiVCInjector;

/// <summary>
/// The Gecko and settings files a GameCube package carries next to <c>game.iso</c>, so the game needs nothing copied to the SD card. They sit in the same
/// folders as on the card (<c>teconmoon/&lt;id4&gt;.ini</c>, <c>teconmoon/&lt;id3&gt;_.ini</c>, <c>codes/&lt;id6&gt;.gct</c>, <c>codes/&lt;id6&gt;.static.gct</c>) and the
/// Teconmoon Nintendont reads them from the virtual disc at every start (<c>common/include/WupFiles.h</c> of the fork). A game the fork ships files for gets
/// exactly those; any other game gets the widescreen codes listed for its own disc id, when there are some.
/// </summary>
public static class PackageFiles
{
    /// <summary>A file for the package, by its path relative to the root of the virtual disc.</summary>
    public readonly record struct Item(string Path, byte[] Data, string Origin);

    /// <summary>The fork's ready made card files, a snapshot of its <c>teconmoon/</c> folder (see <c>Assets/nintendont-teconmoon/FORK-FILES.txt</c>).</summary>
    public static string ForkDir => System.IO.Path.Combine(AppContext.BaseDirectory, "Assets", "nintendont-teconmoon");

    /// <summary>Test hook: the cheats listed for a disc id and revision. The default reads Dolphin's game settings and the Gecko code database for that exact id.</summary>
    internal static Func<string, int, CancellationToken, Task<List<Cheat>>>? Fetch;

    static readonly HttpClient Http = new() { Timeout = TimeSpan.FromSeconds(20) };

    static Task<List<Cheat>> Listed(string id6, int revision, CancellationToken ct) =>
        Fetch != null ? Fetch(id6, revision, ct) : CheatCodes.DownloadAsync(id6, Http, ct, exactIdOnly: true, revision: revision);

    /// <summary>The 6 characters of the disc id (game id and maker code) of a GameCube image, or null when the image does not have a plain one.</summary>
    public static string? DiscId(string gamePath)
    {
        var id = GameHeader.ParseFile(gamePath).RepoId;
        return id.Length >= 6 && CheatCodes.IsValidId(id[..6]) ? id[..6] : null;
    }

    /// <summary>The revision of the disc (byte 7 of its header): codes are written for one revision, the addresses move in the next.</summary>
    public static int DiscRevision(string gamePath)
    {
        using var s = GcImage.OpenHeader(gamePath);
        var head = new byte[8];
        return s.Read(head) == 8 ? head[7] : 0;
    }

    /// <summary>The fork's files for a game: its ini and its family ini (the first 3 characters and an underscore), and its Gecko files (the static one fixes a game, the other is the widescreen file).</summary>
    public static List<Item> ForkFilesFor(string id6, string? dir = null)
    {
        dir ??= ForkDir;
        var items = new List<Item>();
        if (!CheatCodes.IsValidId(id6)) return items;
        void Add(string sub, string name)
        {
            var file = System.IO.Path.Combine(dir, sub, name);
            if (File.Exists(file)) items.Add(new Item($"{sub}/{name}", File.ReadAllBytes(file), "Teconmoon Nintendont"));
        }
        Add("teconmoon", id6[..3] + "_.ini");
        Add("teconmoon", id6[..4] + ".ini");
        Add("codes", id6 + ".gct");
        Add("codes", id6 + ".static.gct");
        return items;
    }

    /// <summary>The addresses a cheat writes to (the writes and the inserted code blocks; the lines that only carry data do not count).</summary>
    static IEnumerable<uint> Writes(Cheat c)
    {
        for (var i = 0; i < c.Lines.Count; i++)
        {
            var (a, v) = c.Lines[i];
            var type = a >> 24;
            if (type is 0x00 or 0x02 or 0x04) yield return a & 0x01FFFFFC;
            else if (type is 0x06) { yield return a & 0x01FFFFFC; i += (int)((v + 7) / 8); }
            else if (type is 0x08) { yield return a & 0x01FFFFFC; i++; }
            else if (type is 0xC2 or 0xC3) { yield return a & 0x01FFFFFC; i += (int)Math.Min(v, (uint)c.Lines.Count); }
            else if (type is 0xC0 or 0xF2 or 0xF4) i += (int)Math.Min(v, (uint)c.Lines.Count);
        }
    }

    /// <summary>
    /// The widescreen cheats of a list that can go into a package: the ones named for widescreen or 16:9 that Nintendont can run. Two that write to the same
    /// address are two versions of one fix (a HUD that is stretched or not), so the first one listed is kept.
    /// </summary>
    public static List<Cheat> WidescreenCheats(IEnumerable<Cheat> listed)
    {
        var taken = new HashSet<uint>();
        var chosen = new List<Cheat>();
        foreach (var c in listed)
        {
            if (c.Unusable != null || c.Lines.Count == 0 || !CheatCodes.IsWidescreen(c)) continue;
            var writes = Writes(c).ToList();
            if (writes.Any(taken.Contains)) continue;
            taken.UnionWith(writes);
            chosen.Add(c);
        }
        return chosen;
    }

    /// <summary>
    /// The files to put into the package of a GameCube game: the fork's when it has any for the game, else <c>codes/&lt;id6&gt;.gct</c> with the widescreen
    /// cheats listed for the disc (nothing at all when none is listed, when the settings of the game say Widescreen = False, or when the lists cannot be read).
    /// </summary>
    public static async Task<List<Item>> ForAsync(string id6, int revision, bool widescreenOff, Action<string> log, CancellationToken ct = default, string? forkDir = null)
    {
        var fork = ForkFilesFor(id6, forkDir);
        if (fork.Count > 0)
        {
            // the Widescreen = False setting only holds back the widescreen file; the static file is a fix, the game needs it without it being 16:9
            if (widescreenOff) fork.RemoveAll(i => i.Path == $"codes/{id6}.gct");
            log($"Package files for {id6}: {string.Join(", ", fork.Select(i => i.Path))} (from the Teconmoon Nintendont{(widescreenOff ? ", without the widescreen file: the game's settings say Widescreen = False" : "")})");
            return fork;
        }
        if (widescreenOff)
        {
            log($"Package files for {id6}: none (the game's settings say Widescreen = False)");
            return [];
        }
        List<Cheat> listed;
        try { listed = await Listed(id6, revision, ct); }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException && !ct.IsCancellationRequested)
        {
            log($"Package files for {id6}: the cheat lists could not be read ({ex.Message}), no widescreen code in the package");
            return [];
        }
        var wide = WidescreenCheats(listed);
        if (wide.Count == 0)
        {
            log($"Package files for {id6}: no widescreen code is listed for this disc{(revision > 0 ? $" (revision {revision}: only Dolphin's {id6}r{revision}.ini is used)" : "")}");
            return [];
        }
        log($"Package files for {id6}: codes/{id6}.gct with {string.Join(", ", wide.Select(c => c.Name))}");
        return [new Item($"codes/{id6}.gct", CheatCodes.BuildGct(wide), wide[0].Source)];
    }

    /// <summary>Writes the items under <paramref name="filesDir"/> (the <c>files</c> folder of the disc image base, which becomes the root of the virtual disc).</summary>
    public static void Write(string filesDir, IEnumerable<Item> items)
    {
        foreach (var i in items)
        {
            var target = System.IO.Path.Combine(filesDir, i.Path);
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(target)!);
            File.WriteAllBytes(target, i.Data);
        }
    }
}
