@echo off
rem Gera o app "Suite de Atualizacao" (suite_app\LEIA-ME.md) em dist\SuiteBiomassa\
rem e um .zip pronto para levar a maquina da suite. Rodar na raiz do projeto, com o .venv.
setlocal
cd /d "%~dp0.."
rem O PyInstaller as vezes nao consegue apagar a pasta anterior (antivirus lendo a DLL):
rem apaga antes, com uma segunda tentativa.
if exist dist\SuiteBiomassa rmdir /s /q dist\SuiteBiomassa
if exist dist\SuiteBiomassa (timeout /t 5 /nobreak >nul & rmdir /s /q dist\SuiteBiomassa)
".venv\Scripts\python.exe" -m PyInstaller suite_app\suite.spec --noconfirm --clean --distpath dist --workpath build\suite_app || goto :erro
".venv\Scripts\python.exe" -c "from suite_app.versao import VERSAO; print(VERSAO)" > "%TEMP%\suite_app_versao.txt" || goto :erro
set /p VERSAO=<"%TEMP%\suite_app_versao.txt"
powershell -NoProfile -Command "Compress-Archive -Path 'dist\SuiteBiomassa' -DestinationPath 'dist\SuiteBiomassa_%VERSAO%.zip' -Force" || goto :erro
echo.
echo Pronto: dist\SuiteBiomassa_%VERSAO%.zip
endlocal
exit /b 0
:erro
echo Falhou.
endlocal
exit /b 1
