@echo off
title DMA Benchmark Tool v1.3.0
color 0B

:: Change to script directory
cd /d "%~dp0"

:: Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Run setup.bat first.
    pause
    exit /b 1
)

:: Check rich is installed
python -c "import rich" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Dependencies missing. Run setup.bat first.
    pause
    exit /b 1
)

:: Launch benchmark
python dma_benchmark.py %*
pause
