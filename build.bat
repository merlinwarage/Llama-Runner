@echo off
cd /d "%~dp0"
taskkill /F /IM LlamaRunner.exe >nul 2>&1
rmdir /s /q build dist 2>nul
py -m pip install pyinstaller
py -m PyInstaller --version >nul 2>&1 || (echo PyInstaller missing - see build.bat comments & goto :fail)
py make_version_info.py build\version_info.txt
if errorlevel 1 goto :fail
rem --noupx: UPX-packed exes are a common antivirus false-positive trigger
py -m PyInstaller --clean --onefile --noconsole --noupx --version-file build\version_info.txt --hidden-import bench_panel --hidden-import server_panel --icon assets\app.ico --add-data "assets\app.ico;assets" --name LlamaRunner launcher.py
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
