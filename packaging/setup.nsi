Unicode true
RequestExecutionLevel user
Name "Music Vault ${VERSION}"
OutFile "MusicVault-${VERSION}-setup-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\MusicVault"
SetCompressor /SOLID zlib
Icon "vault.ico"
UninstallIcon "vault.ico"
!include "MUI2.nsh"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MusicVault"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

Section
  IfFileExists "$INSTDIR\Uninstall.exe" 0 +3
  MessageBox MB_OK "请先卸载旧版 Music Vault，工作区将保留。Please uninstall the previous version first." /SD IDOK
  Abort
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File /r "MusicVault-${VERSION}-windows-x64\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\Music Vault.lnk" "$INSTDIR\MusicVault.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "Music Vault"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\MusicVault.exe"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$SMPROGRAMS\Music Vault.lnk"
  DeleteRegKey HKCU "${KEY}"
  !include "remove-files.nsh"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
