using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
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

    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        try
        {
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
    private const string BrowserUnavailable = "轻量版需要系统的 Microsoft Edge WebView2 运行时。可使用完整离线包，或双击 start-journal.cmd 打开网站版。";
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
            var browser = new WebView2 { Dock = DockStyle.Fill };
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

    private void AddDesktopUpdateButton()
    {
        var strip = new ToolStrip { Dock = DockStyle.Top, GripStyle = ToolStripGripStyle.Hidden, TabStop = true };
        var button = new ToolStripButton("检查桌面更新") { Alignment = ToolStripItemAlignment.Right };
        button.Click += async (sender, ev) => {
            button.Enabled = false;
            button.Text = "正在检查桌面更新…";
            try
            {
                byte[] command = Encoding.ASCII.GetBytes("CHECK\n");
                Stream pipe = helper.StandardInput.BaseStream;
                pipe.Write(command, 0, command.Length);
                pipe.Flush();
                string reply = await helper.StandardOutput.ReadLineAsync();
                if (closing) return;
                string message = reply != null && reply.StartsWith("UPDATE ", StringComparison.Ordinal)
                    ? reply.Substring(7) : "未收到桌面更新结果，请重试。";
                MessageBox.Show(this, message, AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            catch (Exception)
            {
                if (!closing)
                    MessageBox.Show(this, "无法取得桌面更新结果。", AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
            finally
            {
                if (!closing) { button.Enabled = true; button.Text = "检查桌面更新"; }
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
        if (helper != null)
        {
            helper.EnableRaisingEvents = false;
            try { helper.StandardInput.Close(); }
            catch (IOException) { /* The helper may already have exited. */ }
            finally { helper.Dispose(); }
        }
    }
}
