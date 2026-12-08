using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using System.Windows.Forms;

// Runs against the installed GUI and the downloaded GUI in separate processes.
// Creating the form's HWND exercises its actual shell integration without starting a journal.
internal static class TaskbarIdentityProbe
{
    private const string AppId = "Kingdo.WorkJournal.Desktop";

    [StructLayout(LayoutKind.Sequential)]
    private struct PropertyKey
    {
        public Guid format;
        public uint id;
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPropertyStore
    {
        void GetCount(out uint count);
        void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, IntPtr value);
    }

    [ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int capacity,
            IntPtr findData, uint flags);
    }

    [DllImport("shell32.dll", PreserveSig = false)]
    private static extern void SHGetPropertyStoreForWindow(IntPtr window, ref Guid iid,
        [MarshalAs(UnmanagedType.Interface)] out IPropertyStore store);

    [DllImport("shell32.dll", PreserveSig = false)]
    private static extern void GetCurrentProcessExplicitAppUserModelID(out IntPtr appId);

    [DllImport("ole32.dll")]
    private static extern int PropVariantClear(IntPtr value);

    private static string ReadAppModelProperty(IPropertyStore store, uint id)
    {
        var key = new PropertyKey { format = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), id = id };
        // Native 64-bit PROPVARIANT: 8-byte header and 16-byte value union.
        IntPtr value = Marshal.AllocCoTaskMem(24);
        Marshal.Copy(new byte[24], 0, value, 24);
        try
        {
            store.GetValue(ref key, value);
            return Marshal.ReadInt16(value) == 31 ? Marshal.PtrToStringUni(Marshal.ReadIntPtr(value, 8)) : null;
        }
        finally { PropVariantClear(value); Marshal.FreeCoTaskMem(value); }
    }

    private static void CheckShortcut(string path, string expectedTarget)
    {
        var link = Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("00021401-0000-0000-C000-000000000046")));
        try
        {
            ((IPersistFile)link).Load(path, 0);
            var target = new StringBuilder(32768);
            ((IShellLinkW)link).GetPath(target, target.Capacity, IntPtr.Zero, 0);
            if (!String.Equals(target.ToString(), expectedTarget, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Shortcut " + path + ": expected " + expectedTarget + ", got " + target);
            string id = ReadAppModelProperty((IPropertyStore)link, 5);
            if (id != AppId) throw new InvalidOperationException("Shortcut AppUserModelID: expected " + AppId + ", got " + id);
        }
        finally { Marshal.ReleaseComObject(link); }
    }

    private static void CheckWindow(Form form, string root, string dataDirectory)
    {
        Guid iid = typeof(IPropertyStore).GUID;
        IPropertyStore store;
        SHGetPropertyStoreForWindow(form.Handle, ref iid, out store);
        try
        {
            string command = "\"" + Path.Combine(root, "WorkJournal.exe") + "\"";
            if (dataDirectory != null) command += " --data-dir \"" + dataDirectory + "\"";
            string[] expected = {command, Path.Combine(root, "desktop", "WorkJournal.ico") + ",0", "工作手记", AppId};
            for (int i = 0; i < expected.Length; i++)
            {
                uint id = (uint)(2 + i);
                string actual = ReadAppModelProperty(store, id);
                if (expected[i] != actual)
                    throw new InvalidOperationException("Window property " + id + ": expected " + expected[i] + ", got " + actual);
            }
        }
        finally { Marshal.ReleaseComObject(store); }
    }

    [STAThread]
    private static void Main(string[] args)
    {
        if (args[0] == "--shortcut")
        {
            CheckShortcut(args[1], args[2]);
            Console.WriteLine("Verified Start menu shortcut target and AppUserModelID.");
            return;
        }
        string root = Path.GetFullPath(args[0]);
        Environment.SetEnvironmentVariable("WORKJOURNAL_INSTALL_ROOT", root);
        var gui = Assembly.LoadFrom(Path.GetFullPath(args[1]));
        gui.GetType("TaskbarIdentity", true).GetMethod("SetProcessId", BindingFlags.NonPublic | BindingFlags.Static).Invoke(null, null);
        IntPtr id;
        GetCurrentProcessExplicitAppUserModelID(out id);
        try
        {
            if (Marshal.PtrToStringUni(id) != AppId) throw new InvalidOperationException("Unexpected process AppUserModelID");
        }
        finally { Marshal.FreeCoTaskMem(id); }

        const BindingFlags hiddenInstance = BindingFlags.Instance | BindingFlags.NonPublic;
        foreach (string data in new[] { null, Path.Combine(root, "Journal Data") })
        {
            using (var form = (Form)Activator.CreateInstance(gui.GetType("WorkJournal", true), hiddenInstance, null, new object[] {data}, null))
            {
                CheckWindow(form, root, data);
                typeof(Control).GetMethod("RecreateHandle", hiddenInstance).Invoke(form, null);
                CheckWindow(form, root, data);
            }
        }
        Console.WriteLine("Verified taskbar identity and stable relaunch settings for " + args[1]);
    }
}
