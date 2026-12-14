using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace SmartBusinessInsightsLauncher
{
    internal static class Program
    {
        private const string AppTitle = "Smart Business Insights";
        private const string ImportCheckArgs = "-c \"import streamlit, pandas, numpy, sklearn, joblib, plotly, openpyxl, xlrd\"";

        [DllImport("kernel32.dll")]
        private static extern bool AttachConsole(int dwProcessId);

        private static bool CheckVenv(string venvPy)
        {
            if (!File.Exists(venvPy)) return false;
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = venvPy,
                    Arguments = ImportCheckArgs,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                };
                using (var proc = Process.Start(psi))
                {
                    if (proc == null) return false;
                    proc.WaitForExit(15000);
                    return proc.ExitCode == 0;
                }
            }
            catch
            {
                return false;
            }
        }

        [STAThread]
        private static int Main(string[] args)
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            string indexPy = Path.Combine(baseDir, "index.py");
            string desktopPy = Path.Combine(baseDir, "desktop_app.py");
            string setupBat = Path.Combine(baseDir, "SETUP_AND_RUN.bat");
            string venvPy = Path.Combine(baseDir, ".venv", "Scripts", "python.exe");
            string venvPyw = Path.Combine(baseDir, ".venv", "Scripts", "pythonw.exe");

            bool isCheck = args.Length > 0 && string.Equals(args[0], "--check", StringComparison.OrdinalIgnoreCase);
            if (isCheck)
            {
                AttachConsole(-1);
                bool hasFiles = File.Exists(indexPy) && File.Exists(desktopPy) && File.Exists(setupBat);
                bool venvOk = CheckVenv(venvPy);
                Console.WriteLine(string.Format("EXE check | files={0} | venv={1} | dir={2}", hasFiles, venvOk, baseDir));
                return hasFiles ? 0 : 1;
            }

            if (!File.Exists(indexPy) || !File.Exists(desktopPy))
            {
                MessageBox.Show(
                    "Required application files (index.py / desktop_app.py) were not found in:\n" + baseDir +
                    "\n\nKeep SmartBusinessInsights.exe inside the Smart_Business_Insights project folder.",
                    AppTitle,
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }

            if (CheckVenv(venvPy) && File.Exists(venvPyw))
            {
                var psi = new ProcessStartInfo
                {
                    FileName = venvPyw,
                    Arguments = "\"" + desktopPy + "\"",
                    WorkingDirectory = baseDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                };
                Process.Start(psi);
                return 0;
            }

            if (File.Exists(setupBat))
            {
                var psi = new ProcessStartInfo
                {
                    FileName = "cmd.exe",
                    Arguments = "/c \"\"" + setupBat + "\" --desktop\"",
                    WorkingDirectory = baseDir,
                    UseShellExecute = true,
                };
                Process.Start(psi);
                return 0;
            }

            MessageBox.Show(
                "No runnable Python virtual environment or SETUP_AND_RUN.bat found in:\n" + baseDir,
                AppTitle,
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return 1;
        }
    }
}
