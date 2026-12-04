@echo off
chcp 65001 >nul
cd /d "%~dp0"
title LOL LCU Server
echo ============================================
echo   LOL LCU Server 启动中...
echo   英雄联盟客户端需要先启动并登录
echo   关闭本窗口即停止服务
echo ============================================
echo.
python lcu_server.py
echo.
echo 服务已退出
pause