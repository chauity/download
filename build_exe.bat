@echo off
REM ============================================================
REM  WorkBuddy 下载器 —— 一键打包成 Windows EXE
REM  用法：把本文件放到 cocos_demo 目录，双击即可
REM  生成的 exe 位于 dist\WorkBuddyDownloader.exe
REM ============================================================
REM 进入本批处理所在目录（双击时无需手动 cd）
cd /d "%~dp0"

echo ============================================
echo  WorkBuddy 下载器 —— 打包成 EXE
echo ============================================
echo.

echo [1/3] 检查并安装 PyInstaller...
python -m pip install --quiet --upgrade pip
python -m pip install pyinstaller
if errorlevel 1 (
    echo.
    echo [错误] 安装 PyInstaller 失败。
    echo   请确认本机已安装 Python，且安装时勾选了 "Add python.exe to PATH"。
    echo   或改用命令：py -m pip install pyinstaller
    pause
    exit /b 1
)

echo [2/3] 开始打包（单文件 + 隐藏控制台黑窗口）...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
python -m PyInstaller --onefile --noconsole --name WorkBuddyDownloader --clean --log-level WARN main.py
if errorlevel 1 (
    echo.
    echo [错误] 打包失败，请查看上方报错信息。
    echo   常见原因：本机 Python 未勾选 tcl/tk（重装并勾选即可）。
    pause
    exit /b 1
)

echo [3/3] 完成！
echo   EXE 文件位于：dist\WorkBuddyDownloader.exe
echo.
pause
