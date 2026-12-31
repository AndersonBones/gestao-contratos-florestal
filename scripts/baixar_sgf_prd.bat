@echo off
rem Robo do SGF - chamado pelo Agendador de Tarefas ("Biomassa - Robo SGF", todo dia 18:00).
rem Baixa o relatorio de romaneios do SGF (ultimos 30 dias) e importa no banco de PRODUCAO
rem (core/services/sgf_robo.py). Sem a rede (F:), so baixa; a proxima execucao importa.
rem Registro: %LOCALAPPDATA%\Biomassa\sgf_robo.log
setlocal
set "BIOMASSA_DB_PATH=F:\BIOMASSA\23. Base de Dados\Banco de dados\biomassa.db"
set "PYTHONIOENCODING=utf-8"
set "LOG=%LOCALAPPDATA%\Biomassa\sgf_robo.log"
if not exist "%LOCALAPPDATA%\Biomassa" mkdir "%LOCALAPPDATA%\Biomassa"
cd /d "%~dp0.."
echo ===== %date% %time% >> "%LOG%"
".venv\Scripts\python.exe" manage.py baixar_sgf >> "%LOG%" 2>&1
echo (saida %errorlevel%) >> "%LOG%"
endlocal
