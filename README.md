# Biomassa: Gestão de Contratos de Colheita e Originação

Sistema de gestão de contratos de compra de biomassa: projeção de compra,
acompanhamento de contratos, bonificação, recebimento diário, custos de
entrada e operação de colheita, alimentado pelos relatórios do SAP
(ZCP015, ZSD033N, KOB1, FBL1N, ZMM172) e pelo SGF.

| Componente | Pasta | Stack |
| --- | --- | --- |
| App desktop | `config/`, `core/`, `frontend/`, `src-tauri/` | Tauri 2 (Rust) + WebView2, Django 5.1 + DRF, SQLite (cópia local + banco de rede), JS sem bundler |
| Suíte de atualização das bases | `suite_app/`, `scripts/` | SAP GUI Scripting (VBScript), robôs Playwright (Edge), pandas |
| Portal de Campo | `online/` | Django + gunicorn, PWA offline-first em `/campo/`, Postgres no servidor |
| Portal do Fornecedor | `portal_fornecedor/` | Django, publica o PDF mensal do fornecedor (ReportLab, saída determinística) |

Documentação técnica completa (arquitetura, decisões, sincronização, módulos):
[Biomassa: documentação técnica](https://claude.ai/artifact/1sroTChRchgYNSGtkc91e8).
Setup detalhado do ambiente: [GUIA_DESENVOLVIMENTO.md](GUIA_DESENVOLVIMENTO.md).

---

## Demonstração

**App desktop:** Projeção de Compra → Gestão de Contratos (Acompanhamento,
Bonificação, Recebimento Diário, Financeiro) → Operação de Colheita.

![Demonstração do app desktop](docs/img/demo-desktop.gif)

**Portal de Campo (celular):** painel da operação → cargas a apontar →
apontamento da carga → tickets de descarga → app de campo offline.

<img src="docs/img/demo-campo.gif" alt="Demonstração do Portal de Campo" width="300">

> Prints e GIFs gerados sobre uma cópia mascarada do banco: fornecedores,
> clientes, fazendas, pessoas, placas, CNPJs e e-mails são fictícios
> ("Fornecedor 004", "Fazenda 011"); volumes e valores são os da cópia.
> Cada quadro passou por conferência automática do texto da tela contra a
> lista de nomes reais antes e depois da captura.

---

## Telas: app desktop

| | |
| --- | --- |
| **Projeção de Compra**: saldo por contrato, entregas da ZCP015 e projeção mensal por grupo de material<br>![](docs/img/desktop-projecao-compra.png) | **Gestão de Contratos: Acompanhamento**: volume contratado, entregue e faturado, antecipações e saldo a compensar<br>![](docs/img/desktop-acompanhamento-contratos.png) |
| **Bonificação**: apuração por fornecedor, fechamento mensal e notas fiscais de bônus<br>![](docs/img/desktop-bonificacao.png) | **Recebimento Diário**: plano × realizado por filial, grupo e fornecedor/fazenda<br>![](docs/img/desktop-recebimento-diario.png) |
| **Operação de Colheita**: talhões por etapa, inventário, transporte, faturamento e conferência no campo<br>![](docs/img/desktop-operacao-colheita.png) | **Gestão de Custos de Entrada**: custo por classe e centro a partir da KOB1<br>![](docs/img/desktop-custos-entrada.png) |
| **Parceiros de Negócio**: fornecedores, BPs, fazendas e contatos<br>![](docs/img/desktop-parceiros.png) | **Contratos**: contratos SAP, pedidos e ordens por filial<br>![](docs/img/desktop-contratos.png) |
| **ZCP015**: importação do relatório de romaneios (caminho salvo ou arrastar arquivo) e remoção por período/pedido<br>![](docs/img/desktop-zcp015.png) | |

## Telas: Portal de Campo

| Operação de Colheita | Cargas a apontar | Apontamento | Tickets de descarga | App de campo (offline) |
| --- | --- | --- | --- | --- |
| <img src="docs/img/campo-operacao.png" width="180"> | <img src="docs/img/campo-cargas.png" width="180"> | <img src="docs/img/campo-apontar.png" width="180"> | <img src="docs/img/campo-descarga.png" width="180"> | <img src="docs/img/campo-offline.png" width="180"> |

Painel da operação em tela larga (perfil Admin):

![Operação de Colheita no Portal de Campo](docs/img/campo-operacao-larga.png)

---

## Estrutura

```
config/              settings, urls e router de banco (leitura local / escrita na rede)
core/                app Django do desktop: models, views DRF, services, imports, migrations, testes
frontend/            SPA em JS puro servida pelo Django (src/, vendor/ sem CDN)
src-tauri/           casca Tauri 2 em Rust: sobe o backend empacotado, caminhos dos bancos, comandos nativos
server_entry.spec    PyInstaller: empacota o backend em dist/server_entry
suite_app/           SuiteBiomassa: agenda e executa a atualização das bases (SAP, SGF, viagens)
scripts/             VBScripts do SAP GUI, backup do banco, utilitários
online/              Portal de Campo (projeto Django separado, deploy próprio)
portal_fornecedor/   Portal do Fornecedor (projeto Django separado, deploy próprio)
docs/img/            prints e GIFs deste README
```

---

## Ambiente de desenvolvimento

Pré-requisitos: Windows 10/11 com WebView2, Python 3.13, Rust estável,
Node.js LTS e Microsoft Edge.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python manage.py migrate          # cria biomassa.db vazio na raiz
.venv\Scripts\python manage.py seed             # classes de custo e materiais de referência
.venv\Scripts\python manage.py createsuperuser  # username = e-mail (o login busca por username)

# App Tauri (o dist/server_entry precisa existir também em dev)
.venv\Scripts\python -m PyInstaller server_entry.spec --noconfirm --clean
npm install
npm run dev
```

O Django sobe com `--noreload`: mudança em `.py` exige reiniciar o
`npm run dev`; JS/CSS/HTML aparece com F5 na janela.

### Testes

```powershell
.venv\Scripts\python manage.py test core                          # desktop (~1.075 testes)
cd online; ..\.venv\Scripts\python manage.py test                 # Portal de Campo
cd portal_fornecedor; ..\.venv\Scripts\python manage.py test      # Portal do Fornecedor
```

A suíte do desktop roda com data fixa (freezegun) e deve passar inteira.
Testes que dependem de planilhas reais (`media/`, fora do git) são pulados
num clone.

### Fora do repositório

Bancos (`*.db`), planilhas reais (`/media/`, `core/static/zcp015.xlsx`),
fotos de placas e tickets, perfis de navegador dos robôs (`*_navegador/`),
arquivos de token das pontes (`ponte_online.json`, `portal_fornecedor.json`)
e artefatos de build (`dist/`, `build/`, `src-tauri/target/`). Nenhum segredo
no código: tokens vêm de arquivo fora do git ou de variável de ambiente.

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
