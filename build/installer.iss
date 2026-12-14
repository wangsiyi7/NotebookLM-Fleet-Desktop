; NotebookLM-Fleet Windows x64。支持常规安装和不写卸载项的独立解包。
#ifndef MyAppVersion
  #define MyAppVersion "1.1.0"
#endif
#ifndef PayloadDir
  #define PayloadDir "..\dist\NotebookLM-Fleet"
#endif
#ifndef ReleaseDir
  #define ReleaseDir "..\dist\release\v1.1.0"
#endif

#define MyAppName "NotebookLM-Fleet"
#define MyAppPublisher "NotebookLM-Fleet Open Source"
#define MyAppURL "https://github.com/wangsiyi7/NotebookLM-Fleet-Desktop"
#define MyAppExeName "NotebookLM-Fleet.exe"

[Setup]
AppId={{8D6B4F1C-91F2-47A2-94D9-4E3A9B2F1D01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
VersionInfoVersion={#MyAppVersion}.0
VersionInfoProductName={#MyAppName}
VersionInfoDescription=NotebookLM-Fleet 桌面客户端安装程序
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName=D:\vibecoding\NotebookLM-Fleet\client
UsePreviousAppDir=no
UsePreviousTasks=no
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableDirPage=no
AllowNoIcons=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
OutputDir={#ReleaseDir}
OutputBaseFilename=NotebookLM-Fleet-v{#MyAppVersion}-Setup-win64
SetupIconFile=assets\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Uninstallable=NormalInstall
CreateUninstallRegKey=NormalInstall
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "languages\ChineseSimplified.isl"

[Tasks]
Name: "startmenu"; Description: "在开始菜单中创建快捷方式"; GroupDescription: "快捷方式"; Flags: unchecked; Check: NormalInstall
Name: "desktopicon"; Description: "在桌面创建快捷方式"; GroupDescription: "快捷方式"; Flags: unchecked; Check: NormalInstall

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: startmenu
Name: "{group}\配置 Edge 或 Chrome"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--setup-browser"; Tasks: startmenu
Name: "{group}\启动本地服务"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--server-only --knowledge"; Tasks: startmenu
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"; Tasks: startmenu
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Parameters: "--setup-browser"; Description: "启动 {#MyAppName} 并打开 Edge / Chrome 配置向导"; Flags: nowait postinstall skipifsilent; Check: NormalInstall

[Code]
function NormalInstall: Boolean;
begin
  Result := ExpandConstant('{param:FLEETEXTRACT|0}') <> '1';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpSelectDir) and (Uppercase(ExtractFileDrive(WizardDirValue)) <> 'D:') then
  begin
    SuppressibleMsgBox('请选择 D 盘中的安装目录。', mbError, MB_OK, IDOK);
    Result := False;
  end;
end;
