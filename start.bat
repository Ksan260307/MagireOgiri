@echo off
rem まぎれ大喜利を起動します（ダブルクリックで OK）
chcp 65001 > nul
cd /d "%~dp0"

where py > nul 2> nul
if %errorlevel%==0 (
  py -3 run.py %*
  goto :end
)
where python > nul 2> nul
if %errorlevel%==0 (
  python run.py %*
  goto :end
)
echo Python 3.10 以上が見つかりません。https://www.python.org/ から入れてください。

:end
pause
