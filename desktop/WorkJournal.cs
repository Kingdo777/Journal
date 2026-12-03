using System;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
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

    private Process StartHelper()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string arguments = "-B windows_host.py desktop --parent " + Process.GetCurrentProcess().Id;
        if (dataDirectory != null)
        {
            // GetFullPath rejects embedded quotes. Double trailing backslashes before a closing quote.
            int trailing = dataDirectory.Length - dataDirectory.TrimEnd('\\').Length;
            arguments += " --data-dir \"" + dataDirectory + new string('\\', trailing) + "\"";
        }
        var start = new ProcessStartInfo {
            FileName = Path.Combine(root, "runtime", "pythonw.exe"),
            Arguments = arguments, WorkingDirectory = root,
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true,
            StandardOutputEncoding = new UTF8Encoding(false)
        };
        start.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        start.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
        return Process.Start(start);
    }

    protected override async void OnShown(EventArgs args)
    {
        base.OnShown(args);
        try
        {
            helper = StartHelper();
            string response = await helper.StandardOutput.ReadLineAsync();
            if (closing) return;
            home = ReadServiceAddress(response);

            helper.SynchronizingObject = this;
            helper.Exited += (sender, ev) => Fail("本地服务意外退出，请重新打开工作手记。");
            helper.EnableRaisingEvents = true;
            status.Text = "正在打开工作手记…";
            var browser = new WebView2 { Dock = DockStyle.Fill };
            Controls.Add(browser);
            status.BringToFront();
            string profile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                          "WorkJournal", "WebView2");
            var environment = await CoreWebView2Environment.CreateAsync(null, profile, null);
            if (closing) return;
            await browser.EnsureCoreWebView2Async(environment);
            if (closing) return;
            var core = browser.CoreWebView2;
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
            Fail("请安装 Microsoft Edge WebView2 Evergreen 运行时（x64），然后重新打开工作手记。");
        }
        catch (Exception error)
        {
            Fail(error.Message);
        }
    }

    private static Uri ReadServiceAddress(string response)
    {
        if (response != null && response.StartsWith("ERROR ", StringComparison.Ordinal))
            throw new InvalidOperationException(response.Substring(6));
        if (response == null || !response.StartsWith("READY ", StringComparison.Ordinal))
            throw new InvalidOperationException("本地服务启动失败，未收到就绪通知。");
        string address = response.Substring(6);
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
