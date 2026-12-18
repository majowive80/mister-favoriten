@echo off
title MiSTer-Favoriten
cd /d "%~dp0"
python -B mister_fav.py ui
if errorlevel 1 pause
