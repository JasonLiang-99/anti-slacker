@echo off
REM Anti-Slacker Guardian 启动脚本
REM 独立于 Gateway 运行，后台守护；端口由 guardian.py 自动检测/分配

set "SCRIPT=%~dp0guardian.py"

echo [Anti-Slacker] Starting guardian...
python "%SCRIPT%" --interval 30
if errorlevel 1 (
    py -3 "%SCRIPT%" --interval 30
)
