@echo off
rem Sobe o Portal do Fornecedor em http://127.0.0.1:8770 (desenvolvimento).
rem Entra na pasta deste arquivo antes: o manage.py da raiz do projeto e o do
rem app desktop, e rodado de la ele ocupa a 8770 no lugar do portal.
cd /d "%~dp0"
"..\.venv\Scripts\python.exe" manage.py migrate --noinput
"..\.venv\Scripts\python.exe" manage.py runserver 127.0.0.1:8770
