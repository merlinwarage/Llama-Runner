@echo off
cd /d "%~dp0"
taskkill /F /IM LlamaRunner.exe >nul 2>&1
rmdir /s /q build dist 2>nul
rem Own bundler (packer\): C stub + embedded Python in dist\runtime\, no PyInstaller, no pip packages.
rem Needs Visual Studio Build Tools ("Desktop development with C++"); see packer\pack.py.
rem Drop --onedir for one self-extracting exe (flagged far more often by antivirus ML heuristics).
py packer\pack.py --onedir --out dist\LlamaRunner.exe
if errorlevel 1 goto :fail
mkdir dist\config
mkdir dist\llama-server
if exist config xcopy /e /i /y config dist\config
rem never ship local state: hub token, generated MCP configs, personal workflows (workflows.example.json ships)
if exist dist\config\runtime rmdir /s /q dist\config\runtime
if exist dist\config\workflows.json del /q dist\config\workflows.json
if exist llama-server xcopy /e /i /y llama-server dist\llama-server
echo.
echo Output: dist\LlamaRunner.exe  (check Properties - Details for the version info)
pause
exit /b 0
:fail
echo BUILD FAILED
pause
exit /b 1
