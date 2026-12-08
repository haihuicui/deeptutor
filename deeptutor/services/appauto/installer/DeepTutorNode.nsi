; DeepTutor 助手（App 自动化的执行节点）Windows 安装程序。
; 和 但问智测助手 1.5.8 的安装包同一结构：嵌入式 Python 3.13 + 节点脚本 + installer.json（平台地址），
; 只装在当前用户目录，不要管理员权限；接入码从安装包自己的文件名里读（DeepTutorNode-Setup-K7Q2M9XD.exe）。
; 用 build.sh 生成：makensis -DAPI=... -DVERSION=... -DSRC=<暂存目录> -DOUT=<输出文件> DeepTutorNode.nsi
Unicode true
!ifdef TARGET
  Target ${TARGET}   ; 默认 x86-unicode（同原版，所有 Windows 都能跑）；amd64-unicode 只用于在 wine64 里自测
!endif
SetCompressor /SOLID lzma
RequestExecutionLevel user
ManifestDPIAware true

!ifndef VERSION
  !define VERSION "1.5.8"
!endif
!ifndef SRC
  !define SRC "build"
!endif
!ifndef OUT
  !define OUT "DeepTutorNode-Setup.exe"
!endif
!define NAME "DeepTutor 助手"
!define MENU "$SMPROGRAMS\DeepTutor 助手"
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\DeepTutorNode"

Name "${NAME} ${VERSION}"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\DeepTutorNode"
BrandingText "DeepTutor App 自动化"
ShowInstDetails nevershow
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "${NAME}"
VIAddVersionKey /LANG=2052 "FileDescription" "${NAME} 安装程序"
VIAddVersionKey /LANG=2052 "CompanyName" "DeepTutor"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "DeepTutor"

!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

!define MUI_ICON "${SRC}\app.ico"
!define MUI_UNICON "${SRC}\app.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${SRC}\wizard.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "${SRC}\wizard.bmp"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装 DeepTutor 助手"
!define MUI_WELCOMEPAGE_TEXT "它让 DeepTutor 的 App 自动化可以在这台电脑连接的 Android 手机或模拟器上执行测试。$\r$\n$\r$\n· 只装在你的用户目录里，不需要管理员权限$\r$\n· 装好后在后台运行，登录 Windows 时自动启动$\r$\n· 不改系统的环境变量；随时可以在「开始」菜单里退出或卸载$\r$\n$\r$\n接下来会问你一次「接入哪个空间」，确认后回到网页继续。"

Var Code
Var CodeEdit

!insertmacro MUI_PAGE_WELCOME
Page custom CodePage CodePageLeave
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

; ---------------------------------------------------------------- 从文件名里读接入码（浏览器加了「 (1)」也认得）
Function CodeFromName
  StrCpy $Code ""
  StrCpy $0 0
  StrLen $3 $EXEFILE
  loop:
    IntCmp $0 $3 done 0 done
    StrCpy $1 $EXEFILE 6 $0
    ${If} $1 == "Setup-"
      IntOp $2 $0 + 6
      StrCpy $Code $EXEFILE 8 $2
      Goto check
    ${EndIf}
    IntOp $0 $0 + 1
    Goto loop
  check:
    StrLen $1 $Code
    ${If} $1 != 8
      StrCpy $Code ""
      Goto done
    ${EndIf}
    StrCpy $0 0
  chars:
    IntCmp $0 8 done 0 done
    StrCpy $1 $Code 1 $0
    ; 只认字母和数字
    StrCpy $2 "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    StrCpy $4 0
    find:
      IntCmp $4 62 bad 0 bad
      StrCpy $5 $2 1 $4
      StrCmp $5 $1 found
      IntOp $4 $4 + 1
      Goto find
    found:
    IntOp $0 $0 + 1
    Goto chars
  bad:
    StrCpy $Code ""
  done:
FunctionEnd

Function .onInit
  Call CodeFromName
FunctionEnd

; ---------------------------------------------------------------- 文件名里没有接入码时才问
Function CodePage
  ${If} $Code != ""
    Abort
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "接入码" "安装包的文件名里没有接入码（可能被改过名）"
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 40u "请输入网页「接入我的电脑」里显示的 8 位接入码。$\r$\n这台电脑已经接入过、只是重新安装的话，留空直接点「安装」。"
  Pop $0
  ${NSD_CreateText} 0 48u 110u 14u ""
  Pop $CodeEdit
  ${NSD_SetTextLimit} $CodeEdit 12
  ${NSD_SetFocus} $CodeEdit
  nsDialogs::Show
FunctionEnd

Function CodePageLeave
  ${NSD_GetText} $CodeEdit $0
  ; 去掉空格和短横线（K7Q2 M9XD / K7Q2-M9XD）
  StrCpy $1 ""
  StrCpy $2 0
  StrLen $3 $0
  strip:
    IntCmp $2 $3 stripped 0 stripped
    StrCpy $4 $0 1 $2
    ${If} $4 != " "
    ${AndIf} $4 != "-"
      StrCpy $1 "$1$4"
    ${EndIf}
    IntOp $2 $2 + 1
    Goto strip
  stripped:
  StrLen $3 $1
  ${If} $3 == 0
    StrCpy $Code ""
    Return
  ${EndIf}
  ${If} $3 != 8
    MessageBox MB_ICONEXCLAMATION "接入码是 8 位字母和数字。"
    Abort
  ${EndIf}
  StrCpy $Code $1
FunctionEnd

; ---------------------------------------------------------------- 安装
Section "Install"
  ; 重新安装 / 升级：先让正在运行的助手退出（文件才换得动）
  ${If} ${FileExists} "$INSTDIR\python\python.exe"
  ${AndIf} ${FileExists} "$INSTDIR\deeptutor_node.py"
    nsExec::ExecToLog /TIMEOUT=40000 '"$INSTDIR\python\python.exe" "$INSTDIR\deeptutor_node.py" stop --quiet'
    Pop $0
  ${EndIf}
  SetOutPath "$INSTDIR\python"
  File /r "${SRC}\python\*.*"
  SetOutPath "$INSTDIR"
  File "${SRC}\deeptutor_node.py"
  File "${SRC}\installer.json"
  File "${SRC}\app.ico"
  WriteUninstaller "$INSTDIR\uninstall.exe"

  CreateDirectory "${MENU}"
  CreateShortcut "${MENU}\打开 DeepTutor.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\deeptutor_node.py" open' "$INSTDIR\app.ico"
  CreateShortcut "${MENU}\输入接入码.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\deeptutor_node.py" pair' "$INSTDIR\app.ico"
  CreateShortcut "${MENU}\退出助手.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\deeptutor_node.py" stop' "$INSTDIR\app.ico"
  CreateShortcut "${MENU}\卸载 DeepTutor 助手.lnk" "$INSTDIR\uninstall.exe" "" "$INSTDIR\app.ico"

  WriteRegStr HKCU "${UNKEY}" "DisplayName" "${NAME}"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNKEY}" "Publisher" "DeepTutor"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\app.ico"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNKEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${UNKEY}" "EstimatedSize" 22000

  ; 最后一步交给助手：用接入码报到 → 本机确认接入哪个空间 → 登记自启 → 在后台启动
  ${If} $Code != ""
    Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\deeptutor_node.py" setup --code "$Code" --exe "$EXEPATH"'
  ${Else}
    Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\deeptutor_node.py" setup --exe "$EXEPATH"'
  ${EndIf}
SectionEnd

; ---------------------------------------------------------------- 卸载
Section "Uninstall"
  ; 助手自己收尾：退出、取消自启、去掉接入链接、告诉平台这台电脑不用了、删掉自己装的工具和令牌
  ${If} ${FileExists} "$INSTDIR\python\python.exe"
    nsExec::ExecToLog /TIMEOUT=60000 '"$INSTDIR\python\python.exe" "$INSTDIR\deeptutor_node.py" uninstall'
    Pop $0
  ${EndIf}
  Delete "${MENU}\打开 DeepTutor.lnk"
  Delete "${MENU}\输入接入码.lnk"
  Delete "${MENU}\退出助手.lnk"
  Delete "${MENU}\卸载 DeepTutor 助手.lnk"
  RMDir "${MENU}"
  RMDir /r "$INSTDIR\python"
  Delete "$INSTDIR\deeptutor_node.py"
  Delete "$INSTDIR\installer.json"
  Delete "$INSTDIR\app.ico"
  Delete "$INSTDIR\uninstall.exe"
  RMDir /r "$INSTDIR\__pycache__"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNKEY}"
SectionEnd
