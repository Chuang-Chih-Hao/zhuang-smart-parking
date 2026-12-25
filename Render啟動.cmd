@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "%USERPROFILE%\AppData\Local\ZhuangUSB\device.dpapi" ".venv\Scripts\python.exe" -B device_setup.py
if not exist "%USERPROFILE%\AppData\Local\ZhuangUSB\device.dpapi" exit /b 1
echo 模擬攝影機使用 AMH-8306。閘桿會實際動作，請確認車道清空、有人看管、Thonny 已中斷連線。取消請按 Ctrl+C。
pause
".venv\Scripts\python.exe" -B -u usb_live.py --port COM5 --supervised --image "車牌辨識_白名單\AMH-8306.png"
pause
