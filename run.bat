@echo off
if exist ".venv\Scripts\pythonw.exe" (
	start "" ".venv\Scripts\pythonw.exe" main.py
) else (
	start "" ".venv\Scripts\python" main.py
)
