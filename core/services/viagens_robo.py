"""
Robô do LogBio (sistema logístico, https://logbio.conexaotech.com — 12/12/2026).

Navega pela tela como uma pessoa, com o Edge da máquina e um PERFIL SÓ DELE
(%LOCALAPPDATA%\\Biomassa\\viagens_navegador), que guarda a sessão:
- com a sessão válida, roda sem janela;
- se o LogBio pedir login (a página vai para /login), abre a janela e espera
  a pessoa entrar, e segue sozinho.

Três passos, testados em 12–13/12/2026:
1. Controle de Viagens → "Mês" → "Exportar CSV (Excel)": o CSV do mês;
2. Painel (Progresso) → "Tempo de ciclo": "7 dias" e de volta "30 dias" — a
   página busca de novo os marcos das viagens dos últimos 30 dias, e o robô
   guarda o que a página recebeu (as respostas de tempos_de_viagem). Ao abrir,
   o painel já vem pronto do servidor; só a troca faz a página buscar.
3. Veículos (13/12/2026): o cadastro que a página recebe (respostas de
   `veiculos` com a carreta) — caminhão programado no Portal de Campo. Falhou?
   Segue sem: o cadastro fica como estava.

Nada de senha ou chave no código: a sessão é a do perfil.
"""
import json
import re
import os
import time
from datetime import datetime
from pathlib import Path

URL = "https://logbio.conexaotech.com"
PERFIL = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Biomassa" / "viagens_navegador"
MARCOS_URL = "/rest/v1/tempos_de_viagem"
VEICULOS_URL = "/rest/v1/veiculos"


class FalhaRobo(RuntimeError):
    pass


GUARDAR_DIAS = 7


def _limpar(pasta):
    """Guarda só os downloads dos últimos GUARDAR_DIAS dias (roda várias vezes
    por dia; cada vez ~1 MB)."""
    limite = time.time() - GUARDAR_DIAS * 86400
    for velho in [*pasta.glob("viagens_*.csv"), *pasta.glob("viagens_marcos_*.json"),
                  *pasta.glob("viagens_veiculos_*.json")]:
        try:
            if velho.stat().st_mtime < limite:
                velho.unlink()
        except OSError:
            pass


def _esperar_lista(page, contador, antes, limite_s=45):
    """Espera a lista trocar e assentar: o contador sai de `antes`, passa
    por "0 registros" enquanto carrega (visto em 12/12/2026) e fica igual por
    2 s. Mês que é mesmo vazio: segue depois de `limite_s`."""
    fim = time.time() + limite_s
    ultimo, desde = None, time.time()
    while time.time() < fim:
        txt = contador.inner_text()
        if txt != ultimo:
            ultimo, desde = txt, time.time()
        elif txt != antes and not txt.startswith("0 ") and time.time() - desde >= 2:
            break
        page.wait_for_timeout(500)
    page.wait_for_load_state("networkidle", timeout=60000)


def _exportar(page, contador, pasta, agora, qual, log):
    txt = contador.inner_text()
    log(f"Lista do mês {qual}: {txt}")
    with page.expect_download(timeout=120000) as d:
        page.get_by_role("button", name="Exportar CSV").click()
    destino = pasta / f"viagens_{agora:%Y%m%d_%H%M%S}_{qual}.csv"
    d.value.save_as(destino)
    # Confere: o CSV tem de ter as viagens que a tela contou.
    with open(destino, encoding="utf-8-sig") as fh:
        linhas = sum(1 for linha in fh if linha.strip()) - 1
    esperado = int(re.match(r"\d+", txt).group(0))
    if linhas != esperado:
        raise FalhaRobo(f"O CSV do mês {qual} veio com {linhas} viagem(ns), mas a tela mostra {esperado}.")
    return destino


def _na_tela_de_login(page):
    return "/login" in page.url


def _ler_veiculos(page, log):
    """O cadastro da tela Veículos: a página busca `veiculos` mais de uma vez
    (lista curta e a completa, com a carreta) — vale a resposta com a carreta
    e mais linhas. Nunca levanta: sem cadastro, devolve []."""
    lotes = []

    def guardar(r):
        if VEICULOS_URL in r.url and r.request.method == "GET" and r.ok:
            try:
                corpo = r.json()
            except Exception:   # noqa: BLE001
                return
            if isinstance(corpo, list) and corpo and isinstance(corpo[0], dict) and "placa_carreta" in corpo[0]:
                lotes.append(corpo)
    log("Veículos: lendo o cadastro (carreta, capacidade)…")
    page.on("response", guardar)
    try:
        page.goto(f"{URL}/veiculos", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_load_state("networkidle", timeout=60000)
        for _ in range(20):
            if lotes:
                break
            page.wait_for_timeout(1000)
        page.wait_for_timeout(1500)
    except Exception as e:   # noqa: BLE001 — o cadastro é extra: as viagens já vieram
        log(f"Aviso: cadastro de veículos não lido ({type(e).__name__}); fica o de antes.")
    finally:
        page.remove_listener("response", guardar)
    if not lotes:
        log("Aviso: a tela Veículos não trouxe o cadastro; fica o de antes.")
        return []
    return max(lotes, key=len)


def baixar(pasta_destino, visivel=False, espera_login_s=300, log=print, pedir_login=True):
    """Baixa o CSV do mês atual e do anterior, os marcos dos últimos 30 dias e
    o cadastro de veículos. Devolve ([CSV do mês anterior, CSV do atual],
    registros dos marcos, registros dos veículos — [] se não veio). Guarda
    marcos e veículos ao lado dos CSV (JSON) para conferência."""
    try:
        from playwright.sync_api import TimeoutError as Tempo, sync_playwright
    except ImportError:
        raise FalhaRobo("Falta o pacote playwright: rode  pip install playwright")

    pasta_destino = Path(pasta_destino)
    pasta_destino.mkdir(parents=True, exist_ok=True)
    PERFIL.mkdir(parents=True, exist_ok=True)
    respostas = []

    def guardar(r):
        if MARCOS_URL in r.url and r.request.method == "GET" and r.ok:
            try:
                respostas.append(r.json())
            except Exception:   # noqa: BLE001 — resposta cortada: a página busca de novo
                pass

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PERFIL), channel="msedge", headless=not visivel, accept_downloads=True,
            viewport={"width": 1600, "height": 1000})
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(f"{URL}/romaneios", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_load_state("networkidle", timeout=60000)
            if _na_tela_de_login(page):
                if not pedir_login:
                    raise FalhaRobo("a sessão do LogBio expirou: entre de novo (Atualizar agora → LogBio, "
                                    "ou manage.py baixar_viagens --visivel).")
                if not visivel:
                    log("A sessão do LogBio expirou: abrindo a janela para entrar…")
                    ctx.close()
                    return baixar(pasta_destino, visivel=True, espera_login_s=espera_login_s, log=log,
                                  pedir_login=pedir_login)
                log("Entre no LogBio na janela do Edge.")
                fim = time.time() + espera_login_s
                while _na_tela_de_login(page):
                    if time.time() > fim:
                        raise FalhaRobo("O login no LogBio não foi feito a tempo.")
                    page.wait_for_timeout(1000)
                page.goto(f"{URL}/romaneios", wait_until="domcontentloaded", timeout=60000)
                page.wait_for_load_state("networkidle", timeout=60000)

            log("Controle de Viagens: exportando o CSV do mês…")
            try:
                contador = page.get_by_text(re.compile(r"^\d+ registros?$")).first
                antes = contador.inner_text(timeout=60000)
                mes = page.get_by_role("button", name="Mês", exact=True)
                mes.click()
                # Exportar antes de a lista trocar baixa o CSV do DIA (visto
                # em 12/12/2026): espera o botão marcado e o contador mudar
                # (no dia 1º o contador do mês é o do dia — segue depois).
                page.wait_for_function("b => b.getAttribute('aria-pressed') === 'true'",
                                       arg=mes.element_handle(), timeout=30000)
                _esperar_lista(page, contador, antes)
                agora = datetime.now()
                csvs = [_exportar(page, contador, pasta_destino, agora, "atual", log)]
                # Mês anterior também: só o CSV tem o nº da NF, e as notas do
                # fim do mês passado ainda estão na colheita (o campo de mês
                # aparece no modo "Mês").
                antes = contador.inner_text()
                a, m = (agora.year - 1, 12) if agora.month == 1 else (agora.year, agora.month - 1)
                page.locator("input[type=month]").fill(f"{a:04d}-{m:02d}")
                _esperar_lista(page, contador, antes)
                csvs.insert(0, _exportar(page, contador, pasta_destino, agora, "anterior", log))
            except Tempo:
                raise FalhaRobo("Não consegui exportar o CSV do Controle de Viagens.")

            log("Painel: lendo os horários das viagens (30 dias)…")
            ctx.on("response", guardar)
            page.goto(f"{URL}/dashboard", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_load_state("networkidle", timeout=60000)
            try:
                page.get_by_role("button", name="7 dias", exact=True).click()
                page.wait_for_load_state("networkidle", timeout=60000)
                respostas.clear()       # só a busca dos 30 dias
                page.get_by_role("button", name="30 dias", exact=True).click()
                page.wait_for_load_state("networkidle", timeout=120000)
            except Tempo:
                raise FalhaRobo("Não consegui trocar o período do Tempo de ciclo no painel do LogBio.")
            for _ in range(60):          # a página busca em partes de 1000
                if respostas:
                    break
                page.wait_for_timeout(1000)
            page.wait_for_timeout(2000)
            if not respostas:
                raise FalhaRobo("O painel do LogBio não trouxe os horários das viagens.")
            marcos = [x for lote in respostas if isinstance(lote, list) for x in lote]
            (pasta_destino / f"viagens_marcos_{agora:%Y%m%d_%H%M%S}.json").write_text(
                json.dumps(marcos, ensure_ascii=False), encoding="utf-8")
            veiculos = _ler_veiculos(page, log)
            if veiculos:
                (pasta_destino / f"viagens_veiculos_{agora:%Y%m%d_%H%M%S}.json").write_text(
                    json.dumps(veiculos, ensure_ascii=False), encoding="utf-8")
            _limpar(pasta_destino)
            return csvs, marcos, veiculos
        finally:
            for pg in list(ctx.pages):
                try:
                    pg.close()
                except Exception:
                    pass
            try:
                ctx.close()
            except Exception:
                pass
