@echo off
python -m pip install -r requirements.txt
python -m pytest -q
python -m PyInstaller --clean --noconfirm Router_Label_Verification.spec
powershell -ExecutionPolicy Bypass -File package_release.ps1
