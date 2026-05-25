@echo off
title DMA Benchmark - Setup
color 0B

echo ============================================
echo   DMA Benchmark Tool - Setup
echo ============================================
echo.

:: Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found!
    echo Please install Python 3.10+ from https://python.org
    echo Make sure to check "Add Python to PATH" during install.
    pause
    exit /b 1
)

echo [OK] Python found:
python --version
echo.

:: Upgrade pip silently
python -m pip install --upgrade pip --quiet

:: Install required packages
echo Installing required packages...
echo.
python -m pip install rich psutil

echo.
echo [Optional] Install LeechCore for real DMA hardware support?
echo (Skip this if you only want simulation mode)
choice /C YN /M "Install leechcorepyc?"
if %errorlevel%==1 (
    python -m pip install leechcorepyc
)

echo.
echo ============================================
echo   Setup complete! Run dma_benchmark.bat
echo ============================================
echo.
pause
