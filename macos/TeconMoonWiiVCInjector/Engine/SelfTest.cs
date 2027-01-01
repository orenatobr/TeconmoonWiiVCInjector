using System.Text;
using SkiaSharp;

namespace TeconMoonWiiVCInjector;

/// <summary>Console self-test (WIIVC_SELFTEST=1) running unit checks and full builds with the real tools.</summary>
internal static class SelfTest
{
    static int _fail;
    static void Check(string name, bool ok, string? detail = null) { Console.WriteLine($"[{(ok ? "PASS" : "FAIL")}] {name}{(ok || detail == null ? "" : " (" + detail + ")")}"); if (!ok) _fail++; }

    static int Count(string xml) => System.Xml.Linq.XDocument.Parse(xml).Root!.Elements().Count();

    /// <summary>WIIVC_BUILDFILE=game.wbfs|iso builds one real Wii game with the engine (keys from WIIVC_COMMON_KEY / WIIVC_TITLE_KEY) and prints the package size.</summary>
    static int BuildFile(string game)
    {
        var tmp = Path.Combine(Path.GetTempPath(), "wiivc-bf-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(tmp);
        BuildEngine.Log += l => { if (Environment.GetEnvironmentVariable("WIIVC_VERBOSE") == "1") Console.WriteLine("    " + l); };
        var last = -1;
        var prog = new SyncProgress<(int Percent, string Status)>(p => { if (p.Percent != last) { last = p.Percent; Console.WriteLine($"    {p.Percent}% {p.Status}"); } });
        var ck = Environment.GetEnvironmentVariable("WIIVC_COMMON_KEY") ?? ""; var tk = Environment.GetEnvironmentVariable("WIIVC_TITLE_KEY") ?? "";
        BaseFiles.EnsureAsync(ck, tk, prog).GetAwaiter().GetResult();
        var icon = Environment.GetEnvironmentVariable("WIIVC_ICON") is { Length: > 0 } ic ? ic : Png(Path.Combine(tmp, "icon.png"));
        var banner = Environment.GetEnvironmentVariable("WIIVC_BANNER") is { Length: > 0 } bn ? bn : icon;
        var outDir = Environment.GetEnvironmentVariable("WIIVC_OUT") ?? Path.Combine(tmp, "out");
        var system = Environment.GetEnvironmentVariable("WIIVC_SYSTEM") ?? "wii";   // wii, dol, gcn
        var title = Environment.GetEnvironmentVariable("WIIVC_TITLE") ?? Path.GetFileNameWithoutExtension(game);
        var o = new BuildOptions { System = system, GamePath = game, OutputDir = outDir, Title1 = title, IconPath = icon, BannerPath = banner, CommonKey = ck, TitleKey = tk, DrcUse = Environment.GetEnvironmentVariable("WIIVC_DRCUSE") ?? "1" };
        var pkg = BuildEngine.RunAsync(o, prog).GetAwaiter().GetResult();
        var bytes = Directory.GetFiles(pkg).Sum(f => new FileInfo(f).Length);
        Console.WriteLine($"package: {pkg}\nfiles: {Directory.GetFiles(pkg).Length}, total {bytes / 1048576.0:F1} MiB");
        try { Directory.Delete(tmp, true); } catch { }
        return 0;
    }

    /// <summary>WIIVC_VALIDATE=package_dir validates an existing WUP package (optional WIIVC_COMMON_KEY).</summary>
    static int ValidateDir(string dir)
    {
        var sw = System.Diagnostics.Stopwatch.StartNew();
        var rep = WupValidator.Validate(dir, Environment.GetEnvironmentVariable("WIIVC_COMMON_KEY"), (p, s) => Console.WriteLine($"    {p}% {s}"));
        foreach (var l in rep.Info) Console.WriteLine("  info: " + l);
        foreach (var l in rep.Warnings) Console.WriteLine("  warning: " + l);
        foreach (var l in rep.Errors) Console.WriteLine("  ERROR: " + l);
        Console.WriteLine(rep.Ok ? $"VALID ({sw.Elapsed.TotalSeconds:F1}s)" : $"INVALID ({rep.Errors.Count} errors)");
        return rep.Ok ? 0 : 1;
    }

    public static int Run()
    {
        if (Environment.GetEnvironmentVariable("WIIVC_BUILDFILE") is { Length: > 0 } bf) return BuildFile(bf);
        if (Environment.GetEnvironmentVariable("WIIVC_VALIDATE") is { Length: > 0 } vd) return ValidateDir(vd);
        if (Environment.GetEnvironmentVariable("WIIVC_GCCONVERT") is { Length: > 0 } gi)
            return GcConvert(gi, Environment.GetEnvironmentVariable("WIIVC_GCOUT") is { Length: > 0 } go ? go : Path.ChangeExtension(gi, ".converted.iso"));
        if (Environment.GetEnvironmentVariable("WIIVC_TGATEST") is { Length: > 0 } td)
        {   // WIIVC_TGATEST=dir with iconTex.png and bootTvTex.png: writes our TGAs next to them for a byte comparison
            Media.WriteTga(Path.Combine(td, "iconTex.png"), Path.Combine(td, "iconTex.tga"), 128, 128, 32);
            Media.WriteTga(Path.Combine(td, "bootTvTex.png"), Path.Combine(td, "bootTvTex.tga"), 1280, 720, 24);
            Media.WriteTga(Path.Combine(td, "bootTvTex.png"), Path.Combine(td, "bootDrcTex.tga"), 854, 480, 24);
            return 0;
        }
        // WIIVC_PACKAGEFILES=1 runs only the step that needs no keys and no network (the files a GameCube package carries)
        if (Environment.GetEnvironmentVariable("WIIVC_PACKAGEFILES") == "1")
        {
            try { PackageFilesStep(); }
            catch (Exception e) { Console.WriteLine("[FAIL] exception: " + e); _fail++; }
            Console.WriteLine(_fail == 0 ? "ALL OK" : $"{_fail} FAILED");
            return _fail == 0 ? 0 : 1;
        }
        try
        {
            Units(); GcPrepare(); PackageFilesStep(); ToolchainStep();
            // the builds need the Nintendo base files, downloaded with the user's own keys: without them there is nothing to build from
            if (Environment.GetEnvironmentVariable("WIIVC_COMMON_KEY") is { Length: > 0 } || BaseFiles.AllPresent()) Builds();
            else Console.WriteLine("SKIP builds: the base files are not downloaded and WIIVC_COMMON_KEY and WIIVC_TITLE_KEY are not set");
        }
        catch (Exception e) { Console.WriteLine("[FAIL] exception: " + e); _fail++; }
        Console.WriteLine(_fail == 0 ? "ALL OK" : $"{_fail} FAILED");
        return _fail == 0 ? 0 : 1;
    }

    /// <summary>Answers every request with 404 and keeps the addresses asked for.</summary>
    sealed class SpyHandler(List<string> urls) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            urls.Add(request.RequestUri!.AbsoluteUri);
            return Task.FromResult(new HttpResponseMessage(System.Net.HttpStatusCode.NotFound));
        }
    }

    /// <summary>
    /// The Gecko and settings files that go into a GameCube package: through the real GameCube build step (wit builds the ISO), then read back out of the
    /// virtual disc the way the Nintendont loader finds them (<c>codes/&lt;id6&gt;.gct</c>, <c>teconmoon/&lt;id4&gt;.ini</c>).
    /// </summary>
    static void PackageFilesStep()
    {
        var tmp = Path.Combine(Path.GetTempPath(), "wiivc-pf-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(tmp);
        var oldSettings = Environment.GetEnvironmentVariable("WIIVC_SETTINGS");
        Environment.SetEnvironmentVariable("WIIVC_SETTINGS", Path.Combine(tmp, "appdata", "settings.json"));
        var oldFetch = PackageFiles.Fetch;
        try
        {
            var wit = Tools.Native("wit");
            var log = new List<string>();
            void L(string l) => log.Add(l);
            BuildEngine.Log += L;
            string Build(string id, byte revision = 0)
            {
                var game = Path.Combine(tmp, id + ".gcm");
                var bytes = new byte[1 << 20]; Encoding.ASCII.GetBytes(id).CopyTo(bytes, 0); bytes[7] = revision;
                File.WriteAllBytes(game, bytes);
                var iso = BuildEngine.PrepareIso(new BuildOptions { System = "gcn", GamePath = game }, tmp, wit, (exe, args, cwd) => Tools.Run(exe, args, cwd, default), default);
                var ex = Path.Combine(tmp, "ex-" + id + "-" + Guid.NewGuid().ToString("N")[..6]);
                Tools.Run(wit, ["extract", iso, "--DEST", ex, "--psel", "data,-update", "-ovv"], null, default);
                File.Delete(iso);
                return Path.Combine(ex, "files");
            }
            static string Rel(string root, string f) => Path.GetRelativePath(root, f).Replace('\\', '/');
            string[] Files(string root) => Directory.GetFiles(root, "*", SearchOption.AllDirectories).Select(f => Rel(root, f)).OrderBy(f => f, StringComparer.Ordinal).ToArray();
            var fork = PackageFiles.ForkDir;
            PackageFiles.Fetch = (_, _, _) => throw new InvalidOperationException("a game the fork has files for must not read the cheat lists");

            // a game the fork ships files for: its ini, its family ini and both Gecko files, byte for byte, next to game.iso
            var root = Build("GCCE01");
            Check("package files: Crystal Chronicles carries the fork's ini, family ini, Gecko file and static Gecko file next to game.iso",
                Files(root).SequenceEqual(["codes/GCCE01.gct", "codes/GCCE01.static.gct", "game.iso", "teconmoon/GCCE.ini", "teconmoon/GCC_.ini"]),
                string.Join(", ", Files(root)));
            Check("package files: the files in the package are the fork's own, byte for byte",
                File.ReadAllBytes(Path.Combine(root, "codes", "GCCE01.static.gct")).SequenceEqual(File.ReadAllBytes(Path.Combine(fork, "codes", "GCCE01.static.gct")))
                && File.ReadAllBytes(Path.Combine(root, "teconmoon", "GCCE.ini")).SequenceEqual(File.ReadAllBytes(Path.Combine(fork, "teconmoon", "GCCE.ini"))));

            // the settings of the game say Widescreen = False: the widescreen file stays out, the fix (static) stays in
            Directory.CreateDirectory(GameSettings.LibraryDir);
            File.WriteAllText(GameSettings.PathFor("GCCE"), new GameSettings { Widescreen = false }.ToIni("GCCE01", "test"));
            root = Build("GCCE01");
            Check("package files: Widescreen = False keeps the widescreen Gecko file out and the fixing static file in",
                !File.Exists(Path.Combine(root, "codes", "GCCE01.gct")) && File.Exists(Path.Combine(root, "codes", "GCCE01.static.gct")));
            File.Delete(GameSettings.PathFor("GCCE"));

            // a game the fork has nothing for: the widescreen codes listed for its own id, none of the other codes
            var asked = new List<string>();
            PackageFiles.Fetch = (id, rev, _) =>
            {
                asked.Add(id + "/" + rev);
                return Task.FromResult(new List<Cheat>
                {
                    new() { Name = "60 FPS", Source = "Gecko", Lines = { (0x04001000u, 1u) } },
                    new() { Name = "Widescreen (16:9)", Source = "Gecko", Lines = { (0x04002000u, 0x3F400000u) } },
                    new() { Name = "Widescreen alternative", Source = "Gecko", Lines = { (0x04002000u, 0x3F800000u) } },
                    new() { Name = "Widescreen HUD", Source = "Gecko", Lines = { (0x04003000u, 2u) } },
                    new() { Name = "Widescreen from an Action Replay type", Source = "Action Replay", Lines = { (0x74004000u, 0u) }, Unusable = "no Gecko equivalent" },
                });
            };
            root = Build("GALE01");
            var made = Path.Combine(root, "codes", "GALE01.gct");
            Check("package files: a game outside the fork's list gets one Gecko file with its widescreen codes, asked for by its own disc id",
                asked is ["GALE01/0"] && Files(root).SequenceEqual(["codes/GALE01.gct", "game.iso"]) && File.Exists(made));
            Check("package files: that Gecko file holds the widescreen code and its HUD fix, not the 60 FPS code, the duplicate of the same address or the unusable one",
                File.Exists(made) && Convert.ToHexString(File.ReadAllBytes(made)) == Convert.ToHexString(CheatCodes.BuildGct([
                    new Cheat { Name = "w", Lines = { (0x04002000u, 0x3F400000u) } }, new Cheat { Name = "h", Lines = { (0x04003000u, 2u) } }])));

            // no widescreen code listed, or the lists cannot be read: no file, and the build goes on
            // a disc of revision 2 asks for revision 2
            asked.Clear();
            Build("GALE01", 2);
            Check("package files: the revision of the disc (byte 7 of the header) is what the lists are asked for", asked is ["GALE01/2"]);
            // and the lists: revision 0 reads Dolphin's file of the id and the code database, a revision above 0 only Dolphin's file of that revision
            var urls = new List<string>();
            using var spy = new HttpClient(new SpyHandler(urls));
            CheatCodes.DownloadAsync("GALE01", spy, default, exactIdOnly: true).GetAwaiter().GetResult();
            Check("package files: revision 0, exact id: Dolphin's file of the 6 characters and the code database, not the 3 character file",
                urls.Count == 2 && urls[0].EndsWith("/GALE01.ini") && urls[1].EndsWith("txt=GALE01"), string.Join(" ", urls));
            urls.Clear();
            CheatCodes.DownloadAsync("GALE01", spy, default, exactIdOnly: true, revision: 2).GetAwaiter().GetResult();
            Check("package files: revision 2 reads only Dolphin's file of that revision", urls is [var r2] && r2.EndsWith("/GALE01r2.ini"), string.Join(" ", urls));
            urls.Clear();
            CheatCodes.DownloadAsync("GALE01", spy).GetAwaiter().GetResult();
            Check("package files: the cheat window still reads all three lists", urls.Count == 3 && urls[0].EndsWith("/GAL.ini"), string.Join(" ", urls));
            PackageFiles.Fetch = (_, _, _) => Task.FromResult(new List<Cheat> { new() { Name = "60 FPS", Source = "Gecko", Lines = { (0x04001000u, 1u) } } });
            Check("package files: nothing listed for widescreen means no codes folder", Files(Build("GALE01")).SequenceEqual(["game.iso"]));
            PackageFiles.Fetch = (_, _, _) => throw new HttpRequestException("offline");
            log.Clear();
            Check("package files: lists that cannot be read leave the package with game.iso only, and the log says why",
                Files(Build("GALE01")).SequenceEqual(["game.iso"]) && log.Any(l => l.Contains("could not be read") && l.Contains("offline")));
            Check("package files: a disc image with no maker code gets nothing added", Files(Build("GXYZ")).SequenceEqual(["game.iso"]));

            // what the fork's inis point at has to be in the snapshot: an ini that needs its static Gecko file (the heap fix of Crystal Chronicles) never lands without it
            var missing = new List<string>();
            foreach (var ini in Directory.GetFiles(Path.Combine(fork, "teconmoon"), "*.ini"))
                foreach (System.Text.RegularExpressions.Match m in System.Text.RegularExpressions.Regex.Matches(File.ReadAllText(ini), @"/codes/([A-Z0-9]{6}(?:\.static)?\.gct)"))
                    if (!File.Exists(Path.Combine(fork, "codes", m.Groups[1].Value))) missing.Add($"{Path.GetFileName(ini)} -> {m.Groups[1].Value}");
            Check("package files: every Gecko file that an ini of the snapshot names is in the snapshot", missing.Count == 0, string.Join(", ", missing));
            Check("package files: every Gecko file of the snapshot is found by its own disc id",
                Directory.GetFiles(Path.Combine(fork, "codes"), "*.gct").All(f => PackageFiles.ForkFilesFor(Path.GetFileName(f)[..6]).Any(i => i.Path == "codes/" + Path.GetFileName(f))));
            BuildEngine.Log -= L;
        }
        finally
        {
            PackageFiles.Fetch = oldFetch;
            Environment.SetEnvironmentVariable("WIIVC_SETTINGS", oldSettings);
            try { Directory.Delete(tmp, true); } catch { }
        }
    }

    /// <summary>A CISO game goes through the real GameCube build step: it is unpacked to files/game.iso inside the ISO that wit builds.</summary>
    /// <summary>
    /// The whole tool chain on synthetic input, with no Nintendo files and no keys: wit builds a Wii disc, nfs2iso2nfs turns it into the NFS payload,
    /// NUSPacker (on the bundled Java runtime) packs placeholder files around it, and the validator checks the package.
    /// </summary>
    static void ToolchainStep()
    {
        var tmp = Path.Combine(Path.GetTempPath(), "wiivc-tc-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(tmp);
        try
        {
            var wit = Tools.Native("wit");
            Tools.Run(Tools.Java(), ["-version"], null, default);
            Check("toolchain: the bundled Java runtime starts", true);

            var baseDir = Path.Combine(tmp, "WIIBASE");
            Tools.CopyDir(Path.Combine(Tools.Root, "BASE"), baseDir);
            File.Copy(Path.Combine(Tools.Root, "DOL", "nintendont_default_autobooter.dol"), Path.Combine(baseDir, "sys", "main.dol"), true);
            Directory.CreateDirectory(Path.Combine(baseDir, "files"));
            var iso = Path.Combine(tmp, "test.iso");
            Tools.Run(wit, ["copy", baseDir, iso, "--links", "--iso", "--id", "R8PP01"], null, default);
            Check("toolchain: wit builds a Wii disc with the id asked for", Metadata.ReadGameId(iso).StartsWith("R8PP", StringComparison.Ordinal));

            // the folder NUSPacker packs, the way BuildEngine lays it out
            var build = Path.Combine(tmp, "BUILDDIR");
            foreach (var d in new[] { "code", "content", "meta" }) Directory.CreateDirectory(Path.Combine(build, d));
            var htk = System.Security.Cryptography.RandomNumberGenerator.GetBytes(16);
            File.WriteAllBytes(Path.Combine(build, "code", "htk.bin"), htk);
            File.WriteAllBytes(Path.Combine(build, "code", "fw.img"), new byte[0x1000]);   // nfs2iso2nfs wants to find it (it patches it for some options)
            var nfs = Tools.NfsCommand();
            var wiiKeyFile = Path.Combine(build, "content", "wii_common_key.bin");
            File.WriteAllBytes(wiiKeyFile, BuildEngine.WiiCommonKey);
            try { Tools.Run(nfs[0], [.. nfs.Skip(1), .. Metadata.NfsArgs("wii", iso, "", false, true)], Path.Combine(build, "content"), default); }
            finally { File.Delete(wiiKeyFile); }
            var nfsFile = Path.Combine(build, "content", "hif_000000.nfs");
            var head = new byte[0x210];
            using (var fs = File.OpenRead(nfsFile)) fs.ReadExactly(head);
            var first = System.Security.Cryptography.Aes.Create();
            first.Key = htk;
            var disc = Encoding.ASCII.GetString(first.DecryptCbc(head.AsSpan(0x200, 16), new byte[16], System.Security.Cryptography.PaddingMode.None), 0, 6);
            Check("toolchain: nfs2iso2nfs writes the NFS payload of that disc (EGGS header, disc id under htk.bin)", Encoding.ASCII.GetString(head, 0, 4) == "EGGS" && disc == "R8PP01", disc);

            // placeholders for what the Nintendo base files and the image step would put there, so that the package is complete
            var ids = Metadata.Ids("R8PP", "wii");
            File.WriteAllText(Path.Combine(build, "code", "cos.xml"), "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<app type=\"complex\" access=\"777\"><version type=\"unsignedInt\" length=\"4\">1</version></app>");
            BuildEngine.WriteMetadata(build, ids, "Toolchain", null, "1");
            foreach (var f in new[] { "code/fw.tmd", "code/rvlt.tik", "code/rvlt.tmd", "code/frisbiiU.rpx", "code/nn_hai_user.rpl", "meta/iconTex.tga", "meta/bootTvTex.tga", "meta/bootDrcTex.tga" })
                File.WriteAllBytes(Path.Combine(build, f), new byte[512]);
            var outDir = Path.Combine(tmp, "pkg"); Directory.CreateDirectory(outDir);
            var commonKey = Convert.ToHexString(System.Security.Cryptography.RandomNumberGenerator.GetBytes(16));
            Tools.Run(Tools.Java(), ["-jar", Tools.Jar("NUSPacker"), "-in", "BUILDDIR", "-out", outDir, "-encryptKeyWith", commonKey], tmp, default);
            Check("toolchain: NUSPacker writes title.tmd, title.tik and title.cert", new[] { "title.tmd", "title.tik", "title.cert" }.All(f => File.Exists(Path.Combine(outDir, f))));
            if (File.Exists(Path.Combine(outDir, "title.tmd")))
            {
                BuildEngine.FinishPackage(outDir);
                // a package made now must install over an older one of the same title (WUP Installer GX2 only installs):
                // newer title version, and content ids of its own, with the low 16 bits of NUSPacker's, which the IVs use
                var tmd = File.ReadAllBytes(Path.Combine(outDir, "title.tmd"));
                var version = tmd[0x1DC] << 8 | tmd[0x1DD];
                var ids16 = Enumerable.Range(0, tmd[0x1DE] << 8 | tmd[0x1DF]).Select(i => System.Buffers.Binary.BinaryPrimitives.ReadUInt32BigEndian(tmd.AsSpan(0xB04 + 0x30 * i))).ToList();
                var hours = (DateTime.UtcNow - new DateTime(2026, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalHours;
                Check("toolchain: the TMD title version is the hours since 2026, so a rebuild is newer", Math.Abs(version - hours) < 2, $"version {version}");
                Check("toolchain: the content ids are not NUSPacker's 0, 1, 2", ids16.All(id => id >> 16 != 0), string.Join(" ", ids16.Select(id => id.ToString("X8"))));
                Check("toolchain: the content files carry the new ids", ids16.All(id => File.Exists(Path.Combine(outDir, $"{id:X8}.app"))) && Directory.GetFiles(outDir, "*.app").Length == ids16.Count);
                Check("toolchain: the two TMD hashes stay zero, like the original packer's", !tmd.AsSpan(0x1E4, 0x20).ContainsAnyExcept((byte)0) && !tmd.AsSpan(0x208, 0x20).ContainsAnyExcept((byte)0));
                var rep = WupValidator.Validate(outDir, commonKey);
                // the TGA files are placeholders, everything else (TMD, ticket, content hashes, FST, XML, NFS header) is real
                var bad = rep.Errors.Where(er => !er.Contains(".tga")).ToList();
                foreach (var er in bad) Console.WriteLine("    validator: " + er);
                Check("toolchain: the package passes the WUP validator", bad.Count == 0);
                Check("toolchain: the TMD carries the title id of the disc", Convert.ToHexString(File.ReadAllBytes(Path.Combine(outDir, "title.tmd")).AsSpan(0x18C, 8)) == ids.Packed);
            }
        }
        finally { try { Directory.Delete(tmp, true); } catch { } }
    }

    static void GcPrepare()
    {
        var tmp = Path.Combine(Path.GetTempPath(), "wiivc-gc-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(tmp);
        try
        {
            // blocks of 0x8000: a header (no GameCube magic, so the result is not padded to a 1.4 GB disc), a hole, a block of 0xAB
            var head = new byte[0x8000]; Encoding.ASCII.GetBytes("GXYZ").CopyTo(head, 0);
            var data = Enumerable.Repeat((byte)0xAB, 0x8000).ToArray();
            var ciso = new byte[0x8000 + 0x10000];
            Encoding.ASCII.GetBytes("CISO").CopyTo(ciso, 0);
            BitConverter.GetBytes(0x8000u).CopyTo(ciso, 4);
            ciso[8] = 1; ciso[9] = 0; ciso[10] = 1;
            head.CopyTo(ciso, 0x8000); data.CopyTo(ciso, 0x10000);
            var expected = new byte[0x18000]; head.CopyTo(expected, 0); data.CopyTo(expected, 0x10000);
            var game = Path.Combine(tmp, "game.ciso");
            File.WriteAllBytes(game, ciso);

            var wit = Tools.Native("wit");
            var iso = BuildEngine.PrepareIso(new BuildOptions { System = "gcn", GamePath = game }, tmp, wit, (exe, args, cwd) => Tools.Run(exe, args, cwd, default), default);
            var ex = Path.Combine(tmp, "extracted");
            Tools.Run(wit, ["extract", iso, "--DEST", ex, "--psel", "data,-update", "-ovv"], null, default);
            var got = File.ReadAllBytes(Path.Combine(ex, "files", "game.iso"));
            Check("gc build step: a CISO game ends up as game.iso inside the ISO", got.SequenceEqual(expected));
        }
        finally { Directory.Delete(tmp, true); }
    }

    static void Units()
    {
        var w = Metadata.Ids("RSPE", "wii");
        Check("wup hash tree level count is ceil(n/16)", new[] { 0, 1, 15, 16, 17, 1344 }.Select(n => WupValidator.Level(new byte[n][].Select(_ => new byte[20]).ToArray()).Length).SequenceEqual(new[] { 0, 1, 1, 1, 2, 84 }));
        Check("wup hash tree H1 level gets one extra zero group for a multiple of 16 blocks (48272 blocks, a full Wii disc)",
            new[] { 16, 17, 48272 }.Select(n => WupValidator.Level(new byte[n][].Select(_ => new byte[20]).ToArray(), true).Length).SequenceEqual(new[] { 2, 3, 3018 })
            && WupValidator.Level(new byte[16][].Select(_ => new byte[20]).ToArray(), true)[1].SequenceEqual(System.Security.Cryptography.SHA1.HashData(new byte[320])));
        // sharp filter: only a non interlaced, not anti-aliased table with a known blurring filter changes, and its taps keep summing to 64
        {
            byte[] Tab(uint tv, byte aa, byte[] taps) { var m = Mode(tv, 480, 480, 0, 480, 0); m[25] = aa; taps.CopyTo(m, 50); return m; }
            var sharp = new byte[] { 0, 0, 1, 62, 1, 0, 0 };
            var cases = new (string Name, byte[] Table, bool Changes)[]
            {
                ("progressive, libogc deflicker taps", Tab(2, 0, new byte[] { 7, 7, 12, 12, 12, 7, 7 }), true),
                ("progressive, SDK deflicker taps", Tab(2, 0, new byte[] { 8, 8, 10, 12, 10, 8, 8 }), true),
                ("progressive, plain 3 line taps", Tab(2, 0, new byte[] { 0, 0, 21, 22, 21, 0, 0 }), true),
                ("double strike, deflicker taps", Tab(1, 0, new byte[] { 7, 7, 12, 12, 12, 7, 7 }), true),
                ("interlaced keeps its deflicker taps", Tab(0, 0, new byte[] { 7, 7, 12, 12, 12, 7, 7 }), false),
                ("anti-aliased table keeps its blending taps", Tab(2, 1, new byte[] { 8, 8, 10, 12, 10, 8, 8 }), false),
                ("unknown taps are left alone", Tab(2, 0, new byte[] { 5, 5, 14, 26, 14, 0, 0 }), false),
                ("already sharp stays as it is", Tab(2, 0, sharp), false),
            };
            foreach (var (name, table, changes) in cases)
            {
                var dol = new byte[0x40 + 60]; table.CopyTo(dol, 0x40);
                var before = table[50..57];
                var (found, changed) = VideoModePatcher.Sharpen(dol);
                var taps = dol[(0x40 + 50)..(0x40 + 57)];
                Check($"sharp filter: {name}", found == 1 && changed == (changes ? 1 : 0) && taps.Sum(t => t) == 64 && taps.SequenceEqual(changes ? sharp : before));
            }
            // two tables and some noise around them, and the video mode patch first (an interlaced table made progressive is sharpened too)
            var two = new byte[0x200];
            Mode(0, 480, 480, 0, 480, 0).CopyTo(two, 0x40);
            Tab(2, 0, new byte[] { 0, 0, 21, 22, 21, 0, 0 }).CopyTo(two, 0x100);
            var both = VideoModePatcher.Patch(two, VideoTarget.Progressive480);
            var (f2, c2) = VideoModePatcher.Sharpen(two);
            Check("sharp filter: after the 480p patch both tables are sharp", both.Found == 2 && f2 == 2 && c2 == 2
                && two[(0x40 + 50)..(0x40 + 57)].SequenceEqual(sharp) && two[(0x100 + 50)..(0x100 + 57)].SequenceEqual(sharp));
            var none = new byte[0x200];
            Check("sharp filter: a DOL without a table reports nothing found", VideoModePatcher.Sharpen(none) == (0, 0));
        }
        Check("wii ids", w.Hex == "52535045" && w.Text == "RSPE" && w.Packed == "0005000252535045");
        var d = Metadata.Ids("HAXX", "dol");
        Check("dol ids", d.Text == "BOOT" && d.Packed == "0005000248415858");
        Check("wiiware ids", Metadata.WiiwareIds("wlzx").Packed == "00050002574C5A58");
        Check("app.xml has 9 fields", Count(Metadata.AppXml(w)) == 9);
        var meta = Metadata.MetaXml(w, "A & B <C>", "L2", "65537");
        Check("meta.xml has 137 fields", Count(meta) == 137);
        var root = System.Xml.Linq.XDocument.Parse(meta).Root!;
        Check("meta escaping + two lines", root.Element("longname_en")!.Value == "A & B <C>\nL2" && root.Element("shortname_en")!.Value == "A & B <C>"
            && root.Element("product_code")!.Value == "WUP-N-RSPE" && root.Element("drc_use")!.Value == "65537");
        Check("output folder: [WUP][NGC] with colon as dash",
            BuildEngine.FolderName("gcn", "Resident Evil Code: Veronica X", null) == "[WUP][NGC] Resident Evil Code - Veronica X");
        Check("output folder: [WUP][WII] with subtitle and no forbidden characters",
            BuildEngine.FolderName("wii", "Zelda: Skyward?", "Sword/HD.") == "[WUP][WII] Zelda - Skyward - SwordHD");
        Check("nfs wii", string.Join(' ', Metadata.NfsArgs("wii", "g.iso", "-instantcc", true, true)) == "-enc -instantcc -lrpatch -iso g.iso");
        Check("nfs dol", string.Join(' ', Metadata.NfsArgs("dol", "g.iso", "", false, true)) == "-enc -homebrew -passthrough -iso g.iso");
        Check("nfs wiiware", string.Join(' ', Metadata.NfsArgs("wiiware", "g.iso", "-nocc", false, true)) == "-enc -homebrew -nocc -iso g.iso");
        Check("nfs gcn", string.Join(' ', Metadata.NfsArgs("gcn", "g.iso", "", false, false)) == "-enc -homebrew -passthrough -iso g.iso");

        // btsnd: 2 frames mono 16-bit 48k WAV {1,-1}
        static byte[] Wav(int ch, int rate, short[] s)
        {
            var ms = new MemoryStream(); var bw = new BinaryWriter(ms);
            bw.Write("RIFF"u8); bw.Write(36 + s.Length * 2); bw.Write("WAVEfmt "u8); bw.Write(16); bw.Write((short)1); bw.Write((short)ch);
            bw.Write(rate); bw.Write(rate * ch * 2); bw.Write((short)(ch * 2)); bw.Write((short)16); bw.Write("data"u8); bw.Write(s.Length * 2);
            foreach (var v in s) bw.Write(v);
            return ms.ToArray();
        }
        var pcm = Media.WavToStereo48k(Wav(1, 48000, [1, -1]));
        Check("wav mono->stereo", pcm.SequenceEqual(new short[] { 1, 1, -1, -1 }));
        var loop = Media.Btsnd(pcm, false);
        var noLoop = Media.Btsnd(pcm, true);
        Check("btsnd loop layout", loop.Length == 8 + 8 && loop[3] == 2 && loop[7] == 0 && loop[8] == 0 && loop[9] == 1 && loop[12] == 0xFF && loop[13] == 0xFF);
        Check("btsnd noLoop layout", noLoop.Length == 8 + 8 + 4 && noLoop[7] == 3 && noLoop[^4..].All(b => b == 0));
        Check("wav resample 24k->48k length", Media.WavToStereo48k(Wav(2, 24000, new short[2400])).Length == 2 * 2400);
        Check("wav trim 6s", Media.WavToStereo48k(Wav(1, 8000, new short[8000 * 10])).Length == 2 * 288000);

        var h32 = Media.TgaHeader(128, 128, 32);
        Check("tga 32 header", Convert.ToHexString(h32) == "000002000000000000000000" + "8000" + "8000" + "2008");
        Check("tga 24 header", Convert.ToHexString(Media.TgaHeader(1280, 720, 24)) == "000002000000000000000000" + "0005" + "D002" + "1800");
        var tmp = Path.Combine(Path.GetTempPath(), "wiivc-st-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(tmp);
        try
        {
            var png = Png(Path.Combine(tmp, "a.png"));
            Media.WriteTga(png, Path.Combine(tmp, "i.tga"), 128, 128, 32);
            Media.WriteTga(png, Path.Combine(tmp, "b.tga"), 854, 480, 24);
            var i = File.ReadAllBytes(Path.Combine(tmp, "i.tga")); var b = File.ReadAllBytes(Path.Combine(tmp, "b.tga"));
            Check("tga files size/header", i.Length == 18 + 128 * 128 * 4 + 26 && i[2] == 2 && i[16] == 32 && i[17] == 8 && b.Length == 18 + 854 * 480 * 3 + 26 && b[16] == 24 && b[17] == 0);
            // bottom-left origin: PNG top half red, bottom half blue => first stored row (bottom) is blue (BGR = FF 00 00)
            Check("tga rows bottom-up", b[18] == 0xFF && b[19] == 0 && b[20] == 0 && b[^29] == 0 && b[^27] == 0xFF && System.Text.Encoding.ASCII.GetString(b, b.Length - 18, 17) == "TRUEVISION-XFILE.");
        }
        finally { Directory.Delete(tmp, true); }
    }

    /// <summary>WIIVC_GCCONVERT=image [WIIVC_GCOUT=out.iso] unpacks a GameCube image with the same code the build uses and checks the result.
    /// Prints the format, size, a walk of the disc's file table and the SHA-1: the same game in CISO, RVZ and NKit gives the same SHA-1.</summary>
    static int GcConvert(string input, string output)
    {
        BuildEngine.Log += l => Console.WriteLine("    " + l);
        var format = GcImage.Detect(input);
        var h = GameHeader.ParseFile(input);
        Console.WriteLine($"format: {format}; id: {h.RepoId}; name: {h.InternalName}; gamecube: {h.GameType == GameHeader.GcType}");
        var sw = System.Diagnostics.Stopwatch.StartNew();
        GcImage.PrepareIso(input, output, null, default);
        Console.WriteLine($"converted in {sw.Elapsed.TotalSeconds:F1}s to {output}");
        using var f = File.OpenRead(output);
        byte[] Read(long pos, int n) { var b = new byte[n]; f.Position = pos; f.ReadExactly(b); return b; }
        uint Be(byte[] b, int o) => System.Buffers.Binary.BinaryPrimitives.ReadUInt32BigEndian(b.AsSpan(o));
        var magic = Read(0x1C, 4).SequenceEqual(new byte[] { 0xC2, 0x33, 0x9F, 0x3D });
        var ok = magic && f.Length == GcImage.DiscSize;
        Console.WriteLine($"size {f.Length} (a full disc is {GcImage.DiscSize}): {(f.Length == GcImage.DiscSize ? "ok" : "DIFFERENT")}; disc magic: {(magic ? "ok" : "MISSING")}");
        if (magic)
        {
            var fstOff = Be(Read(0x424, 4), 0); var fstSize = Be(Read(0x428, 4), 0);
            var fst = Read(fstOff, (int)fstSize);
            var entries = (int)Be(fst, 8); int files = 0, outside = 0;
            for (var i = 1; i < entries; i++)
            {
                if (fst[i * 12] == 1) continue;
                files++;
                if ((long)Be(fst, i * 12 + 4) + Be(fst, i * 12 + 8) > f.Length) outside++;
            }
            Console.WriteLine($"file table: {files} files, {outside} outside the image: {(outside == 0 ? "ok" : "BAD")}");
            ok &= outside == 0;
        }
        f.Position = 0;
        Console.WriteLine("sha1: " + Convert.ToHexString(System.Security.Cryptography.SHA1.HashData(f)));
        return ok ? 0 : 1;
    }

    static string Png(string path)
    {
        using var bmp = new SKBitmap(64, 64);
        using (var c = new SKCanvas(bmp))
        {
            c.Clear(SKColors.Blue);
            c.DrawRect(0, 0, 64, 32, new SKPaint { Color = SKColors.Red });
        }
        using var fs = File.Create(path);
        bmp.Encode(fs, SKEncodedImageFormat.Png, 100);
        return path;
    }

    static void Builds()
    {
        var tmp = Path.Combine(Path.GetTempPath(), "wiivc-st-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(tmp);
        try
        {
            BuildEngine.Log += l => { if (Environment.GetEnvironmentVariable("WIIVC_VERBOSE") == "1") Console.WriteLine("    " + l); };
            var icon = Png(Path.Combine(tmp, "icon.png"));
            var wav = Path.Combine(tmp, "s.wav");
            var pcm = new short[22050];
            for (var i = 0; i < pcm.Length; i++) pcm[i] = (short)(8000 * Math.Sin(i * 0.1));
            var ms = new MemoryStream(); var bw = new BinaryWriter(ms);
            bw.Write("RIFF"u8); bw.Write(36 + pcm.Length * 2); bw.Write("WAVEfmt "u8); bw.Write(16); bw.Write((short)1); bw.Write((short)1);
            bw.Write(22050); bw.Write(44100); bw.Write((short)2); bw.Write((short)16); bw.Write("data"u8); bw.Write(pcm.Length * 2);
            foreach (var v in pcm) bw.Write(v);
            File.WriteAllBytes(wav, ms.ToArray());

            var commonKey = Environment.GetEnvironmentVariable("WIIVC_COMMON_KEY") ?? "";
            var titleKey = Environment.GetEnvironmentVariable("WIIVC_TITLE_KEY") ?? "";
            Console.WriteLine("downloads: " + BaseFiles.DownloadsDir + ", tools: " + Tools.Root);
            var last = -1;
            var prog = new SyncProgress<(int Percent, string Status)>(p => { if (p.Percent / 10 != last / 10) { last = p.Percent; Console.WriteLine($"    {p.Percent}% {p.Status}"); } });
            BaseFiles.EnsureAsync(commonKey, titleKey, prog).GetAwaiter().GetResult();
            Check("BaseFiles.EnsureAsync", true);

            // synthetic DOL: 0x300 bytes, magic 00 00 01 00, id HAXX at 0x2A0
            var dol = Path.Combine(tmp, "t.dol");
            var dolBytes = new byte[0x300]; dolBytes[2] = 1; Encoding.ASCII.GetBytes("HAXX").CopyTo(dolBytes, 0x2A0);
            File.WriteAllBytes(dol, dolBytes);
            var o = new BuildOptions
            {
                System = "dol", GamePath = dol, OutputDir = Path.Combine(tmp, "out"), Title1 = "Test DOL", IconPath = icon, BannerPath = icon,
                CommonKey = commonKey, TitleKey = titleKey, BootSoundPath = wav,
            };
            VerifyPackage("dol build", RunTracked(o, prog), "0005000248415858", Path.Combine(tmp, "out"));

            // synthetic Wii ISO: wit copy of BASE with a main.dol, header carries the disc id
            var wit = Tools.Native("wit");
            var baseDir = Path.Combine(tmp, "WIIBASE");
            Tools.CopyDir(Path.Combine(Tools.Root, "BASE"), baseDir);
            File.Copy(Path.Combine(Tools.Root, "DOL", "nintendont_default_autobooter.dol"), Path.Combine(baseDir, "sys", "main.dol"), true);
            Directory.CreateDirectory(Path.Combine(baseDir, "files"));
            var iso = Path.Combine(tmp, "test.iso");
            // the disc ID of Super Paper Mario, so the automatic Pro Controller mode has something to find
            Tools.Run(wit, ["copy", baseDir, iso, "--links", "--iso", "--id", "R8PP01"], null, default);
            var id = Metadata.ReadGameId(iso);
            Check("synthetic ISO carries the id asked for", id.StartsWith("R8PP", StringComparison.Ordinal));
            Console.WriteLine("synthetic ISO id: " + id);
            o = new BuildOptions
            {
                System = "wii", GamePath = iso, OutputDir = Path.Combine(tmp, "out"), Title1 = "Test Wii", Title2 = "Line 2", IconPath = icon, BannerPath = icon,
                CommonKey = commonKey, TitleKey = titleKey, ForceCC = true,
            };
            var proLines = new List<string>();
            void CountPro(string l) { if (l.StartsWith("Wii U Pro Controller", StringComparison.Ordinal)) proLines.Add(l); }
            BuildEngine.Log += CountPro;
            VerifyPackage("wii build (ForceCC)", RunTracked(o, prog), "00050002" + Convert.ToHexString(Encoding.Latin1.GetBytes(id)), Path.Combine(tmp, "out"));
            BuildEngine.Log -= CountPro;
            Check("wii build (ForceCC): fw.img got the sideways Wii Remote patch after nfs2iso2nfs, picked by the disc id",
                proLines is [var fromIso] && fromIso.EndsWith("(acts as a Wii Remote held sideways)", StringComparison.Ordinal));

            // WBFS input: same disc as a .wbfs, goes through the extra `wit copy --iso` step
            var wbfsDir = Path.Combine(tmp, "wbfs"); Directory.CreateDirectory(wbfsDir);
            var wbfs = Path.Combine(wbfsDir, "test.wbfs");
            Tools.Run(wit, ["copy", iso, wbfs, "--wbfs"], null, default);
            Check("wbfs file created", File.Exists(wbfs) && File.ReadAllBytes(wbfs).AsSpan(0, 4).SequenceEqual("WBFS"u8.ToArray()));
            o = new BuildOptions
            {
                System = "wii", GamePath = wbfs, OutputDir = Path.Combine(tmp, "out-wbfs"), Title1 = "Test WBFS", IconPath = icon, BannerPath = icon,
                CommonKey = commonKey, TitleKey = titleKey,
            };
            proLines.Clear();
            BuildEngine.Log += CountPro;
            VerifyPackage("wbfs build", RunTracked(o, prog), "00050002" + Convert.ToHexString(Encoding.Latin1.GetBytes(id)), Path.Combine(tmp, "out-wbfs"));
            BuildEngine.Log -= CountPro;
            Check("wbfs build: the disc id is read from a .wbfs too",
                proLines is [var fromWbfs] && fromWbfs.EndsWith("(acts as a Wii Remote held sideways)", StringComparison.Ordinal));

            // GameCube: a 1 MiB file whose header carries GALE01 (the booter, not the disc, is executed on a console)
            var gcm = Path.Combine(tmp, "game.gcm");
            var gcBytes = new byte[1 << 20]; Encoding.ASCII.GetBytes("GALE01").CopyTo(gcBytes, 0);
            File.WriteAllBytes(gcm, gcBytes);
            o = new BuildOptions
            {
                System = "gcn", GamePath = gcm, OutputDir = Path.Combine(tmp, "out-gcn"), Title1 = "Test GC", IconPath = icon, BannerPath = icon,
                CommonKey = commonKey, TitleKey = titleKey,
            };
            VerifyPackage("gcn build", RunTracked(o, prog), "00050002" + Convert.ToHexString("GALE"u8.ToArray()), Path.Combine(tmp, "out-gcn"));

            // WiiWare / vWii NAND title launcher: only a 4 character title id
            o = new BuildOptions
            {
                System = "wiiware", WiiwareTitle = "WTST", OutputDir = Path.Combine(tmp, "out-ww"), Title1 = "Test WiiWare", IconPath = icon, BannerPath = icon,
                CommonKey = commonKey, TitleKey = titleKey,
            };
            VerifyPackage("wiiware build", RunTracked(o, prog), "00050002" + Convert.ToHexString("WTST"u8.ToArray()), Path.Combine(tmp, "out-ww"));
            VideoModeBuild(tmp, icon, commonKey, titleKey, prog);
            CheatsBuild(tmp, icon, commonKey, titleKey, prog);
            C2wStep();
            C2wPackStep(tmp, commonKey);
        }
        finally { try { Directory.Delete(tmp, true); } catch { } }
    }

    static byte[] Mode(uint tv, int efb, int xfb, int y, int h, byte field)
    {
        var m = new byte[60];
        void P16(int o, int v) { m[o] = (byte)(v >> 8); m[o + 1] = (byte)v; }
        m[0] = (byte)(tv >> 24); m[1] = (byte)(tv >> 16); m[2] = (byte)(tv >> 8); m[3] = (byte)tv;
        P16(4, 640); P16(6, efb); P16(8, xfb); P16(10, 40); P16(12, y); P16(14, 640); P16(16, h);
        m[23] = 1; m[24] = field;
        for (var i = 0; i < 24; i++) m[26 + i] = 6;
        new byte[] { 7, 7, 12, 12, 12, 7, 7 }.CopyTo(m, 50);
        return m;
    }

    /// <summary>Saved cheat codes of a Wii disc end up in the main.dol of the rebuilt ISO.</summary>
    static void CheatsBuild(string tmp, string icon, string commonKey, string titleKey, IProgress<(int Percent, string Status)> prog)
    {
        var wit = Tools.Native("wit");
        var baseDir = Path.Combine(tmp, "CHBASE");
        Tools.CopyDir(Path.Combine(Tools.Root, "BASE"), baseDir);
        var dol = new byte[0x400];
        void U32(int o, uint v) { dol[o] = (byte)(v >> 24); dol[o + 1] = (byte)(v >> 16); dol[o + 2] = (byte)(v >> 8); dol[o + 3] = (byte)v; }
        U32(0x00, 0x100); U32(0x48, 0x80003100); U32(0x90, 0x300); U32(0xE0, 0x80003100);
        U32(0xD8, 0x80010000); U32(0xDC, 0x1000); // a BSS area: GeckoLoader places itself from it, as in every real DOL
        // the Wii VI hook pattern and a blr after it, where the GeckoLoader code handler hooks in
        new byte[] { 0x7C, 0xE3, 0x3B, 0x78, 0x38, 0x87, 0x00, 0x34, 0x38, 0xA7, 0x00, 0x38, 0x38, 0xC7, 0x00, 0x4C }.CopyTo(dol, 0x280);
        U32(0x2A0, 0x4E800020);
        File.WriteAllBytes(Path.Combine(baseDir, "sys", "main.dol"), dol);
        Directory.CreateDirectory(Path.Combine(baseDir, "files"));
        var iso = Path.Combine(tmp, "ch.iso");
        Tools.Run(wit, ["copy", baseDir, iso, "--links", "--iso"], null, default);
        var id = GameHeader.ParseFile(iso).RepoId;
        var old = Environment.GetEnvironmentVariable("WIIVC_SETTINGS");
        Environment.SetEnvironmentVariable("WIIVC_SETTINGS", Path.Combine(tmp, "ch-appdata", "settings.json"));
        try
        {
            Directory.CreateDirectory(CheatCodes.LibraryDir);
            File.WriteAllText(CheatCodes.CodesTextPath(id), "$Widescreen\n04003104 3F400000\n$Outside the dol\n04200000 00000001\n");
            BuildEngine.IsoReady = p =>
            {
                var ex = Path.Combine(tmp, "CHBACK");
                Tools.Run(wit, ["extract", p, "--DEST", ex, "--psel", "data,-update", "-ovv"], null, default);
                File.Copy(Path.Combine(ex, "sys", "main.dol"), Path.Combine(tmp, "ch-main.dol"), true);
            };
            var o = new BuildOptions
            {
                System = "wii", GamePath = iso, OutputDir = Path.Combine(tmp, "out-ch"), Title1 = "Test Cheats", IconPath = icon, BannerPath = icon,
                CommonKey = commonKey, TitleKey = titleKey, DisableTrimming = true,
            };
            var log = new List<string>();
            void L(string l) => log.Add(l);
            BuildEngine.Log += L;
            try { BuildEngine.RunAsync(o, prog).GetAwaiter().GetResult(); } finally { BuildEngine.IsoReady = null; BuildEngine.Log -= L; }
            var after = File.ReadAllBytes(Path.Combine(tmp, "ch-main.dol"));
            Check("cheats: the saved code is written into main.dol of the rebuilt ISO (even with trimming disabled)", after.Length >= 0x400 && Convert.ToHexString(after[0x104..0x108]) == "3F400000");
            Check("cheats: the build log says what was and was not applied",
                log.Any(l => l.Contains("1 of 2")) && log.Any(l => l.Contains("applied: Widescreen")) && log.Any(l => l.Contains("not applied: Outside the dol")));
            // a code that needs a code handler (an assembly C2 code), with the handler tool installed or not
            File.WriteAllText(CheatCodes.CodesTextPath(id), "$Widescreen\n04003104 3F400000\n$Asm insert\nC2003200 00000001\n60000000 00000000\n");
            var log2 = new List<string>();
            void L2(string l) => log2.Add(l);
            BuildEngine.Log += L2;
            BuildEngine.IsoReady = p =>
            {
                var ex = Path.Combine(tmp, "CHBACK2");
                Tools.Run(wit, ["extract", p, "--DEST", ex, "--psel", "data,-update", "-ovv"], null, default);
                File.Copy(Path.Combine(ex, "sys", "main.dol"), Path.Combine(tmp, "ch2-main.dol"), true);
            };
            o.OutputDir = Path.Combine(tmp, "out-ch2");
            try { BuildEngine.RunAsync(o, prog).GetAwaiter().GetResult(); } finally { BuildEngine.IsoReady = null; BuildEngine.Log -= L2; }
            var after2 = File.ReadAllBytes(Path.Combine(tmp, "ch2-main.dol"));
            if (GeckoLoaderTool.Find() != null)
            {
                Check("cheats: a code that needs a handler goes in through the code handler (new entry point, larger DOL, logged)",
                    log2.Any(l => l.Contains("with a code handler")) && after2.Length > 0x400 + 0x400
                    && System.Buffers.Binary.BinaryPrimitives.ReadUInt32BigEndian(after2.AsSpan(0xE0)) != 0x80003100);
            }
            else
            {
                Check("cheats: without the code handler tool the plain write still goes in and the handler code is reported as not installed",
                    Convert.ToHexString(after2[0x104..0x108]) == "3F400000" && log2.Any(l => l.Contains("code handler tool is not installed")) && log2.Any(l => l.Contains("not applied: Asm insert")));
            }
        }
        finally { Environment.SetEnvironmentVariable("WIIVC_SETTINGS", old); }
    }

    static void VideoModeBuild(string tmp, string icon, string commonKey, string titleKey, IProgress<(int Percent, string Status)> prog)
    {
        var wit = Tools.Native("wit");
        var baseDir = Path.Combine(tmp, "VMBASE");
        Tools.CopyDir(Path.Combine(Tools.Root, "BASE"), baseDir);
        var dol = new byte[0x400]; // minimal DOL header (one 0x300 byte text section at 0x100) so wit keeps the whole file
        void U32(int o, uint v) { dol[o] = (byte)(v >> 24); dol[o + 1] = (byte)(v >> 16); dol[o + 2] = (byte)(v >> 8); dol[o + 3] = (byte)v; }
        U32(0x00, 0x100); U32(0x48, 0x80003100); U32(0x90, 0x300); U32(0xE0, 0x80003100);
        Mode(0, 480, 480, 0, 480, 0).CopyTo(dol, 0x100); // NTSC interlaced table
        File.WriteAllBytes(Path.Combine(baseDir, "sys", "main.dol"), dol);
        Directory.CreateDirectory(Path.Combine(baseDir, "files"));
        var iso = Path.Combine(tmp, "vm.iso");
        Tools.Run(wit, ["copy", baseDir, iso, "--links", "--iso"], null, default);
        string? seen = null;
        BuildEngine.IsoReady = p =>
        {
            var ex = Path.Combine(tmp, "VMBACK");
            Tools.Run(wit, ["extract", p, "--DEST", ex, "--psel", "data,-update", "-ovv"], null, default);
            seen = Path.Combine(ex, "sys", "main.dol");
            File.Copy(seen, Path.Combine(tmp, "vm-main.dol"), true);
        };
        var o = new BuildOptions
        {
            System = "wii", GamePath = iso, OutputDir = Path.Combine(tmp, "out"), Title1 = "Test VM", IconPath = icon, BannerPath = icon,
            CommonKey = commonKey, TitleKey = titleKey, VideoModeChange = true, VideoTarget = VideoTarget.Pal60,
        };
        try { BuildEngine.RunAsync(o, prog).GetAwaiter().GetResult(); } finally { BuildEngine.IsoReady = null; }
        var after = File.ReadAllBytes(Path.Combine(tmp, "vm-main.dol"));
        Check("video mode: table in rebuilt ISO main.dol changed to EURGB60", after.Length >= 0x400 && after[0x103] == (5 << 2) && dol[0x103] == 0);
        // failure path
        File.WriteAllBytes(Path.Combine(baseDir, "sys", "main.dol"), new byte[0x400]);
        var iso2 = Path.Combine(tmp, "vm2.iso");
        Tools.Run(wit, ["copy", baseDir, iso2, "--links", "--iso"], null, default);
        o.GamePath = iso2;
        try { BuildEngine.RunAsync(o, prog).GetAwaiter().GetResult(); Check("video mode: Found==0 fails", false); }
        catch (InvalidOperationException e) { Check("video mode: Found==0 fails clearly", e.Message.Contains("no video mode table")); }
    }

    static void C2wStep()
    {
        var key = System.Security.Cryptography.RandomNumberGenerator.GetBytes(16);
        var plain = new byte[0x2000];
        plain[0x604] = 0x7F; plain[0x605] = 0x45; plain[0x606] = 0x4C; plain[0x607] = 0x46;
        new byte[] { 0xE3, 0x82, 0x20, 0x20, 0xE5, 0x84, 0x25, 0xB0 }.CopyTo(plain, 0x1000);
        new byte[] { 0xE3, 0x83, 0x30, 0x99, 0xE5, 0x81, 0x35, 0x14 }.CopyTo(plain, 0x1400);
        var img = new byte[0x2200];
        new byte[] { 0xEF, 0xA2, 0x82, 0xD9 }.CopyTo(img, 0);
        using var aes = System.Security.Cryptography.Aes.Create(); aes.Key = key;
        aes.EncryptCbc(plain, new byte[16], System.Security.Cryptography.PaddingMode.None).CopyTo(img, 0x200);
        var dir = Path.Combine(Path.GetTempPath(), "wiivc-c2w-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(Path.Combine(dir, "code"));
        try
        {
            // same two lines BuildEngine runs when C2wPatch is on
            var c2w = Path.Combine(dir, "code", "c2w.img");
            File.WriteAllBytes(c2w, img);
            File.WriteAllBytes(c2w, C2wPatcher.Patch(File.ReadAllBytes(c2w), Convert.ToHexString(key), false, BuildEngine.Emit));
            var back = aes.DecryptCbc(File.ReadAllBytes(c2w).AsSpan(0x200), new byte[16], System.Security.Cryptography.PaddingMode.None);
            Check("c2w step: code/c2w.img patched in place", back[0x1001] == 0xC2 && back[0x1403] == 0x9D);
        }
        finally { Directory.Delete(dir, true); }
    }

    /// <summary>The five files cafe2wii adds under code/ stopped the stock NUSPacker ("did not produce title.tmd"); the patched copy packs them.</summary>
    static void C2wPackStep(string tmp, string commonKey)
    {
        var dl = BaseFiles.DownloadsDir;
        var src = new[] { BaseFiles.Rhf, "0005001010004000", "0005001010004001" }.Select(d => Path.Combine(dl, d)).ToArray();
        if (!src.All(Directory.Exists)) { Console.WriteLine("  SKIP c2w pack: base files are not downloaded yet"); return; }
        var work = Path.Combine(tmp, "c2wpack"); var build = Path.Combine(work, "BUILDDIR");
        foreach (var d in src) Tools.CopyDir(d, build);
        var ids = Metadata.Ids("RTST", "wii");
        File.WriteAllText(Path.Combine(build, "code", "app.xml"), Metadata.AppXml(ids));
        File.WriteAllText(Path.Combine(build, "meta", "meta.xml"), Metadata.MetaXml(ids, "Test", null, "1"));
        Directory.CreateDirectory(Path.Combine(build, "content"));
        var nfs = new byte[4096]; "EGGS"u8.CopyTo(nfs); File.WriteAllBytes(Path.Combine(build, "content", "hif_000000.nfs"), nfs);
        // what nfs2iso2nfs and the image step add in a real build, so the validator sees a complete package
        foreach (var f in new[] { "code/rvlt.tik", "code/rvlt.tmd", "meta/iconTex.tga", "meta/bootTvTex.tga", "meta/bootDrcTex.tga" })
            File.WriteAllBytes(Path.Combine(build, f), new byte[512]);
        string Pack(string jar, string name)
        {
            var o = Path.Combine(work, name); Directory.CreateDirectory(o);
            try { Tools.Run(Tools.Java(), ["-jar", jar, "-in", "BUILDDIR", "-out", o, "-encryptKeyWith", commonKey], work, default); } catch (InvalidOperationException e) { Console.WriteLine($"    {name}: {e.Message.ReplaceLineEndings(" | ")[^Math.Min(500, e.Message.Length)..]}"); }
            return o;
        }
        Check("c2w pack: the stock NUSPacker still refuses the cafe2wii files (the reason for the patched copy)", !File.Exists(Path.Combine(Pack(Tools.Jar("NUSPacker"), "stock"), "title.tmd")));
        var pkg = Pack(NusPackerRules.Cafe2wiJar(Tools.Jar("NUSPacker"), work), "patched");
        Check("c2w pack: the patched NUSPacker produces title.tmd, title.tik and title.cert", new[] { "title.tmd", "title.tik", "title.cert" }.All(f => File.Exists(Path.Combine(pkg, f))));
        if (File.Exists(Path.Combine(pkg, "title.tmd")))
            {
                var rep = WupValidator.Validate(pkg, commonKey);
                // the test images are placeholders, so TGA checks are not meaningful here; everything else (FST, hashes, tmd) is
                var bad = rep.Errors.Where(er => !er.Contains(".tga")).ToList();
                foreach (var er in bad) Console.WriteLine("    validator: " + er);
                Check("c2w pack: the package passes the WUP validator (FST, content hashes, TMD)", bad.Count == 0);
            }
    }

    static long _isoLen;

    /// <summary>Bytes actually allocated on disk (the synthetic ISOs are sparse, so their length overstates the content).</summary>
    static long AllocatedBytes(string path)
    {
        var psi = new System.Diagnostics.ProcessStartInfo("du", ["-k", path]) { RedirectStandardOutput = true };
        using var p = System.Diagnostics.Process.Start(psi)!;
        var kb = long.Parse(p.StandardOutput.ReadToEnd().Split('\t')[0]);
        p.WaitForExit();
        return kb * 1024;
    }

    /// <summary>Runs one build and remembers the size of the ISO that went into nfs2iso2nfs.</summary>
    static string RunTracked(BuildOptions o, IProgress<(int Percent, string Status)> prog)
    {
        _isoLen = 0;
        BuildEngine.IsoReady = p => _isoLen = AllocatedBytes(p);
        try { return BuildEngine.RunAsync(o, prog).GetAwaiter().GetResult(); } finally { BuildEngine.IsoReady = null; }
    }

    static void VerifyPackage(string name, string pkg, string titleId, string outRoot)
    {
        Console.WriteLine($"    package: {Path.GetFileName(pkg)}");
        var files = Directory.GetFiles(pkg);
        var apps = files.Count(f => f.EndsWith(".app"));
        bool has(string n) => File.Exists(Path.Combine(pkg, n));
        var tmd = File.ReadAllBytes(Path.Combine(pkg, "title.tmd"));
        var got = Convert.ToHexString(tmd.AsSpan(0x18C, 8));
        Check($"{name}: title.tmd/tik/cert present", has("title.tmd") && has("title.tik") && has("title.cert"));
        Check($"{name}: at least 15 .app files (got {apps})", apps >= 15);
        // the game lives in the .app files built from content/hif_000000.nfs: the package must be at least as big as the ISO's allocated size
        var total = files.Sum(f => new FileInfo(f).Length);
        Check($"{name}: package holds the game ({total / 1048576.0:F1} MiB >= ISO {_isoLen / 1048576.0:F1} MiB)", _isoLen == 0 || total >= _isoLen);
        Check($"{name}: TMD title id {got} == {titleId}", got.Equals(titleId, StringComparison.OrdinalIgnoreCase));
    }
}
