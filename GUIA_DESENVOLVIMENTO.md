# Biomassa — Guia de Desenvolvimento (rodar o app Tauri local)

Testar mudanças de UI abrindo `http://127.0.0.1:8765` numa aba do navegador
**não é confiável** — o navegador não tem `window.__TAURI__`, não reflete o
tamanho/maximização real da janela, e o storage (localStorage/sessionStorage)
é de um contexto totalmente diferente do WebView2 usado pelo app de verdade.
Este guia é pra rodar o app **Tauri de verdade**, com hot-reload, pra testar
mudanças em condições reais.

## Pré-requisitos (só na primeira vez)

- Rust + Cargo instalados (`cargo --version` deve funcionar).
- Node.js + npm instalados (`npm --version`).
- Ambiente virtual Python do projeto já criado em `.venv/` na raiz, com as
  dependências instaladas:
  ```powershell
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
  ```
  O `requirements.txt` inclui o `pyinstaller`, usado para gerar o backend
  empacotado (`dist/server_entry`) que o build do Tauri exige — inclusive em
  dev. Veja a seção de erros abaixo.

## Rodando

Na raiz do projeto:

```powershell
npm install   # só é preciso rodar de novo se node_modules tiver sido apagado
npm run dev
```

Isso faz três coisas em paralelo:

1. Sobe o backend Django local via `.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8765 --noreload` (config em `src-tauri/tauri.conf.json` → `build.beforeDevCommand`).
2. Compila o app Tauri (Rust) e abre a janela **de verdade** (WebView2), já
   apontando pra `http://127.0.0.1:8765`.
3. Fica observando `src-tauri/` — qualquer mudança no código Rust recompila
   e reabre a janela sozinho.

**Primeira execução**: compila ~380 crates do zero, leva uns 2–4 minutos.
Execuções seguintes (sem mudar nada em `src-tauri/`) sobem em segundos —
o `cargo` reaproveita o que já compilou.

## O que precisa de refresh manual (F5) e o que é automático

| Mudou isso...                                         | Precisa de quê                                                                                                                                                                                                                             |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `frontend/**/*.js`, `.css`, `.html`             | Só dar F5 na janela do app — o Django serve os arquivos direto do disco, sem bundler, então a mudança já está lá.                                                                                                                    |
| `src-tauri/src/**/*.rs`, `tauri.conf.json`        | Nada — o próprio`npm run dev` detecta, recompila e reabre a janela sozinho.                                                                                                                                                             |
| `core/**/*.py`, `config/**/*.py` (backend Django) | Precisa**parar (Ctrl+C) e rodar `npm run dev` de novo** — o `--noreload` no comando acima desliga o autoreload do Django de propósito (evita conflito com o watcher do Tauri), então mudança de `.py` não é pega sozinha. |

## Diferenças em relação ao app instalado (produção)

- **Banco de dados**: em dev, usa `biomassa.db` da raiz do projeto (fallback
  em `config/settings.py`), nunca o caminho de rede compartilhado
  (`F:\BIOMASSA\...`, hardcoded em `src-tauri/src/lib.rs`) — o fluxo de
  produção (`start_backend`, escolha de pasta, migrate com lock) é
  **pulado inteiramente** em dev; o app abre direto na URL do Django.
- **Cache local**: mesmo `%LOCALAPPDATA%\Biomassa\cache` de qualquer outra
  execução na máquina — se algo parecer desatualizado, use o botão
  "Atualizar dados" no rodapé do menu (limpa o cache do servidor).

## Se der erro ao rodar `npm run dev`

**`'tauri' is not recognized`** — falta `node_modules`. Rode `npm install`.

**`resource path ..\dist\server_entry doesn't exist`** — falta o backend
empacotado. Gere com:

```powershell
.venv\Scripts\python.exe -m PyInstaller server_entry.spec --noconfirm --clean
```

Leva ~4 min e gera ~166 MB. Se aparecer `No module named 'PyInstaller'`, o
venv está desatualizado em relação ao `requirements.txt` — rode
`.venv\Scripts\pip install -r requirements.txt` de novo.

Acontece depois de limpar a pasta (`dist/` está no `.gitignore`, então nunca
vem do git nem de uma cópia enxuta) e num clone/máquina nova. O irritante é que
**dev não usa esse backend** — em dev o Django sobe pelo `beforeDevCommand`
acima, do `.venv`. Mas `bundle.resources` no `tauri.conf.json` aponta para
`../dist/server_entry`, e o build script do Tauri valida os resources sempre,
em dev igual. Só é preciso gerar uma vez; depois disso `npm run dev` sobe
normalmente sem repetir.

**Porta 8765 já em uso** (a janela anterior fechou mas o Django ficou rodando
em segundo plano) — encontre e mate o processo:

```powershell
netstat -ano | findstr :8765
taskkill /F /PID <PID_da_última_coluna>
```

**Erro de compilação Rust** — rode `cd src-tauri && cargo check` pra ver o
erro isolado, sem esperar o build completo do `tauri dev`.

## Parando

Feche a janela do app **ou** dê Ctrl+C no terminal onde rodou `npm run dev`.
Às vezes o processo do Django (`python.exe`) não morre junto com a janela —
se for rodar de novo e a porta estiver ocupada, ver seção acima.
