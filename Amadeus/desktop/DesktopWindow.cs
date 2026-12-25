using System;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class DesktopWindow {
    const string Host = "amadeus.local";
    const string Origin = "https://" + Host;
    const string StartPage = Origin + "/web/index.html";
    const int MessageLimit = 100000;
    const int FrameLimit = 4 * ((512 * 1024 + 2) / 3);
    readonly Form form;
    readonly Label loading;
    WebView2 pane;
    CoreWebView2 view;
    private EngineProcess engine;
    readonly Stopwatch uptime = new Stopwatch();
    int retries;
    bool awaitingReset;
    string pendingReset;
    bool closing;

    static bool FitsPipe(string data) {
        if (data.Length > MessageLimit + FrameLimit || data.Contains("\n") || data.Contains("\r"))
            return false;
        if (data.Length <= MessageLimit) return true;
        // Only the base64 portion of one camera frame gets extra space.
        // The engine validates the decoded JPEG before passing it to the model.
        var match = Regex.Match(data, @"""camera""\s*:\s*""data:image/jpeg;base64,([a-zA-Z0-9+/]+={0,2})""");
        if (!match.Success) return false;
        int size = match.Groups[1].Length;
        return size <= FrameLimit && data.Length - size <= MessageLimit &&
            Regex.IsMatch(data, @"""type""\s*:\s*""op""") &&
            Regex.IsMatch(data, @"""op""\s*:\s*""(?:say|view)""");
    }

    [StructLayout(LayoutKind.Sequential)]
    struct FlashInfo {
        public uint Size;
        public IntPtr Window;
        public uint Flags, Count, Timeout;
    }
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool FlashWindowEx(ref FlashInfo info);

    void NotifyProactive() {
        if (Program.Testing || !form.IsHandleCreated || GetForegroundWindow() == form.Handle) return;
        // Taskbar only, with a finite count. Never activate the window or expose the message.
        const uint FLASHW_TRAY = 2;
        var info = new FlashInfo {
            Size = (uint)Marshal.SizeOf(typeof(FlashInfo)), Window = form.Handle,
            Flags = FLASHW_TRAY, Count = 3
        };
        FlashWindowEx(ref info);
    }

    public DesktopWindow(Form window, Label status) {
        form = window;
        loading = status;
        form.FormClosing += delegate {
            closing = true;
            if (pane != null) pane.Dispose();
            if (engine != null) engine.Dispose();
        };
    }

    void Forward(string message) {
        if (!closing && view != null && view.Source == StartPage)
            view.PostWebMessageAsJson(message);
    }

    void StartEngine() {
        var process = engine = new EngineProcess();
        // Callbacks are posted from pipe readers and may still be queued when
        // their process has been replaced. Never let them reach the new call.
        process.Reply = message => Program.Post(() => {
            if (engine == process) Forward(message);
        });
        process.Failed = why => Program.Post(() => Recover(process, why));
        uptime.Restart();
        try {
            process.Start();
        } catch (Exception e) {
            Recover(process, "本机对话引擎启动失败 · " + e.GetType().Name);
            return;
        }
        awaitingReset = true;
        if (pendingReset != null) {
            WriteEngine(pendingReset);
            pendingReset = null;
        }
    }

    async void Recover(EngineProcess source, string reason) {
        if (closing || source != engine) return;
        engine = null;
        Forward(@"{""type"":""disconnected"",""detail"":""本机对话引擎已断开，正在恢复。请在恢复后核对最后一条消息。""}");
        source.Dispose();
        if (uptime.Elapsed >= TimeSpan.FromMinutes(5)) retries = 0;
        if (retries >= 3) {
            Program.Fail(new Exception(reason + "。自动恢复三次仍未成功，请重新启动应用。"));
            return;
        }
        await Task.Delay(1000 << retries++);
        if (!closing) StartEngine();
    }

    void WriteEngine(string data) {
        if (engine == null || awaitingReset) {
            // While the host backs off, keep only the latest fresh handshake.
            // Never replay text, images, PCM or requests against a new process.
            const string type = @"""type""\s*:\s*""reset""";
            const string id = @"""id""\s*:\s*[0-9]{1,16}";
            const string comma = @"\s*,\s*";
            const string reset = @"^\{\s*(?:" + type + comma + id + "|" + id + comma + type + @")\s*\}$";
            if (data.Length > 96 || !Regex.IsMatch(data, reset)) return;
            if (engine == null) {
                pendingReset = data;
                return;
            }
            awaitingReset = false;
        }
        engine.Write(data);
    }

    public async Task Start() {
        CoreWebView2Environment.SetLoaderDllFolderPath(Path.Combine(Program.Runtime,"WebView2"));
        StartEngine();
        pane = new WebView2();
        pane.DefaultBackgroundColor = form.BackColor;
        pane.Dock = DockStyle.Fill;
        form.Controls.Add(pane);
        pane.SendToBack();
        var env = await CoreWebView2Environment.CreateAsync(null,Path.Combine(Program.Root, "Window"));
        if (closing) return;
        await pane.EnsureCoreWebView2Async(env);
        if (closing) return;
        view = pane.CoreWebView2;
        view.SetVirtualHostNameToFolderMapping(Host, Path.Combine(Program.Runtime,"Display"),
            CoreWebView2HostResourceAccessKind.Deny);
        var settings = view.Settings;
        settings.AreDefaultContextMenusEnabled = false;
        settings.AreDevToolsEnabled = false;
        settings.AreBrowserAcceleratorKeysEnabled = false;
        settings.IsStatusBarEnabled = false;
        settings.IsZoomControlEnabled = false;
        settings.IsSwipeNavigationEnabled = false;
        settings.IsGeneralAutofillEnabled = false;
        settings.IsPasswordAutosaveEnabled = false;
        settings.AreHostObjectsAllowed = false;
        view.NavigationStarting += (s, args) => { args.Cancel = args.Uri != StartPage; };
        view.FrameNavigationStarting += (s, args) => { args.Cancel = true; };
        view.NewWindowRequested += (s, args) => { args.Handled = true; };
        view.DownloadStarting += (s, args) => { args.Cancel = true; };
        view.PermissionRequested += (s, args) => {
            // Only request camera permission during the user's click. The mic
            // request follows an asynchronous handshake with the ASR engine.
            bool camera = args.PermissionKind == CoreWebView2PermissionKind.Camera;
            bool mic = args.PermissionKind == CoreWebView2PermissionKind.Microphone;
            bool local = args.Uri == Origin || args.Uri.StartsWith(Origin + "/", StringComparison.OrdinalIgnoreCase);
            if (camera) {
                try { args.SavesInProfile = false; }
                catch (NotImplementedException) { camera = false; }
            }
            args.State = !closing && !Program.Testing && view.Source == StartPage && local &&
                (mic || (camera && args.IsUserInitiated))
                ? CoreWebView2PermissionState.Default : CoreWebView2PermissionState.Deny;
        };
        view.WebMessageReceived += (s, args) => {
            if (args.Source != StartPage || closing) return;
            string data = args.WebMessageAsJson;
            if (data == "\"amadeus-proactive\"") {
                NotifyProactive();
                return;
            }
            if (FitsPipe(data)) WriteEngine(data);
        };
        view.NavigationCompleted += async (s, args) => {
            if (closing) return;
            try {
                if (!args.IsSuccess) throw new Exception("无法打开内置界面 · " + args.WebErrorStatus);
                loading.Hide();
                pane.BringToFront();
                pane.Focus();
                if (Program.Testing) {
                    await DesktopChecks.Run(view, () => engine.KillForCheck());
                    Environment.ExitCode = 0;
                    form.Close();
                }
            } catch (Exception e) { Program.Fail(e); }
        };
        view.Navigate(StartPage);
    }
}

internal sealed class EngineProcess : IDisposable {
    readonly BlockingCollection<string> queue = new BlockingCollection<string>(256);
    readonly Process child = new Process();
    readonly StringBuilder diagnostics = new StringBuilder();
    IntPtr job;
    bool started;
    volatile bool closing;
    public Action<string> Reply;
    public Action<string> Failed;

    public void Start() {
        string home = Path.Combine(Program.Runtime, "Amadeus");
        var info = child.StartInfo;
        info.FileName = Path.Combine(home,"python","python.exe");
        info.Arguments = "-I -X utf8 -B -u desktop\\engine.py";
        info.CreateNoWindow = true;
        info.UseShellExecute = false;
        info.WorkingDirectory = home;
        info.RedirectStandardInput = info.RedirectStandardOutput = info.RedirectStandardError = true;
        info.StandardOutputEncoding = info.StandardErrorEncoding = Program.Utf8;
        info.EnvironmentVariables["AMADEUS_DATA"] = Path.Combine(Program.Root,"data");
        info.EnvironmentVariables["AMADEUS_API_FILE"] = Path.Combine(Program.Root,"api.json");
        info.EnvironmentVariables["AMADEUS_EXE_DIR"] = Program.ExeDir;
        if (Program.Testing) {
            foreach (var name in new [] {"AMADEUS_API_BASE","AMADEUS_MODEL","AMADEUS_API_KEY"})
                info.EnvironmentVariables.Remove(name);
        }
        string voice = Path.Combine(Program.ExeDir, "GPT-SoVITS");
        // Never turn a partial portable installation into a mandatory override.
        string models = Path.Combine(voice, @"GPT_SoVITS\pretrained_models\gsv-v5-pretrained");
        if (String.IsNullOrEmpty(info.EnvironmentVariables["AMADEUS_GSV_HOME"]) &&
            File.Exists(Path.Combine(voice, @"runtime\python.exe")) &&
            File.Exists(Path.Combine(voice, @"tools\portable_runtime.py")) &&
            File.Exists(Path.Combine(models, "s2Gv5dev.pth")) &&
            File.Exists(Path.Combine(models, "vocoder.pth")))
            info.EnvironmentVariables["AMADEUS_GSV_HOME"] = voice;
        child.OutputDataReceived += (s,a) => {
            if (!closing && !String.IsNullOrEmpty(a.Data) && a.Data.StartsWith("{")) Reply(a.Data);
        };
        child.ErrorDataReceived += (s,a) => {
            if (a.Data != null && Program.Testing)
                lock (diagnostics) if (diagnostics.Length < 16000) diagnostics.AppendLine(a.Data);
        };
        child.Exited += (s,a) => {
            if (!closing) Failed("本机对话引擎意外退出");
        };
        child.EnableRaisingEvents = true;
        child.Start();
        started = true;
        job = Lifetime.Own(child.Handle);
        child.BeginErrorReadLine();
        child.BeginOutputReadLine();
        var writer = new Thread(WriteMessages);
        writer.IsBackground = true;
        writer.Start();
    }

    public void Write(string data) {
        if (!closing && !queue.TryAdd(data)) Failed("本机对话引擎未及时读取输入");
    }
    public void KillForCheck() {
        if (!Program.Testing) throw new InvalidOperationException();
        child.Kill();
    }
    void WriteMessages() {
        try {
            using (var pipe = new StreamWriter(child.StandardInput.BaseStream,Program.Utf8)) {
                pipe.AutoFlush = true;
                foreach (var data in queue.GetConsumingEnumerable()) pipe.WriteLine(data);
            }
        } catch (IOException) {} catch (InvalidOperationException) {}
        if (!closing) Failed("本机对话引擎通信中断");
    }
    public void Dispose() {
        closing = true;
        if (started) {
            queue.TryAdd("{\"type\":\"shutdown\"}");
            queue.CompleteAdding();
            if (!child.WaitForExit(3500)) {
                try { child.Kill(); } catch (InvalidOperationException) {}
            }
        }
        if (job != IntPtr.Zero) Lifetime.CloseHandle(job);
        child.Dispose();
        if (Program.Testing) lock(diagnostics)
            File.WriteAllText(Path.Combine(Program.Report,"engine.log"),diagnostics.ToString(),Program.Utf8);
    }
}

// The child and the optional voice process belong to this window's Windows job.
// On a forced exit, the OS closes the last handle and reclaims both processes.
internal static class Lifetime {
    [StructLayout(LayoutKind.Sequential)]
    struct Limits {
        public long PerProcessTime, PerJobTime;
        public uint Flags;
        public UIntPtr MinWorkingSet, MaxWorkingSet;
        public uint ActiveProcesses;
        public UIntPtr Affinity;
        public uint Priority, Scheduling;
        public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes;
        public UIntPtr MaxProcessMemory, MaxJobMemory, PeakProcessMemory, PeakJobMemory;
    }
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr job, int type, ref Limits info, int len);
    [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr job, IntPtr proc);
    [DllImport("kernel32.dll")] internal static extern bool CloseHandle(IntPtr handle);
    public static IntPtr Own(IntPtr handle) {
        var limits = new Limits { Flags = 0x2000 };
        IntPtr job = CreateJobObject(IntPtr.Zero,null);
        if (job == IntPtr.Zero) return job;
        if (SetInformationJobObject(job, 9, ref limits, Marshal.SizeOf(limits)) && AssignProcessToJobObject(job,handle))
            return job;
        CloseHandle(job);
        return IntPtr.Zero;
    }
}
