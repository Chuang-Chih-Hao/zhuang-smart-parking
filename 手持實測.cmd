@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 確認車道與閘桿範圍清空、現場有人看管，且 Thonny 和其他同步程式已中斷。取消請按 Ctrl+C。
pause
".venv\Scripts\python.exe" -B -u handheld.py --supervised
if errorlevel 1 pause
