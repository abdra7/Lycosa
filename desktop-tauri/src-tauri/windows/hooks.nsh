; Hooks of the Windows installer (tauri.conf.json > bundle > windows > nsis).
;
; Tauri's installer copies the new files over the old ones and never removes
; what only the older version had. Python then finds the leftovers: 0.7.0
; installed over 0.4.0 called itself 0.4.0. So the parts that hold Python code
; are removed before the new ones are copied. The user's data is elsewhere (the
; app data folder). The .msi removes the older version by itself.

!macro LycosaRemoveOld folder
  ; a process that was just closed can hold its files a moment longer
  Push $0
  StrCpy $0 0
  ${Do}
    RMDir /r "${folder}"
    ${IfNot} ${FileExists} "${folder}\*.*"
      ${ExitDo}
    ${EndIf}
    IntOp $0 $0 + 1
    Sleep 500
  ${LoopUntil} $0 >= 10
  Pop $0
!macroend

!macro NSIS_HOOK_PREINSTALL
  ; only a runtime that Lycosa installed has this file
  ${If} ${FileExists} "$INSTDIR\runtime\runtime.json"
    ; closes a running Lycosa first, and stops here if the user says no
    !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
    !insertmacro LycosaRemoveOld "$INSTDIR\runtime\python"
    !insertmacro LycosaRemoveOld "$INSTDIR\runtime\backend"
    !insertmacro LycosaRemoveOld "$INSTDIR\runtime\agent"
  ${EndIf}
!macroend
