using System.Buffers.Binary;
using System.Security.Cryptography;
using System.Text;

namespace TeconMoonWiiVCInjector;

/// <summary>The WiiVC build pipeline (port of Form1.TheBigOneTM_Click and tcmoon-mac injector.py), no UI.</summary>
public static class BuildEngine
{
    public static event Action<string>? Log;
    /// <summary>Test hook: called with the final ISO path before NFS conversion.</summary>
    internal static Action<string>? IsoReady;
    internal static void Emit(string line) => Log?.Invoke(line);

    /// <summary>Runs the whole build and returns the output package folder.</summary>
    public static Task<string> RunAsync(BuildOptions o, IProgress<(int Percent, string Status)> progress, CancellationToken ct = default) =>
        Task.Run(() => Run(o, progress, ct), ct);

    /// <summary>Cleans a title for a FAT32 SD card: ":" becomes " - ", other forbidden characters are dropped.</summary>
    static string Sanitize(string s)
    {
        s = s.Replace(":", " - ");
        var bad = new HashSet<char>("\\/*?\"<>|").Concat(Path.GetInvalidFileNameChars()).ToHashSet();
        s = new string(s.Where(c => !bad.Contains(c) && c >= ' ').ToArray());
        return System.Text.RegularExpressions.Regex.Replace(s, @"\s+(-\s+)+", " - ").Trim().TrimEnd('.', ' ');
    }

    /// <summary>Puts the Gecko and settings files of a GameCube game into the folder that becomes the root of the virtual disc (see <see cref="PackageFiles"/>).</summary>
    static void AddPackageFiles(BuildOptions o, string filesDir, CancellationToken ct)
    {
        if (PackageFiles.DiscId(o.GamePath) is not { } id6) { Emit("Package files: the disc id has no maker code, nothing added"); return; }
        var items = PackageFiles.ForAsync(id6, PackageFiles.DiscRevision(o.GamePath), GameSettings.WidescreenOff(id6), Emit, ct).GetAwaiter().GetResult();
        PackageFiles.Write(filesDir, items);
    }

    /// <summary>Output folder name: "[WUP][WII|NGC] Name - Subtitle", the layout the WUP installer on the Wii U accepts.</summary>
    internal static string FolderName(string system, string title1, string? title2)
    {
        var name = Sanitize(title1);
        if (!string.IsNullOrWhiteSpace(title2)) name = $"{name} - {Sanitize(title2)}";
        return $"[WUP][{(system == "gcn" ? "NGC" : "WII")}] {name}";
    }

    static string Run(BuildOptions o, IProgress<(int Percent, string Status)> progress, CancellationToken ct)
    {
        void P(int v, string s) { Emit(s); progress.Report((v, s)); }
        var total = System.Diagnostics.Stopwatch.StartNew();
        void Exec(string exe, IEnumerable<string> args, string? cwd = null)
        {
            ct.ThrowIfCancellationRequested();
            var sw = System.Diagnostics.Stopwatch.StartNew();
            Tools.Run(exe, args, cwd, ct);
            Emit($"[time] {Path.GetFileName(exe)} {args.FirstOrDefault()} took {sw.Elapsed.TotalSeconds:F1}s");
        }

        if (o.System is not ("wii" or "gcn" or "dol" or "wiiware")) throw new ArgumentException("unknown system: " + o.System);
        if (o.System != "wiiware" && !File.Exists(o.GamePath)) throw new FileNotFoundException("game file not found", o.GamePath);

        P(2, "Preparing base files...");
        var downloads = BaseFiles.EnsureAsync(o.CommonKey, o.TitleKey,
            new SyncProgress<(int Percent, string Status)>(p => progress.Report((2 + p.Percent * 48 / 100, p.Status))), ct).GetAwaiter().GetResult();

        var work = Path.Combine(Path.GetTempPath(), "TeconMoonWiiVCInjector-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(work);
        try
        {
            P(50, "Copying base files to temporary build directory...");
            var buildDir = Path.Combine(work, "BUILDDIR");
            Tools.CopyDir(Path.Combine(downloads, BaseFiles.Rhf), buildDir);
            if (o.C2wPatch)
            {
                Tools.CopyDir(Path.Combine(downloads, "0005001010004000"), buildDir);
                Tools.CopyDir(Path.Combine(downloads, "0005001010004001"), buildDir);
                var c2w = Path.Combine(buildDir, "code", "c2w.img");
                File.WriteAllBytes(c2w, C2wPatcher.Patch(File.ReadAllBytes(c2w), o.AncastKey, false, Emit));
            }

            P(52, "Generating app.xml and meta.xml");
            var gameId = o.System == "wiiware" ? o.WiiwareTitle : Metadata.ReadGameId(o.GamePath);
            var ids = o.System == "wiiware" ? Metadata.WiiwareIds(gameId) : Metadata.Ids(gameId, o.System);
            WriteMetadata(buildDir, ids, o.Title1, o.Title2, o.DrcUse);

            P(53, "Converting all image sources to expected TGA specification...");
            var meta = Path.Combine(buildDir, "meta");
            Media.WriteTga(o.IconPath, Path.Combine(meta, "iconTex.tga"), 128, 128, 32);
            Media.WriteTga(o.BannerPath, Path.Combine(meta, "bootTvTex.tga"), 1280, 720, 24);
            Media.WriteTga(string.IsNullOrEmpty(o.DrcPath) ? o.BannerPath : o.DrcPath, Path.Combine(meta, "bootDrcTex.tga"), 854, 480, 24);
            if (!string.IsNullOrEmpty(o.LogoPath)) Media.WriteTga(o.LogoPath, Path.Combine(meta, "bootLogoTex.tga"), 170, 42, 32);

            if (!string.IsNullOrEmpty(o.BootSoundPath))
            {
                P(55, "Converting user-provided sound to btsnd format...");
                Media.WriteBtsnd(o.BootSoundPath, Path.Combine(meta, "bootSound.btsnd"), noLoop: !o.BootLoop);
            }

            P(60, "Processing game for NFS Conversion...");
            var wit = Tools.Native("wit");
            var iso = PrepareIso(o, work, wit, Exec, ct);
            IsoReady?.Invoke(iso);

            var tik = Path.Combine(work, "TIKTEMP");
            Exec(wit, ["extract", iso, "--psel", "data", "--psel", "-update", "--files", "+tmd.bin", "--files", "+ticket.bin", "--dest", tik, "-vv1"]);
            File.Copy(Path.Combine(tik, "tmd.bin"), Path.Combine(buildDir, "code", "rvlt.tmd"));
            File.Copy(Path.Combine(tik, "ticket.bin"), Path.Combine(buildDir, "code", "rvlt.tik"));

            P(70, "Converting processed game to NFS format...");
            var patch = o.NfsPatch;
            if (o.System == "wii" && o.ForceCC && string.IsNullOrWhiteSpace(patch)) patch = "-instantcc";
            var nfs = Tools.NfsCommand();
            // The nfs2iso2nfs sources do not embed the Wii common key (the original Windows binary does) and look for
            // wii_common_key.bin in the working directory. Write it for the run and remove it so NUSPacker does not pack it.
            var wiiKeyFile = Path.Combine(buildDir, "content", "wii_common_key.bin");
            File.WriteAllBytes(wiiKeyFile, WiiCommonKey);
            try { Exec(nfs[0], [.. nfs.Skip(1), .. Metadata.NfsArgs(o.System, iso, patch, o.LrPatch, o.Passthrough)], Path.Combine(buildDir, "content")); }
            finally { File.Delete(wiiKeyFile); }
            if (iso.StartsWith(work)) File.Delete(iso);
            if (o.System == "wii" && o.ProController != ProControllerMode.Off)
            {
                var mode = o.ProController == ProControllerMode.Auto ? ProControllerPatch.ModeFor(gameId) : o.ProController;
                if (mode == ProControllerMode.Off)
                    Emit("Wii U Pro Controller not patched: the game needs MotionPlus, which the Pro Controller cannot stand in for");
                else
                {
                    ProControllerPatch.Apply(Path.Combine(buildDir, "code", "fw.img"), ProControllerPatch.ShippedPath(mode));
                    Emit($"Wii U Pro Controller patched into fw.img ({mode switch
                    {
                        ProControllerMode.SidewaysRemote => "acts as a Wii Remote held sideways",
                        ProControllerMode.SidewaysRemoteForOtherM => "acts as a Wii Remote held sideways, aimed with the right stick and turned upright with Y",
                        ProControllerMode.RemoteAndNunchuk or ProControllerMode.RemoteAndNunchukWithoutAiming => "acts as a Wii Remote with a Nunchuk",
                        ProControllerMode.RemoteAndNunchukWithMotionPlus => "acts as a Wii Remote with a Nunchuk and a MotionPlus whose gyroscopes follow the right stick",
                        ProControllerMode.UprightRemote => "acts as a Wii Remote pointed at the screen",
                        _ => "acts as a Classic Controller",
                    }})");
                }
            }
            var nfsFile = Path.Combine(buildDir, "content", "hif_000000.nfs");
            if (!File.Exists(nfsFile) || new FileInfo(nfsFile).Length == 0)
                throw new InvalidOperationException("nfs2iso2nfs did not produce content/hif_000000.nfs, so the package would not contain the game.");

            P(85, "Encrypting contents into installable WUP Package...");
            var outPath = Path.Combine(o.OutputDir, FolderName(o.System, o.Title1, o.Title2));
            Directory.CreateDirectory(outPath);
            // cafe2wii adds files NUSPacker's own rules do not know; it would stop with "not assigned to any content"
            var packer = o.C2wPatch ? NusPackerRules.Cafe2wiJar(Tools.Jar("NUSPacker"), work) : Tools.Jar("NUSPacker");
            Exec(Tools.Java(), ["-jar", packer, "-in", "BUILDDIR", "-out", outPath, "-encryptKeyWith", o.CommonKey], work);
            foreach (var f in new[] { "title.tmd", "title.tik", "title.cert" })
                if (!File.Exists(Path.Combine(outPath, f))) throw new InvalidOperationException($"NUSPacker did not produce {f}.");
            FinishPackage(outPath);
            P(96, "Validating the WUP package...");
            var report = WupValidator.Validate(outPath, o.CommonKey);
            foreach (var l in report.Info) Emit("[wup] " + l);
            foreach (var l in report.Warnings) Emit("[wup] warning: " + l);
            if (!report.Ok)
            {
                foreach (var l in report.Errors) Emit("[wup] ERROR: " + l);
                throw new InvalidOperationException("The generated WUP failed validation, do not install it:\n" + string.Join("\n", report.Errors));
            }
            Emit($"[time] total {total.Elapsed.TotalSeconds:F1}s");
            P(100, "Conversion complete...");
            return outPath;
        }
        finally { try { Directory.Delete(work, true); } catch { } }
    }

    /// <summary>Writes the app.xml and meta.xml of the folder to be packed.</summary>
    internal static void WriteMetadata(string buildDir, TitleIds ids, string line1, string? line2, string drcUse)
    {
        // Installed over the same title, the console keeps the file table it already has (WUP Installer GX2 only installs),
        // so the new content is read at the old offsets. A higher title version here and new content ids (FinishPackage)
        // make it take the new table. Both together worked on a console with the UWUVCI app's packages; neither was tried alone.
        // ponytail: the version is the hours since 2026, so two packages of one hour share it, and its 16 bits end in mid 2033.
        var version = checked((ushort)(DateTime.UtcNow - new DateTime(2026, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalHours);
        var utf8 = new UTF8Encoding(false);
        File.WriteAllText(Path.Combine(buildDir, "code", "app.xml"), Metadata.AppXml(ids, version), utf8);
        File.WriteAllText(Path.Combine(buildDir, "meta", "meta.xml"), Metadata.MetaXml(ids, line1, line2, drcUse, version), utf8);
    }

    /// <summary>What the package needs after NUSPacker: content ids of its own, and the two TMD hashes of the original packer.</summary>
    internal static void FinishPackage(string package)
    {
        // The original app packs with nuspacker.exe 0.4, which leaves the two SHA-256 fields of the TMD (the hash of the
        // content infos at 0x1E4 and the hash of the content records at 0x208) zero; the 0.3-i jar fills them in. A run of
        // both tools on the same input (workflow windows-reference) showed this is the only difference besides random
        // ticket bytes, so match the original that is known to install.
        var path = Path.Combine(package, "title.tmd");
        var tmd = File.ReadAllBytes(path);
        // NUSPacker numbers the contents 0, 1, 2... in every package, and an id is also the file name. The upper half of the new
        // ids comes from the content records; the lower half stays, as the IVs are made from it (WupValidator, procon, fix_wup).
        var records = tmd.AsSpan(0xB04, 0x30 * BinaryPrimitives.ReadUInt16BigEndian(tmd.AsSpan(0x1DE)));
        var prefix = (BinaryPrimitives.ReadUInt32BigEndian(SHA256.HashData(records)) & 0x7FFF0000) | 0x10000;
        for (var at = 0; at < records.Length; at += 0x30)
        {
            var old = BinaryPrimitives.ReadUInt32BigEndian(records[at..]);
            var id = prefix | (old & 0xFFFF);
            BinaryPrimitives.WriteUInt32BigEndian(records[at..], id);
            foreach (var extension in new[] { ".app", ".h3" })
            {
                var file = Path.Combine(package, $"{old:X8}{extension}");
                if (File.Exists(file)) File.Move(file, Path.Combine(package, $"{id:X8}{extension}"));
            }
        }
        Array.Clear(tmd, 0x1E4, 0x20);
        Array.Clear(tmd, 0x208, 0x20);
        File.WriteAllBytes(path, tmd);
    }

    /// <summary>Retail Wii common key (public). Checked by decrypting the first block of a disc partition: it starts with the game id.</summary>
    internal static readonly byte[] WiiCommonKey = Convert.FromHexString("EBE42A225E8593E448D9C5457381AAF7");

    /// <summary>
    /// Puts the saved cheats into the game's main.dol. A cheat that is not a plain memory write (assembly, conditional, pointer) needs a code handler:
    /// with the GeckoLoader tool installed every usable cheat goes in through a code handler; without it, or when it fails, the plain writes are
    /// written into the DOL as before and the others are reported as not applied.
    /// </summary>
    internal static void ApplyWiiCheats(string dolFile, List<Cheat> cheats, string work, CancellationToken ct)
    {
        var usable = cheats.Where(c => c.Unusable == null).ToList();
        var needHandler = usable.Where(c => DolCheats.Writes(c) == null).ToList();
        if (needHandler.Count > 0)
        {
            if (GeckoLoaderTool.Find() != null)
            {
                var why = GeckoLoaderTool.Patch(dolFile, CheatCodes.BuildGct(usable), work, ct);
                if (why == null)
                {
                    Emit($"Cheat codes added to main.dol with a code handler (GeckoLoader): {usable.Count}");
                    foreach (var c in usable) Emit("[cheats] code handler: " + c.Name);
                    return;
                }
                Emit("[cheats] ERROR: the code handler could not be added, so only plain memory writes are applied: " + why);
            }
            else Emit($"[cheats] {needHandler.Count} code(s) need a code handler and the code handler tool is not installed (cheat codes window, Install code handler tool); only plain memory writes are applied");
        }
        var bytes = File.ReadAllBytes(dolFile);
        var (applied, skipped) = DolCheats.Apply(bytes, cheats);
        Emit($"Cheat codes written into main.dol: {applied.Count} of {cheats.Count}");
        foreach (var n in applied) Emit("[cheats] applied: " + n);
        foreach (var n in skipped) Emit("[cheats] not applied: " + n);
        File.WriteAllBytes(dolFile, bytes);
    }

    /// <summary>The cheats the user saved for this Wii disc (6 character id), empty when there are none.</summary>
    internal static List<Cheat> SavedWiiCheats(string gamePath)
    {
        try
        {
            var id = GameHeader.ParseFile(gamePath).RepoId;
            var file = CheatCodes.IsValidId(id) ? CheatCodes.CodesTextPath(id) : "";
            return File.Exists(file) ? CheatCodes.ParseText(File.ReadAllText(file)) : new();
        }
        catch (IOException) { return new(); }
    }

    /// <summary>
    /// Games that freeze on the Wii U when the disc is rebuilt (trimmed): Super Paper Mario freezes after the save slot is chosen and
    /// Pokemon Battle Revolution when the first battle starts. They need the full, untouched disc (UWUVCI compatibility list, and a
    /// console test of this app's untrimmed builds).
    /// </summary>
    internal static bool NeedsFullDisc(string repoId) => repoId.StartsWith("R8P", StringComparison.Ordinal) || repoId.StartsWith("RPB", StringComparison.Ordinal);

    internal static string PrepareIso(BuildOptions o, string work, string wit, Action<string, IEnumerable<string>, string?> exec, CancellationToken ct)
    {
        var iso = Path.Combine(work, "game.iso");
        if (o.System == "wii")
        {
            var game = o.GamePath;
            var cheats = SavedWiiCheats(game);
            var trimming = !(o.DisableTrimming && !o.ForceCC && cheats.Count == 0);
            if (trimming && NeedsFullDisc(GameHeader.ParseFile(game).RepoId))
                Emit("Warning: this game freezes on the Wii U when its disc is trimmed (Super Paper Mario after the save slot, Pokemon Battle Revolution when a battle starts). " +
                     "Tick 'Don't trim game output' and leave out Force CC, saved cheats, the video mode patch and the sharp filter for it.");
            // main.dol is only edited on the extract path below: with the disc left whole these two patches would be dropped without a word
            if (!trimming && (o.VideoModeChange || o.SharpFilter))
                Emit("Warning: the video mode patch and the sharp filter are skipped because the disc is not trimmed (they need the rebuilt disc).");
            // wit extract reads WBFS directly (the extracted tree is identical apart from the image-type line of setup.txt),
            // so the 6+ GB WBFS to ISO copy is only needed when the ISO itself is used without trimming.
            if (game.EndsWith(".wbfs", StringComparison.OrdinalIgnoreCase) && !trimming)
            {
                game = Path.Combine(work, "wbfsconvert.iso");
                exec(wit, ["copy", o.GamePath, "--DEST", game, "--iso", "-ovv"], null);
            }
            if (!trimming)
            {
                return game;
            }
            var extract = Path.Combine(work, "ISOEXTRACT");
            exec(wit, ["extract", game, "--DEST", extract, "--psel", "data,-update", "-ovv"], null);
            if (o.ForceCC) exec(Tools.Native("getexttypepatcher"), [Path.Combine(extract, "sys", "main.dol"), "-nc"], null);
            if (cheats.Count > 0) ApplyWiiCheats(Path.Combine(extract, "sys", "main.dol"), cheats, work, ct);
            if (o.VideoModeChange || o.SharpFilter)
            {
                var dolPath = Path.Combine(extract, "sys", "main.dol");
                var dol = File.ReadAllBytes(dolPath);
                if (o.VideoModeChange)
                {
                    var (found, changed) = VideoModePatcher.Patch(dol, o.VideoTarget);
                    Emit($"Video mode patch ({found} found, {changed} changed)");
                    if (found == 0) throw new InvalidOperationException("Video mode change: no video mode table found in main.dol, the game cannot be patched.");
                }
                if (o.SharpFilter)
                {
                    // after the video mode patch, so a table it made progressive is sharpened too
                    var (found, changed) = VideoModePatcher.Sharpen(dol);
                    Emit($"Sharp filter ({found} video mode tables found, {changed} changed){(found == 0 ? ": the game has no table to sharpen" : "")}");
                }
                File.WriteAllBytes(dolPath, dol);
            }
            string[] copy = ["copy", extract, "--DEST", iso, "-ovv", "--links", "--iso"];
            exec(wit, o.Wiimmfi ? [.. copy, "--wiimmfi"] : copy, null);
            try { Directory.Delete(extract, true); } catch { }  // frees the extracted tree (as big as the game) before the NFS step
            return iso;
        }

        var b = Path.Combine(work, "TEMPISOBASE");
        Tools.CopyDir(Path.Combine(Tools.Root, "BASE"), b);
        Directory.CreateDirectory(Path.Combine(b, "files"));
        var main = Path.Combine(b, "sys", "main.dol");
        switch (o.System)
        {
            case "dol":
                File.Copy(o.GamePath, main, true);
                break;
            case "wiiware":
                File.Copy(Path.Combine(Tools.Root, "DOL", o.Force43 ? "FIX94_wiivc_chan_booter_force43.dol" : "FIX94_wiivc_chan_booter.dol"), main, true);
                File.WriteAllText(Path.Combine(b, "files", "title.txt"), o.WiiwareTitle + "\n", new UTF8Encoding(false));
                break;
            case "gcn":
                // original precedence: force flags, then custom DOL, then forwarder, then default autobooter
                var custom = !string.IsNullOrEmpty(o.CustomDolPath) && !o.Force43 && !o.ForceInterlaced;
                File.Copy(custom ? o.CustomDolPath! : Metadata.GcnBooterPath(o, AppContext.BaseDirectory, Tools.Root), main, true);
                // ISO and GCM are copied; CISO, RVZ and NKit images are unpacked to a plain ISO (Nintendont gets game.iso)
                GcImage.PrepareIso(o.GamePath, Path.Combine(b, "files", "game.iso"), null, ct);
                if (!string.IsNullOrEmpty(o.Game2Path)) GcImage.PrepareIso(o.Game2Path, Path.Combine(b, "files", "disc2.iso"), null, ct);
                // the Gecko and settings files of the game go into the package, next to game.iso: the Teconmoon Nintendont reads them from the virtual disc
                if (!custom) AddPackageFiles(o, Path.Combine(b, "files"), ct);
                break;
        }
        exec(wit, ["copy", b, "--DEST", iso, "-ovv", "--links", "--iso"], null);
        Directory.Delete(b, true);
        return iso;
    }
}
