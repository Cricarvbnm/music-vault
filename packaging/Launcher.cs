using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("Music Vault")]
[assembly: AssemblyProduct("Music Vault")]

static class Launcher {
    [STAThread]
    static int Main() {
        try {
            var root = AppDomain.CurrentDomain.BaseDirectory;
            var runtime = Path.Combine(root, "runtime");
            var start = new ProcessStartInfo(
                Path.Combine(runtime, "pythonw.exe"),
                "-I -B -m music_vault.ui.app"
            );
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            using (var child = Process.Start(start)) {
                if (child != null) {
                    child.WaitForExit();
                    if (child.ExitCode == 0) return 0;
                }
            }
        } catch (Exception) {
            // Show an error dialog below when startup fails.
        }
        MessageBox.Show(
            "无法启动或程序异常退出。请检查程序目录是否完整，或查看本地日志：\n"
                + Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    @"music-vault\cache\logs"
                ),
            "Music Vault",
            MessageBoxButtons.OK,
            MessageBoxIcon.Error
        );
        return 1;
    }
}
