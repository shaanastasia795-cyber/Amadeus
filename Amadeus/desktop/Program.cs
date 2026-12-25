using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

[assembly: AssemblyTitle("Amadeus")]
[assembly: AssemblyProduct("Amadeus")]
[assembly: AssemblyDescription("Amadeus · 对话与记忆")]
[assembly: AssemblyVersion("1.0.1.0")]
[assembly: AssemblyFileVersion("1.0.1.0")]
[assembly: AssemblyInformationalVersion("1.0.1")]

internal static class Program {
    public const string Title = "Amadeus · 牧濑红莉栖";
    public static string Root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Amadeus");
    public static string Runtime;
    public static string Report;
    public static bool Testing { get { return Report != null; } }
    public static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
    public static readonly string ExeDir = Path.GetDirectoryName(Application.ExecutablePath);
    static EventWaitHandle activation;
    static RegisteredWaitHandle watcher;
    static Mutex instance;
    static Form window;
    static Label status;

    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr h, int attribute, ref int value, int size);

    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (args.Length == 2 && args[0] == "--check") {
            Report = Path.GetFullPath(args[1]);
            Directory.CreateDirectory(Report);
            Root = Path.Combine(Report, "测试配置");
            Environment.ExitCode = 1;
        }
        try {
            if (!Testing) {
                bool first;
                instance = new Mutex(true, @"Local\Amadeus.Kurisu.Desktop.1", out first);
                activation = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\Amadeus.Kurisu.Activate.1");
                if (!first) {
                    activation.Set();
                    return 0;
                }
            }
            Directory.CreateDirectory(Root);
            AppDomain.CurrentDomain.AssemblyResolve += Resolve;
            Application.ThreadException += (s, e) => Fail(e.Exception);
            window = new Form();
            window.Text = Title;
            window.Name = "Amadeus";
            window.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            window.BackColor = Color.FromArgb(22, 23, 30);
            window.ForeColor = Color.WhiteSmoke;
            window.StartPosition = FormStartPosition.CenterScreen;
            var screen = Screen.PrimaryScreen.WorkingArea;
            var scale = Math.Min(1.6, Math.Max(1.0, screen.Width / 1600.0));
            window.ClientSize = new Size(Math.Min((int)(1300*scale),screen.Width - 64),
                                         Math.Min((int)(810*scale),screen.Height - 86));
            window.MinimumSize = new Size(860, 560);
            window.KeyPreview = true;
            if (Testing) {
                window.ShowInTaskbar = false;
                window.Opacity = 0;
            }
            status = new Label {Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter,
                Text = "正在启动 Amadeus…", Font = new Font("Microsoft YaHei UI", 13f)};
            window.Controls.Add(status);
            window.Shown += Init;
            if (!Testing)
                watcher = ThreadPool.RegisterWaitForSingleObject(activation, delegate(object o, bool expired) {
                    Post(() => {
                        if (window.WindowState == FormWindowState.Minimized) window.WindowState = FormWindowState.Normal;
                        window.BringToFront();
                        window.Activate();
                    });
                }, null, Timeout.Infinite, false);
            Application.Run(window);
        }
        catch (Exception e) { Fail(e); }
        finally {
            if (watcher != null) watcher.Unregister(null);
            if (activation != null) activation.Dispose();
            if (instance != null) instance.Dispose();
        }
        return Environment.ExitCode;
    }

    public static void Post(Action action) {
        if (window == null || window.IsDisposed || !window.IsHandleCreated) return;
        try { window.BeginInvoke(action); } catch (InvalidOperationException) {}
    }

    static async void Init(object sender, EventArgs args) {
        try {
            int dark = 1;
            DwmSetWindowAttribute(window.Handle, 20, ref dark, sizeof(int));
            Runtime = await Task.Run(() => Unpack());
            if (window.IsDisposed) return;
            status.Text = "正在连接对话引擎…";
            await OpenWindow();
        }
        catch (Exception e) { Fail(e); }
    }

    // Delay resolution of the WebView2 assemblies until the embedded files exist.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static Task OpenWindow() {
        return new DesktopWindow(window, status).Start();
    }

    static Assembly Resolve(object sender, ResolveEventArgs e) {
        string name = new AssemblyName(e.Name).Name;
        if (Runtime != null && (name == "Microsoft.Web.WebView2.Core" || name == "Microsoft.Web.WebView2.WinForms"))
            return Assembly.LoadFrom(Path.Combine(Runtime, "WebView2", name + ".dll"));
        return null;
    }

    static bool Complete(string dir) {
        string index = Path.Combine(dir,"contents.tsv");
        if (!File.Exists(index)) return false;
        // Check the full manifest against the embedded ZIP directory. An empty or
        // truncated local index must never authorize removing a previous runtime.
        using (var input = Assembly.GetExecutingAssembly().GetManifestResourceStream("Amadeus.package"))
        using (var archive = new ZipArchive(input, ZipArchiveMode.Read))
        using (var lines = File.OpenText(index)) {
            foreach (var entry in archive.Entries) {
                if (lines.ReadLine() != entry.Length + "\t" + entry.FullName) return false;
                var file = new FileInfo(Path.Combine(dir,entry.FullName));
                if (!file.Exists || file.Length != entry.Length) return false;
            }
            return archive.Entries.Count > 0 && lines.ReadLine() == null;
        }
    }

    static void CleanupRuntimes(string baseDir) {
        string[] directories;
        try {
            if ((File.GetAttributes(baseDir) & FileAttributes.ReparsePoint) != 0) return;
            directories = Directory.GetDirectories(baseDir);
        } catch (IOException) { return; }
          catch (UnauthorizedAccessException) { return; }

        foreach (string dir in directories) {
            string name = Path.GetFileName(dir);
            if (String.Equals(name, Package.Id, StringComparison.OrdinalIgnoreCase)) continue;
            // Package IDs are the first 14 hex digits of the resource hash.
            if (!Regex.IsMatch(name, @"\A[0-9a-fA-F]{14}\z") &&
                !name.StartsWith("install-", StringComparison.OrdinalIgnoreCase) &&
                name.IndexOf(".incomplete-", StringComparison.OrdinalIgnoreCase) < 1) continue;
            try {
                if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint) == 0)
                    Directory.Delete(dir, true);
            } catch (IOException) { /* May still be in use. Retry next launch. */ }
              catch (UnauthorizedAccessException) {}
        }
    }

    static string Unpack() {
        string baseDir = Path.Combine(Root,"Runtime");
        Directory.CreateDirectory(baseDir);
        string dest = Path.Combine(baseDir, Package.Id);
        if (!Complete(dest)) {
            Extract(baseDir, dest);
            if (!Complete(dest)) throw new InvalidDataException("本地资源解压不完整。");
        }
        CleanupRuntimes(baseDir);
        return dest;
    }

    static void Extract(string baseDir, string dest) {
        Post(() => status.Text = "首次运行，正在准备本地资源…");
        string work = Path.Combine(baseDir,"install-" + Guid.NewGuid().ToString("N").Substring(0,10));
        Directory.CreateDirectory(work);
        var index = new StringBuilder();
        using (var input = Assembly.GetExecutingAssembly().GetManifestResourceStream("Amadeus.package")) {
            using (SHA256 sha = SHA256.Create()) {
                string hash = BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();
                if (hash != Package.Hash) throw new InvalidDataException("程序文件不完整。");
            }
            input.Position = 0;
            using (var archive = new ZipArchive(input, ZipArchiveMode.Read)) {
                long total = 0, done = 0;
                int mark = -1;
                foreach (var file in archive.Entries) total += file.Length;
                foreach (var file in archive.Entries) {
                    string target = Path.GetFullPath(Path.Combine(work,file.FullName.Replace('/','\\')));
                    if (!target.StartsWith(work + "\\", StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("无效的资源路径。");
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    using (var src = file.Open())
                    using (var dst = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
                        src.CopyTo(dst);
                    }
                    index.AppendLine(file.Length.ToString() + "\t" + file.FullName);
                    done += file.Length;
                    int progress = (int)(100 * done / total);
                    if (progress != mark) {
                        mark = progress;
                        Post(() => status.Text = "首次运行，正在准备本地资源…  " + progress + "%");
                    }
                }
            }
        }
        File.WriteAllText(Path.Combine(work,"contents.tsv"),index.ToString(),Utf8);
        if (Directory.Exists(dest))
            Directory.Move(dest,dest + ".incomplete-" + DateTime.UtcNow.Ticks);
        Directory.Move(work,dest);
    }

    public static void Fail(Exception e) {
        Environment.ExitCode = 1;
        string text = e.GetBaseException().Message;
        if (Testing) {
            File.WriteAllText(Path.Combine(Report,"error.txt"),e.ToString(),Utf8);
        } else {
            MessageBox.Show("无法继续运行 Amadeus。\n\n" + text +
                "\n\n请检查剩余磁盘空间与 Microsoft Edge WebView2 运行时。",Title,
                MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        if (window != null && !window.IsDisposed) window.Close();
    }
}
