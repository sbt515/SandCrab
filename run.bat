@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt -q
python main.py
if errorlevel 1 pause
