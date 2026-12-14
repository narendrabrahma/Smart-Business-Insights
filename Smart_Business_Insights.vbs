Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir

venvPy = fso.BuildPath(baseDir, ".venv\Scripts\python.exe")
venvPyw = fso.BuildPath(baseDir, ".venv\Scripts\pythonw.exe")
desktopPy = fso.BuildPath(baseDir, "desktop_app.py")
setupBat = fso.BuildPath(baseDir, "SETUP_AND_RUN.bat")

needsSetup = True
If fso.FileExists(venvPy) And fso.FileExists(venvPyw) Then
    rc = shell.Run("""" & venvPy & """ -c ""import streamlit, pandas, numpy, sklearn, joblib, plotly, openpyxl, xlrd""", 0, True)
    If rc = 0 Then needsSetup = False
End If

If needsSetup Then
    shell.Run "cmd /c """ & setupBat & """ --desktop", 1, False
Else
    shell.Run """" & venvPyw & """ """ & desktopPy & """", 0, False
End If
