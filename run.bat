@echo off
title Guard Posting System
if not exist .venv\Scripts\python.exe py -m venv .venv
call .venv\Scripts\activate
python -m pip install -r requirements.txt
python app.py
