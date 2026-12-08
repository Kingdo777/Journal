#define JournalId "Kingdo.WorkJournal.Desktop"

[Setup]
AppId={#JournalId}
AppName=工作手记
AppVersion={#BuildNumber}
AppPublisher=Kingdo
DefaultDirName={localappdata}\Programs\WorkJournal
DisableDirPage=no
AppendDefaultDirName=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile=WorkJournal.ico
UninstallDisplayIcon={app}\WorkJournal.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no

[Tasks]
Name: desktopicon; Description: 创建桌面快捷方式; Flags: unchecked

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{userprograms}\工作手记"; Filename: "{app}\WorkJournal.exe"; WorkingDir: "{app}"; IconFilename: "{app}\WorkJournal.exe"; AppUserModelID: {#JournalId}
Name: "{userdesktop}\工作手记"; Filename: "{app}\WorkJournal.exe"; WorkingDir: "{app}"; IconFilename: "{app}\WorkJournal.exe"; AppUserModelID: {#JournalId}; Tasks: desktopicon

[Run]
Filename: "{app}\WorkJournal.exe"; Description: 打开工作手记; Flags: nowait postinstall skipifsilent

[Messages]
SetupWindowTitle=安装 %1
UninstallAppFullTitle=卸载 %1
ButtonBack=上一步(&B)
ButtonNext=下一步(&N)
ButtonInstall=安装(&I)
ButtonCancel=取消
ButtonFinish=完成(&F)
ButtonWizardBrowse=浏览(&R)…
ButtonOK=确定
ButtonYes=是
ButtonNo=否
WizardSelectDir=选择安装位置
SelectDirDesc=将工作手记安装到哪个文件夹？
SelectDirLabel3=安装文件夹
SelectDirBrowseLabel=如果之前用的是压缩包，请选择原先存放 WorkJournal.exe 的文件夹，以继续使用原有记录和附件。
DiskSpaceMBLabel=需要至少 [mb] MB 可用空间。
DiskSpaceGBLabel=需要至少 [gb] GB 可用空间。
DirExistsTitle=使用现有文件夹
DirExists=该文件夹已存在。要将工作手记安装在这里吗？%n%n%1
BrowseDialogTitle=选择安装文件夹
BrowseDialogLabel=选择文件夹后点击「确定」。
ButtonNewFolder=新建文件夹
WizardSelectTasks=快捷方式
SelectTasksDesc=选择快捷方式
SelectTasksLabel2=安装后可以从开始菜单打开工作手记。
WizardReady=准备安装
ReadyLabel1=工作手记已准备好安装。
ReadyLabel2a=点击「安装」开始安装，或返回修改设置。
ReadyLabel2b=点击「安装」开始安装。
ReadyMemoDir=安装文件夹
ReadyMemoTasks=快捷方式
WizardInstalling=正在安装
InstallingLabel=正在安装工作手记，请稍候。
StatusExtractFiles=正在写入程序文件…
StatusCreateIcons=正在创建快捷方式…
StatusCreateRegistryEntries=正在登记程序…
StatusSavingUninstall=正在保存卸载信息…
FinishedHeadingLabel=工作手记安装完成
FinishedLabel=现在可以从开始菜单打开工作手记。
ClickFinish=点击「完成」关闭安装向导。
ConfirmUninstall=要卸载 %1 吗？工作记录和附件将保存在原位置。
WizardUninstalling=正在卸载
UninstallStatusLabel=正在卸载 %1，请稍候。
StatusUninstalling=正在卸载 %1…
UninstalledAll=%1 已卸载。工作记录和附件保存在原位置。

[Code]
// A patched desktop can run from a versioned directory. Both launch modes use
// the installed Python runtime, which Windows locks for writing while in use.
function FileInUse(Path: String): Boolean;
var
  Stream: TFileStream;
begin
  Result := False;
  if FileExists(Path) then begin
    try
      Stream := TFileStream.Create(Path, fmOpenWrite or fmShareDenyNone);
      Stream.Free;
    except
      Result := True;
    end;
  end;
end;

function ApplicationInUse: Boolean;
begin
  Result := FileInUse(ExpandConstant('{app}\WorkJournal.exe')) or
            FileInUse(ExpandConstant('{app}\runtime\python.exe')) or
            FileInUse(ExpandConstant('{app}\runtime\pythonw.exe'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if ApplicationInUse then
    Result := '请先关闭此安装目录下正在运行的工作手记桌面窗口和网站服务，然后重试。'
  else
    Result := '';
end;

function InitializeUninstall: Boolean;
begin
  Result := not ApplicationInUse;
  if not Result then
    SuppressibleMsgBox('请先关闭工作手记桌面窗口和网站服务，然后重新卸载。', mbError, MB_OK, IDOK);
end;
