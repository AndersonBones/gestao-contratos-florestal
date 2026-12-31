# Biomassa — Gestão de Custos de Entrada (Django)

Sistema desktop para gestão de custos de entrada de biomassa.
Stack: Tauri 2 · Django 5 + DRF · SQLite · Vanilla JS · Chart.js

---

## Estrutura

```
biomassa_django/
├── manage.py
├── requirements.txt
├── biomassa.db              ← gerado automaticamente
├── config/
│   ├── settings.py
│   └── urls.py
├── core/
│   ├── models.py            ← todos os models Django ORM
│   ├── serializers.py       ← DRF serializers
│   ├── admin.py             ← Admin com inlines
│   ├── urls_*.py            ← um arquivo de URL por módulo
│   ├── management/commands/seed.py
│   └── views/
│       ├── fornecedores.py
│       ├── contratos.py
│       ├── custos_mensais.py
│       ├── projecoes.py
│       ├── kob1.py
│       └── analises.py
├── frontend/                ← idêntico ao projeto FastAPI
└── src-tauri/
```

---

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python manage.py migrate
python manage.py createsuperuser
python manage.py seed
python manage.py runserver 127.0.0.1:8765
```

API:   http://127.0.0.1:8765
Admin: http://127.0.0.1:8765/admin

---

## Gerar o instalador (app desktop)

Rodar na raiz do projeto, no PowerShell, com o `.venv` já criado
(`pip install -r requirements.txt`):

```powershell
# 1. Subir a versão em src-tauri/tauri.conf.json ("version": "1.2.1" -> "1.2.2")

# 2. Conferir sintaxe e empacotar o backend Django (gera dist\server_entry, ~4 min)
#    O PyInstaller NÃO falha com erro de sintaxe: ele só deixa o módulo de
#    fora ("invalid module" no build\server_entry\warn-server_entry.txt) e o
#    app instalado morre no boot. O compileall pega isso antes.
.venv\Scripts\python.exe -m compileall -q core config scripts
.venv\Scripts\python.exe -m PyInstaller server_entry.spec --noconfirm --clean

# 3. Compilar o app e gerar o instalador NSIS (~5–10 min)
npm run build
```

O instalador sai em
`src-tauri\target\release\bundle\nsis\Biomassa_<versão>_x64-setup.exe`.

- **Passo 1 é obrigatório** a cada entrega. O boot só roda o `migrate` na rede
  e só copia a base para a cópia local de leitura quando a versão muda. Com a
  mesma versão, as máquinas continuam lendo a cópia antiga (e telas com colunas
  novas dão "Internal Server Error"). O mesmo vale quando a base da rede for
  trocada (ex. QAS copiada por cima da PRD).
- **Passo 2 sempre antes do 3.** O `.exe` leva uma cópia congelada de `core/`,
  `config/`, `frontend/` e das migrações. Sem regerar, o instalador sai com o
  código antigo.
- **Nada de CDN no frontend.** Biblioteca de terceiros vai como arquivo em
  `frontend/vendor/` (ex. Chart.js). Nas máquinas de PRD o
  proxy barra o cdnjs, e o recurso que depende dela some sem aviso.
- **Recurso nativo (diálogo de salvar, janelas, comandos Rust) testado só no
  `npm run dev` não está testado.** No app instalado a página do Django
  (`http://127.0.0.1:8765`) é origem *remota* para o Tauri e só acessa o que
  `src-tauri/capabilities/remoto.json` libera. Comando Rust novo entra também
  na lista do `src-tauri/build.rs` e nas duas capabilities.
- **Antes do build**, toda `RunPython` nova em `core/migrations/` precisa usar
  `.using(schema_editor.connection.alias)`. Dá para validar num banco novo
  (mesmo caminho do app instalado):
  `$env:BIOMASSA_DB_PATH="$env:TEMP\novo.db"; .venv\Scripts\python.exe manage.py migrate --database=rede`
- **Erro `http status: 403` em "Verifying NSIS package":** o proxy bloqueia o
  download do NSIS no GitHub. Baixe em outra rede
  [nsis-3.11.zip](https://github.com/tauri-apps/binary-releases/releases/download/nsis-3.11/nsis-3.11.zip)
  e [nsis_tauri_utils.dll v0.5.3](https://github.com/tauri-apps/nsis-tauri-utils/releases/download/nsis_tauri_utils-v0.5.3/nsis_tauri_utils.dll).
  Depois extraia o zip em `%LOCALAPPDATA%\tauri\NSIS` (o conteúdo da pasta
  `nsis-3.11` fica direto dentro de `NSIS`) e coloque a DLL em
  `%LOCALAPPDATA%\tauri\NSIS\Plugins\x86-unicode\additional\`. Isso só precisa
  ser feito uma vez por máquina. Se o Tauri CLI for atualizado, as versões
  podem mudar.

---

## Diferenças vs FastAPI

|            | FastAPI        | Django                |
| ---------- | -------------- | --------------------- |
| Migrations | Alembic manual | manage.py migrate     |
| Admin      | /docs Swagger  | /admin com inlines    |
| ORM        | SQLAlchemy     | Django ORM            |
| Seed       | python seed.py | python manage.py seed |

O frontend JS é idêntico — mesma URL base.

---

## Filiais

| Código | Nome               |
| ------- | ------------------ |
| 1001    | Lucas do Rio Verde |
| 1002    | Sorriso            |
| 1004    | Nova Ubiratã      |
| 2003    | Primavera do Leste |
| 2005    | Campo Novo         |

---

## Operação — backup do banco

O banco (`biomassa.db`) é SQLite; não há servidor de banco separado para fazer
backup — a rotina é copiar o arquivo periodicamente.

```powershell
.\scripts\backup_db.ps1
```

Por padrão copia `biomassa.db` da raiz do projeto para `backups/`, mantendo os
14 backups mais recentes. Em produção (banco na pasta de rede compartilhada),
apontar explicitamente para lá e agendar via Agendador de Tarefas do Windows:

```powershell
.\scripts\backup_db.ps1 -DbPath "\\servidor\biomassa\biomassa.db" -BackupDir "\\servidor\biomassa\backups" -Retencao 30
```

Scripts utilitários (smoke test de integração, patches pontuais já aplicados)
ficam em `scripts/`, fora da raiz do projeto.
