@echo off
chcp 65001 >nul
title 运行Python程序

REM 检查word目录下的python.exe是否存在
if not exist "%~dp0word\python.exe" (
    echo 错误：未找到 python.exe
    echo 请确保在 %~dp0word\ 目录中存在 python.exe
    pause
    exit /b 1
)

REM 检查main.py是否存在
if not exist "%~dp0main.py" (
    echo 错误：未找到 main.py
    echo 请确保在 %~dp0 目录中存在 main.py
    pause
    exit /b 1
)

echo 正在使用本地Python运行main.py...
echo.

REM 设置当前目录为脚本所在目录
cd /d "%~dp0"

REM 使用word目录中的python.exe运行main.py
"%~dp0word\python.exe" "%~dp0main.py" %*

echo.
if %errorlevel% equ 0 (
    echo 程序执行成功！
) else (
    echo 程序执行失败，错误代码: %errorlevel%
)

pause