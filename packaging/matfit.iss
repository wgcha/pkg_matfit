; AP PKG MatFit 설치 프로그램 (InnoSetup 6.3 이상). 입력: packaging\matfit_onedir.spec 결과 dist\matfit\
; 컴파일: iscc /DMyAppVersion=0.2.0 packaging\matfit.iss   (버전은 ap_pkg_matfit.__version__과 같아야 한다)
; 규칙: docs\contracts\deploy-installer.md
; - 사용자 계정에만 설치한다(관리자 권한 없음). 업데이트·되돌리기는 다른 버전의 설치 파일을 그대로 실행한다.
; - 프로그램 창이 열려 있거나 계산이 도는 동안은 설치하지 않는다. 쉬고 있는 worker는 끝내 달라고 하고 기다린다.
; - 설정(%APPDATA%\ap_pkg_matfit)·프로젝트 폴더·고친 dyna\run_lsdyna_mpp.bat은 덮어쓰지도 지우지도 않는다.
; 범위 밖: 코드 서명(SignTool), LS-DYNA·MPI·Gemini CLI·Codex CLI·Claude Code 설치.

#ifndef MyAppVersion
  #define MyAppVersion "0.2.0"
#endif
#define MyAppName "AP_PKG_MatFit"
#define MyAppExe "AP_PKG_MatFit.exe"

[Setup]
AppId={{6E0C5F1A-3B7D-4E8A-9A52-0A9B6C7D8E11}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
DefaultDirName={autopf}\{#MyAppName}
DisableProgramGroupPage=yes
DefaultGroupName={#MyAppName}
OutputBaseFilename=AP_PKG_MatFit_Setup_{#MyAppVersion}
OutputDir=..\dist\installer
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 설치 폴더에 dyna 배치 수정본과 AI 도구 연결 설정(.gemini·.codex·.mcp.json·.claude)을 쓰므로 Program Files에는 설치하지 않는다
PrivilegesRequired=lowest
; 실행 중 검사는 아래 [Code]가 한다(재시작 관리자가 계산 중인 worker를 끊지 않게)
CloseApplications=no
SetupIconFile=..\src\ap_pkg_matfit\resources\icons\matfit.ico
UninstallDisplayIcon={app}\{#MyAppExe}

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"

[InstallDelete]
; 이전 버전에만 있던 파일이 남아 섞이지 않게 프로그램 폴더를 비우고 새로 넣는다
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\matfit\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; 고친 배치는 그대로 둔다. default는 늘 이 버전의 원본(비교·복구용)이고, 원본 그대로면 새 원본으로 바꾼다
Source: "..\dyna\run_lsdyna_mpp.bat"; DestDir: "{app}\dyna"; Flags: ignoreversion uninsneveruninstall; Check: BatchNotEdited
Source: "..\dyna\run_lsdyna_mpp.bat"; DestDir: "{app}\dyna"; DestName: "run_lsdyna_mpp.default.bat"; Flags: ignoreversion
Source: "..\connect_gemini.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\disconnect_gemini.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\connect_codex.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\disconnect_codex.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\connect_claude.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\disconnect_claude.bat"; DestDir: "{app}"; Flags: ignoreversion

[Dirs]
; 프로젝트 기본 작업 폴더. 제거 시 지우지 않는다(프로젝트 폴더 보존).
Name: "{userdocs}\{#MyAppName}"; Flags: uninsneveruninstall

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; WorkingDir: "{userdocs}\{#MyAppName}"
Name: "{group}\Gemini CLI 연결"; Filename: "{app}\connect_gemini.bat"; WorkingDir: "{app}"
Name: "{group}\Gemini CLI 연결 해제"; Filename: "{app}\disconnect_gemini.bat"; WorkingDir: "{app}"
Name: "{group}\Codex CLI 연결"; Filename: "{app}\connect_codex.bat"; WorkingDir: "{app}"
Name: "{group}\Codex CLI 연결 해제"; Filename: "{app}\disconnect_codex.bat"; WorkingDir: "{app}"
Name: "{group}\Claude Code 연결"; Filename: "{app}\connect_claude.bat"; WorkingDir: "{app}"
Name: "{group}\Claude Code 연결 해제"; Filename: "{app}\disconnect_claude.bat"; WorkingDir: "{app}"
Name: "{group}\{#MyAppName} 제거"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; WorkingDir: "{userdocs}\{#MyAppName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; WorkingDir: "{userdocs}\{#MyAppName}"; Description: "{#MyAppName} 실행"; Flags: nowait postinstall skipifsilent

; [UninstallDelete]에는 프로젝트 폴더·설정 폴더(사용자 데이터)를 넣지 않는다. 설치 폴더의 AI 도구 연결 설정
; (.gemini·.codex·.mcp.json·.claude)도 지우지 않는다(다시 설치하면 이어 쓴다, 해제는 disconnect_*.bat).

[Code]
const
  // 이름은 src\ap_pkg_matfit\infrastructure\execution\frozen_app.py와 같다
  MutexPrefix = 'AP_PKG_MatFit_running_';
  StopFile = '{localappdata}\ap_pkg_matfit\stop_idle_workers';
  StopWaitMs = 15000;

function Running(Kind: String): Boolean;
begin
  Result := CheckForMutexes(MutexPrefix + Kind);
end;

// 쉬는 worker에게 끝내 달라고 하고 기다린다. 계산 중인 worker는 이 신호를 보지 않으므로 끊기지 않는다.
procedure StopIdleWorkers;
var
  Waited: Integer;
begin
  if not Running('worker') then
    Exit;
  ForceDirectories(ExtractFileDir(ExpandConstant(StopFile)));
  SaveStringToFile(ExpandConstant(StopFile), 'setup', False);
  Waited := 0;
  while Running('worker') and (Waited < StopWaitMs) do
  begin
    Sleep(500);
    Waited := Waited + 500;
  end;
  DeleteFile(ExpandConstant(StopFile));
end;

// 설치·제거를 할 수 없는 까닭. 할 수 있으면 빈 글.
function BusyReason: String;
begin
  Result := '';
  if Running('gui') then
    Result := 'AP PKG MatFit 창이 열려 있습니다. 창을 닫고 다시 실행하세요.'
  else if Running('mcp') or Running('cli') then
    Result := 'AI 도구(Gemini·Codex·Claude)나 명령 창에서 AP PKG MatFit을 쓰고 있습니다. 그 창을 닫고 다시 실행하세요.'
  else
  begin
    StopIdleWorkers;
    if Running('worker') then
      Result := '계산이 돌고 있습니다. 계산이 끝난 뒤 다시 실행하세요. 도는 계산은 끊지 않았습니다.';
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := BusyReason;
end;

function InitializeUninstall: Boolean;
var
  Reason: String;
begin
  Reason := BusyReason;
  Result := Reason = '';
  if not Result then
    SuppressibleMsgBox(Reason, mbError, MB_OK, IDOK);
end;

// 설치된 배치가 없거나 지난 설치의 원본(default)과 같으면 새 원본으로 바꾼다.
function BatchNotEdited: Boolean;
var
  Mine, Original: AnsiString;
  Path: String;
begin
  Path := ExpandConstant('{app}\dyna\run_lsdyna_mpp');
  if not FileExists(Path + '.bat') then
    Result := True
  else
    Result := LoadStringFromFile(Path + '.bat', Mine) and LoadStringFromFile(Path + '.default.bat', Original)
      and (Mine = Original);
end;

// 고치지 않은 배치는 제거할 때 함께 지운다(고친 것은 남긴다: 다시 설치하면 이어 쓴다).
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usUninstall) and BatchNotEdited then
    DeleteFile(ExpandConstant('{app}\dyna\run_lsdyna_mpp.bat'));
end;
