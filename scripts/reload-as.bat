@echo off
REM 重新注入 AntiSlacker Dashboard 监控栏
REM 自动查找技能目录并运行 install.py --force

set "SKILL_DIR=%~dp0"
cd /d "%SKILL_DIR%"
python install.py --force