@echo off
rem Build dinput8.dll (x64) with VS2022 (any edition, Build Tools too). Output: native\proxy\out\dinput8.dll
rem vcvars64.bat: %VCVARS64% if set, else found with vswhere. Skipped in an x64 developer prompt.
setlocal
if /i "%VSCMD_ARG_TGT_ARCH%"=="x64" goto :build
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not defined VCVARS64 if exist "%VSWHERE%" for /f "usebackq delims=" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VCVARS64=%%i\VC\Auxiliary\Build\vcvars64.bat"
if not defined VCVARS64 goto :novc
if not exist "%VCVARS64%" goto :novc
call "%VCVARS64%" >nul 2>nul
:build
cd /d "%~dp0"
if not exist out mkdir out
cl.exe /nologo /std:c++17 /O2 /MT /EHsc /W3 /LD dinput8.cpp hookutil.cpp hooks_d3d9_time.cpp dinput_wrap.cpp crashlog.cpp control.cpp frame.cpp steam_hook.cpp fake_steam_input.cpp mem.cpp state.cpp /Fo:out\ /Fe:out\dinput8.dll /link /DLL /EXPORT:DirectInput8Create=Proxy_DirectInput8Create user32.lib dxguid.lib d3d9.lib || exit /b 1
echo BUILD OK
exit /b 0
:novc
echo vcvars64.bat not found: install the VS2022 C++ build tools or set VCVARS64 to its full path
exit /b 1
