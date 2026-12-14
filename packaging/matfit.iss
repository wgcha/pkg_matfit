; AP PKG MatFit 인스톨러 초안 (InnoSetup 6). 입력: packaging\matfit_onedir.spec 결과 dist\matfit\
; 컴파일 예: iscc /DMyAppVersion=0.1.0 packaging\matfit.iss   (버전은 ap_pkg_matfit.__version__과 맞춘다)
; 범위 밖(주석): 코드 서명(SignTool), LS-DYNA·MPI 설치. 솔버 경로는 머신 프로필(AP_PKG_MATFIT_MACHINE_PROFILE)에서 지정한다.

#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif
#define MyAppName "AP_PKG_MatFit"
#define MyAppExe "AP_PKG_MatFit.exe"

[Setup]
AppId={{6E0C5F1A-3B7D-4E8A-9A52-0A9B6C7D8E11}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
OutputBaseFilename=AP_PKG_MatFit_Setup_{#MyAppVersion}
OutputDir=..\dist\installer
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
SetupIconFile=..\src\ap_pkg_matfit\resources\icons\matfit.ico
UninstallDisplayIcon={app}\{#MyAppExe}
; SignTool=... (서명은 범위 밖)

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
Source: "..\dist\matfit\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Dirs]
; 프로젝트 기본 작업 폴더. 제거 시 지우지 않는다(프로젝트 폴더 보존).
Name: "{userdocs}\{#MyAppName}"; Flags: uninsneveruninstall

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Parameters: "gui"; WorkingDir: "{userdocs}\{#MyAppName}"
Name: "{group}\{#MyAppName} 제거"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyAppExe}"; Parameters: "gui"; WorkingDir: "{userdocs}\{#MyAppName}"; Description: "{#MyAppName} 실행"; Flags: nowait postinstall skipifsilent

; [UninstallDelete]에는 프로젝트 폴더(사용자 데이터)를 넣지 않는다.
