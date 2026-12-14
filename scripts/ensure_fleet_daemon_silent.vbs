Option Explicit
Dim port, fso, scriptDir, psScript, shell, cmd
port = "8765"
If WScript.Arguments.Count >= 1 Then
    port = WScript.Arguments(0)
End If
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
psScript = fso.BuildPath(scriptDir, "ensure_fleet_daemon.ps1")
Set shell = CreateObject("WScript.Shell")
cmd = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & psScript & """ -Port " & port
shell.Run cmd, 0, False
