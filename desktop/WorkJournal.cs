using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class WorkJournal : Form
{
    private const string AppTitle = "工作手记";
    private Uri home;
    private readonly string dataDirectory;
    private readonly Label status;
    private Process helper;
    private bool closing;
    private bool reportingError;
    private bool checkingRestart;
    private bool checkingForUpdates;
    private Timer restartTimer;
    private WebView2 browser;

    [DllImport("user32.dll")]
    private static extern bool IsWindowEnabled(IntPtr window);

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            TaskbarIdentity.SetProcessId();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string dataDirectory = null;
            if (args.Length == 2 && args[0] == "--data-dir" && !String.IsNullOrWhiteSpace(args[1]))
                dataDirectory = Path.GetFullPath(args[1]);
            else if (args.Length != 0)
                throw new ArgumentException("用法：WorkJournal.exe [--data-dir 数据目录]");

            string root = AppDomain.CurrentDomain.BaseDirectory;
            bool selected = Environment.GetEnvironmentVariable("WORKJOURNAL_GUI_SELECTED") == "1";
            Environment.SetEnvironmentVariable("WORKJOURNAL_GUI_SELECTED", null);
            if (!selected && File.Exists(Path.Combine(root, "journal-install.json")))
            {
                using (Process.Start(new ProcessStartInfo {
                    FileName = Path.Combine(root, "runtime", "pythonw.exe"),
                    Arguments = "-B windows_launcher.py gui" + DataArgument(dataDirectory),
                    WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true
                })) { }
                return 0;
            }
            using (var window = new WorkJournal(dataDirectory))
            {
                Application.Run(window);
                return window.reportingError ? 1 : 0;
            }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    protected override void OnHandleCreated(EventArgs ev)
    {
        base.OnHandleCreated(ev);
        string root = InstallRoot();
        string command = "\"" + Path.Combine(root, "WorkJournal.exe") + "\"" + DataArgument(dataDirectory);
        TaskbarIdentity.SetWindow(Handle, command, Path.Combine(root, "desktop", "WorkJournal.ico") + ",0", AppTitle);
    }

    protected override void DestroyHandle()
    {
        if (IsHandleCreated) TaskbarIdentity.SetWindow(Handle, null, null, null);
        base.DestroyHandle();
    }

    private WorkJournal(string dataDirectory)
    {
        this.dataDirectory = dataDirectory;
        Text = AppTitle;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        var area = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(1320, area.Width), Math.Min(900, area.Height));
        MinimumSize = new Size(Math.Min(460, area.Width), Math.Min(360, area.Height));
        status = new Label {
            Text = "正在启动工作手记…", TextAlign = ContentAlignment.MiddleCenter,
            Dock = DockStyle.Fill, BackColor = Color.White
        };
        Controls.Add(status);
    }

    private static string InstallRoot()
    {
        return Environment.GetEnvironmentVariable("WORKJOURNAL_INSTALL_ROOT") ?? AppDomain.CurrentDomain.BaseDirectory;
    }

    private static string DataArgument(string path)
    {
        if (path == null) return "";
        // GetFullPath rejects embedded quotes. Double trailing backslashes before a closing quote.
        int trailing = path.Length - path.TrimEnd('\\').Length;
        return " --data-dir \"" + path + new string('\\', trailing) + "\"";
    }

    private Process StartHelper()
    {
        var start = new ProcessStartInfo {
            FileName = Path.Combine(InstallRoot(), "runtime", "pythonw.exe"),
            Arguments = "-B windows_host.py desktop --update-control --parent " + Process.GetCurrentProcess().Id + DataArgument(dataDirectory),
            WorkingDirectory = AppDomain.CurrentDomain.BaseDirectory,
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true,
            StandardOutputEncoding = new UTF8Encoding(false)
        };
        start.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        start.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
        return Process.Start(start);
    }

#if SYSTEM_WEBVIEW2
    private const string BrowserUnavailable = "请安装 Microsoft Edge WebView2 运行时后重新打开桌面应用，或双击 start-journal.cmd 使用网站版。";
    private static string BrowserFolder()
    {
        return null; // The WebView2 SDK discovers the installed Evergreen Runtime.
    }
#else
    private const string BrowserUnavailable = "包内 WebView2 运行时无法启动，请将完整发行包重新解压到本机磁盘后再试。";
    private static string BrowserFolder()
    {
        string folder = Path.Combine(InstallRoot(), "runtime", "webview2");
        if (new Uri(folder).IsUnc || new DriveInfo(Path.GetPathRoot(folder)).DriveType == DriveType.Network)
            throw new InvalidOperationException("请将完整发行包解压到本机磁盘，再打开桌面应用。");
        if (!File.Exists(Path.Combine(folder, "msedgewebview2.exe")))
            throw new FileNotFoundException("缺少包内 WebView2 运行时，请重新完整解压发行包。");

        // Unpackaged Win32 apps on Windows 10 need to let the sandboxed renderer read the Fixed Runtime.
        Version os = Environment.OSVersion.Version;
        if (os.Major == 10 && os.Build < 22000)
            PrepareRendererAccess(folder);
        // WebView2 checks the process environment before the CreateAsync argument.
        Environment.SetEnvironmentVariable("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", folder);
        return folder;
    }

    private static void PrepareRendererAccess(string folder)
    {
        const FileSystemRights rights = FileSystemRights.ReadAndExecute;
        const InheritanceFlags children = InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit;
        try
        {
            var security = Directory.GetAccessControl(folder, AccessControlSections.Access);
            var rules = security.GetAccessRules(true, true, typeof(SecurityIdentifier)).Cast<FileSystemAccessRule>();
            bool changed = false;
            foreach (string sid in new[] { "S-1-15-2-2", "S-1-15-2-1" })
            {
                var identity = new SecurityIdentifier(sid);
                if (rules.Any(rule => identity.Equals(rule.IdentityReference) &&
                    rule.AccessControlType == AccessControlType.Allow && (rule.FileSystemRights & rights) == rights &&
                    (rule.InheritanceFlags & children) == children && rule.PropagationFlags == PropagationFlags.None)) continue;
                security.AddAccessRule(new FileSystemAccessRule(identity, rights, children,
                                                               PropagationFlags.None, AccessControlType.Allow));
                changed = true;
            }
            if (changed) Directory.SetAccessControl(folder, security);
        }
        catch (UnauthorizedAccessException error)
        {
            throw new InvalidOperationException("无法为 WebView2 设置运行权限，请将发行包解压到当前用户可写的本机 NTFS 文件夹。", error);
        }
    }

#endif

    protected override async void OnShown(EventArgs args)
    {
        base.OnShown(args);
        try
        {
            string runtime = BrowserFolder();
            helper = StartHelper();
            string response = await helper.StandardOutput.ReadLineAsync();
            if (closing) return;
            bool external = response != null && response.StartsWith("EXTERNAL ", StringComparison.Ordinal);
            home = ReadServiceAddress(response, external);

            helper.SynchronizingObject = this;
            helper.Exited += (sender, ev) => Fail("本地服务意外退出，请重新打开工作手记。");
            helper.EnableRaisingEvents = true;
            status.Text = "正在打开工作手记…";
            browser = new WebView2 { Dock = DockStyle.Fill };
            Controls.Add(browser);
            if (external) AddDesktopUpdateButton();
            status.BringToFront();
            string profile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                          "WorkJournal", "WebView2");
            var environment = await CoreWebView2Environment.CreateAsync(runtime, profile, null);
            if (closing) return;
            await browser.EnsureCoreWebView2Async(environment);
            if (closing) return;
            var core = browser.CoreWebView2;
            core.Settings.IsStatusBarEnabled = false;
            if (File.Exists(Path.Combine(InstallRoot(), "journal-install.json")))
            {
                // The native helper owns restart decisions. The page can only report whether its work is saved.
                await core.AddScriptToExecuteOnDocumentCreatedAsync(
                    "if(window===top && location.origin==='" + home.GetLeftPart(UriPartial.Authority) + "') {" +
                    "window.workJournalAutoRestart=true; let edited=false;" +
                    "for(const name of ['input','change','drop','paste']) addEventListener(name,()=>{edited=true},true);" +
                    "window.workJournalUntouched=()=>!edited;}");
                if (closing) return;
                restartTimer = new Timer { Interval = 5000 };
                restartTimer.Tick += async (sender, ev) => {
                    if (!checkingForUpdates) await CheckForRestart(false);
                };
                restartTimer.Start();
            }
            core.NavigationStarting += OnNavigationStarting;
            core.NewWindowRequested += OnNewWindowRequested;
            core.PermissionRequested += OnPermissionRequested;
            core.NavigationCompleted += (sender, ev) => {
                if (ev.IsSuccess) status.Visible = false;
                else if (ev.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                    Fail("工作手记页面加载失败：" + ev.WebErrorStatus);
            };
            core.ProcessFailed += (sender, ev) => {
                if (ev.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                    ev.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                    Fail("桌面窗口的网页进程已退出，请重新打开工作手记。");
            };
            core.Navigate(home.AbsoluteUri);
        }
        catch (WebView2RuntimeNotFoundException)
        {
            Fail(BrowserUnavailable);
        }
        catch (Exception error)
        {
            Fail(error.Message);
        }
    }

    private async Task<string> UpdateCommand(string command, string prefix)
    {
        byte[] bytes = Encoding.ASCII.GetBytes(command + "\n");
        Stream pipe = helper.StandardInput.BaseStream;
        pipe.Write(bytes, 0, bytes.Length);
        pipe.Flush();
        string reply = await helper.StandardOutput.ReadLineAsync();
        if (reply != null && reply.StartsWith(prefix, StringComparison.Ordinal))
            return reply.Substring(prefix.Length);
        if (reply != null && reply.StartsWith("ERROR ", StringComparison.Ordinal))
            throw new InvalidOperationException(reply.Substring(6));
        throw new IOException("未收到桌面更新服务的答复。");
    }

    private bool CanCheckWindow()
    {
        Uri page;
        return !closing && !reportingError && IsWindowEnabled(Handle) && browser.CoreWebView2 != null &&
            Uri.TryCreate(browser.CoreWebView2.Source, UriKind.Absolute, out page) && IsJournal(page) &&
            (page.AbsolutePath == "/" || page.AbsolutePath == "/index.html");
    }

    private async Task<string> ReadRestartSafety()
    {
        // Older independently hosted sites have no draft API. Only auto-restart an untouched overview there.
        return await browser.ExecuteScriptAsync(
            "(function(){if(document.readyState!=='complete')return false;" +
            "if(typeof window.workJournalCanRestart==='function')return window.workJournalCanRestart()===true;" +
            "if(window.workJournalUntouched?.() && (!location.hash || location.hash.split('?')[0]==='#home')" +
            " && !document.querySelector('dialog[open],[aria-modal=true]'))return true;return null;})()");
    }

    private async Task<bool> CheckForRestart(bool manual)
    {
        if (checkingRestart || !CanCheckWindow()) return false;
        checkingRestart = true;
        bool locked = false;
        try
        {
            string build = await UpdateCommand("STATUS", "PENDING ");
            if (build == "0" || !CanCheckWindow()) return false;
            string safe = await ReadRestartSafety();
            if (!CanCheckWindow() || (!manual && checkingForUpdates)) return false;
            bool approved = false;
            if (safe != "true")
            {
                Text = AppTitle + " · 更新已就绪，等候保存工作";
                if (!manual || safe != "null") return true;
                approved = MessageBox.Show(this, "网页无法判断草稿是否已保存。已保存工作并准备重启桌面吗？",
                    AppTitle, MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                    MessageBoxDefaultButton.Button2) == DialogResult.Yes;
                if (!approved || !CanCheckWindow()) return true;
            }
            // Keep edits from starting between the final draft check and the helper's handoff.
            browser.Enabled = false;
            locked = true;
            if (!approved && await ReadRestartSafety() != "true") return true;
            if (!CanCheckWindow() || (!manual && checkingForUpdates)) return true;
            await UpdateCommand("RESTART", "RESTARTING ");
            if (!closing) Close();
            return true;
        }
        catch (Exception error)
        {
            if (manual) throw;
            if (!closing) Text = AppTitle + " · " + error.Message;
            return false;
        }
        finally
        {
            if (locked && !closing) browser.Enabled = true;
            checkingRestart = false;
        }
    }

    private void AddDesktopUpdateButton()
    {
        var strip = new ToolStrip { Dock = DockStyle.Top, GripStyle = ToolStripGripStyle.Hidden, TabStop = true };
        var button = new ToolStripButton("检查桌面更新") { Alignment = ToolStripItemAlignment.Right };
        button.Click += async (sender, ev) => {
            if (checkingRestart) return;
            checkingForUpdates = true;
            strip.Enabled = false;
            try
            {
                button.Text = "正在检查桌面更新…";
                string message = await UpdateCommand("CHECK", "UPDATE ");
                if (!closing && await CheckForRestart(true)) return;
                if (!closing) MessageBox.Show(this, message, AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            catch (Exception error)
            {
                if (!closing)
                    MessageBox.Show(this, error is InvalidOperationException ? error.Message : "无法与桌面更新服务通信。",
                                    AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
            finally
            {
                checkingForUpdates = false;
                if (!closing) { strip.Enabled = true; button.Text = "检查桌面更新"; }
            }
        };
        strip.Items.Add(button);
        Controls.Add(strip);
        strip.SendToBack();
    }

    private static Uri ReadServiceAddress(string response, bool external)
    {
        if (response != null && response.StartsWith("ERROR ", StringComparison.Ordinal))
            throw new InvalidOperationException(response.Substring(6));
        string prefix = external ? "EXTERNAL " : "READY ";
        if (response == null || !response.StartsWith(prefix, StringComparison.Ordinal))
            throw new InvalidOperationException("本地服务启动失败，未收到就绪通知。");
        string address = response.Substring(prefix.Length);
        Uri url;
        if (Uri.TryCreate(address, UriKind.Absolute, out url) && url.Port > 0)
        {
            string origin = "http://127.0.0.1:" + url.Port.ToString(CultureInfo.InvariantCulture);
            if (address == origin || address == origin + "/") return url;
        }
        throw new InvalidOperationException("本地服务返回了无效的访问地址。");
    }

    private bool IsJournal(Uri url)
    {
        return url.Scheme == home.Scheme && url.Host == home.Host && url.Port == home.Port &&
               url.UserInfo.Length == 0;
    }

    private void OpenInBrowser(Uri url)
    {
        if (url.Scheme != Uri.UriSchemeHttp && url.Scheme != Uri.UriSchemeHttps) return;
        try
        {
            Process.Start(new ProcessStartInfo(url.AbsoluteUri) { UseShellExecute = true });
        }
        catch (Exception error)
        {
            BeginInvoke((Action)(() => {
                if (!closing)
                    MessageBox.Show(this, "打开链接失败：" + error.Message, AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }));
        }
    }

    private void OnNavigationStarting(object sender, CoreWebView2NavigationStartingEventArgs ev)
    {
        Uri url;
        bool valid = Uri.TryCreate(ev.Uri, UriKind.Absolute, out url);
        if (valid && IsJournal(url)) return;
        ev.Cancel = true;
        if (valid && ev.IsUserInitiated) OpenInBrowser(url);
    }

    private void OnNewWindowRequested(object sender, CoreWebView2NewWindowRequestedEventArgs ev)
    {
        ev.Handled = true;
        Uri url;
        if (ev.IsUserInitiated && Uri.TryCreate(ev.Uri, UriKind.Absolute, out url)) OpenInBrowser(url);
    }

    private void OnPermissionRequested(object sender, CoreWebView2PermissionRequestedEventArgs ev)
    {
        Uri url;
        if (ev.PermissionKind == CoreWebView2PermissionKind.ClipboardRead && ev.IsUserInitiated &&
            Uri.TryCreate(ev.Uri, UriKind.Absolute, out url) && IsJournal(url))
            ev.State = CoreWebView2PermissionState.Allow;
    }

    private void Fail(string message)
    {
        if (closing || reportingError) return;
        reportingError = true;
        // Leave the WebView2 event callback before entering a modal message loop.
        BeginInvoke((Action)(() => {
            if (closing) return;
            MessageBox.Show(this, message, AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
        }));
    }

    protected override void OnFormClosing(FormClosingEventArgs ev)
    {
        base.OnFormClosing(ev);
        if (ev.Cancel) return;
        closing = true;
        if (restartTimer != null) restartTimer.Dispose();
        if (helper != null)
        {
            helper.EnableRaisingEvents = false;
            try { helper.StandardInput.Close(); }
            catch (IOException) { /* The helper may already have exited. */ }
            finally { helper.Dispose(); }
        }
    }
}

// The launcher exits before the versioned GUI opens. Explorer must identify both
// executables and the installer shortcuts as the same application across updates.
internal static class TaskbarIdentity
{
    private const string AppId = "Kingdo.WorkJournal.Desktop";
    private static readonly Guid FormatId = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, PreserveSig = false)]
    private static extern void SetCurrentProcessExplicitAppUserModelID(string id);

    internal static void SetProcessId()
    {
        SetCurrentProcessExplicitAppUserModelID(AppId);
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PropertyKey
    {
        public Guid format;
        public uint id;
    }

    // PROPVARIANT with VT_LPWSTR or VT_EMPTY. The native union occupies two pointers.
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct StringVariant
    {
        public ushort type, reserved1, reserved2, reserved3;
        [MarshalAs(UnmanagedType.LPWStr)] public string value;
        private IntPtr padding;
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPropertyStore
    {
        void GetCount(out uint count);
        void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, IntPtr variant);
        void SetValue(ref PropertyKey key, [In] ref StringVariant value);
    }

    [DllImport("shell32.dll", PreserveSig = false)]
    private static extern void SHGetPropertyStoreForWindow(IntPtr window, ref Guid iid,
        [MarshalAs(UnmanagedType.Interface)] out IPropertyStore store);

    private static void Set(IPropertyStore store, uint id, string text)
    {
        var key = new PropertyKey { format = FormatId, id = id };
        var value = new StringVariant { type = (ushort)(text == null ? 0 : 31), value = text };
        store.SetValue(ref key, ref value);
    }

    internal static void SetWindow(IntPtr window, string command, string icon, string displayName)
    {
        Guid iid = typeof(IPropertyStore).GUID;
        IPropertyStore store = null;
        try
        {
            SHGetPropertyStoreForWindow(window, ref iid, out store);
            Set(store, 2, command);
            Set(store, 3, icon);
            Set(store, 4, displayName);
            // Assigning the ID tells Explorer to refresh its relaunch information.
            Set(store, 5, command == null ? null : AppId);
        }
        catch (COMException error)
        {
            Trace.TraceWarning("Could not update taskbar window properties: {0}", error.Message);
        }
        finally
        {
            if (store != null) Marshal.ReleaseComObject(store);
        }
    }
}
