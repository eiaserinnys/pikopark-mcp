@echo off
rem Build dinput8.dll (x64) with VS2022. Output: native\proxy\out\dinput8.dll
setlocal
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" >nul 2>nul
cd /d "%~dp0"
if not exist out mkdir out
cl /nologo /std:c++17 /O2 /MT /EHsc /W3 /LD dinput8.cpp hookutil.cpp hooks_d3d9_time.cpp dinput_wrap.cpp crashlog.cpp control.cpp frame.cpp steam_hook.cpp fake_steam_input.cpp mem.cpp state.cpp /Fo:out\ /Fe:out\dinput8.dll /link /DLL /EXPORT:DirectInput8Create=Proxy_DirectInput8Create user32.lib dxguid.lib d3d9.lib || exit /b 1
echo BUILD OK
