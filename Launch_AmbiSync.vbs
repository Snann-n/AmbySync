Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\ASUS\AmbiSync"
WshShell.Run """C:\Users\ASUS\AmbiSync\.venv\Scripts\pythonw.exe"" -m ambisync", 0, False
