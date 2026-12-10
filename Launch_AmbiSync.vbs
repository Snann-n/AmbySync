Set fso = CreateObject("Scripting.FileSystemObject")
repoDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = repoDir
WshShell.Run """" & repoDir & "\.venv\Scripts\pythonw.exe"" -m ambisync", 0, False
