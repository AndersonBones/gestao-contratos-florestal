"""
Robô que baixa o relatório de romaneios do SGF (Inflor) e importa no app.

O SGF não tem login próprio: entra pela conta Microsoft da FS (SSO, com
verificação em duas etapas). Por isso o robô usa o Microsoft Edge instalado
com um PERFIL SÓ DELE (%LOCALAPPDATA%\\Biomassa\\sgf_navegador), que guarda a
sessão entre uma execução e outra:
- com a sessão válida, roda sem janela (headless);
- quando a Microsoft pedir login de novo, abre a janela e espera o usuário
  entrar (marcar "Manter conectado: Sim"), e segue sozinho.

O caminho na tela foi gravado com o usuário em 20/11/2026 (Playwright
codegen): menu Venda → Controle → Romaneio e, no quadro "conteudo", o botão
"Exportar dados para Excel". O usuário garante que a tela do SGF não muda.

Precisa do pacote playwright (pip install playwright) — usa o Edge da
máquina (channel="msedge"), sem baixar navegador.
"""
import os
import re
from datetime import datetime
from pathlib import Path

URL = "https://fsb.inflor.cloud/sgf/DefaultVendaMadControle.aspx"
PERFIL = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Biomassa" / "sgf_navegador"
NO_SGF = re.compile(r"https://fsb\.inflor\.cloud/")


class FalhaRobo(RuntimeError):
    pass


# O item Romaneio do menu (Venda / Controle / Controle / Romaneio [9477]) é
# um submenu escondido; o clique nele só abre este relatório no quadro
# "conteudo" — o robô abre direto, sem passar o mouse pelo menu.
RELATORIO = "Modulos/Transporte/TraVisualizacaoGuiaCemFrm.aspx?cdprocesso=4&cdfuncao=9477"
PAGINA_CONTROLE = re.compile(r"DefaultVendaMadControle\.aspx", re.I)


def _abrir_relatorio(page, log):
    """Da tela inicial do SGF até o botão de exportar. Devolve o botão."""
    if not PAGINA_CONTROLE.search(page.url):
        # Depois do login o SGF abre a escolha de módulos: Venda → Controle.
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    if not PAGINA_CONTROLE.search(page.url):
        log("Abrindo o módulo Venda → Controle…")
        page.get_by_role("button", name="Venda").click()
        page.get_by_role("cell", name="Controle").get_by_role("img").first.click()
        page.wait_for_url(PAGINA_CONTROLE, timeout=60000)
    log("Abrindo o relatório de romaneios…")
    page.evaluate("u => window.open(u, 'conteudo')", RELATORIO)
    botao = page.frame_locator('iframe[name="conteudo"]').get_by_role("button", name="Exportar dados para Excel")
    try:
        botao.wait_for(state="visible", timeout=120000)
    except Exception:
        raise FalhaRobo("Não achei o botão 'Exportar dados para Excel' no relatório de romaneios do SGF.")
    return botao


PLANILHAS = (".xls", ".xlsx", ".csv", ".html", ".htm")


def desempacotar(arquivo):
    """Desde 12/12/2026 o SGF entrega o export num .zip (dentro, a mesma
    planilha HTML .xls de antes): tira a planilha, apaga o .zip e devolve o
    caminho dela. Outro arquivo volta como veio."""
    import zipfile
    arquivo = Path(arquivo)
    if not zipfile.is_zipfile(arquivo):
        return arquivo
    with zipfile.ZipFile(arquivo) as z:
        dentro = [i for i in z.infolist() if not i.is_dir() and Path(i.filename).suffix.lower() in PLANILHAS]
        if not dentro:
            raise FalhaRobo(f"O SGF mandou um .zip sem planilha ({', '.join(z.namelist())[:200]}).")
        maior = max(dentro, key=lambda i: i.file_size)
        saida = arquivo.with_suffix(Path(maior.filename).suffix.lower())
        with z.open(maior) as src, open(saida, "wb") as dst:
            while bloco := src.read(1 << 20):
                dst.write(bloco)
    arquivo.unlink(missing_ok=True)
    return saida


def baixar(pasta_destino, visivel=False, espera_login_s=300, log=print):
    """Baixa o export de romaneios do SGF para `pasta_destino` e devolve o
    caminho do arquivo. Sem sessão válida, abre a janela para o login."""
    try:
        from playwright.sync_api import TimeoutError as Tempo, sync_playwright
    except ImportError:
        raise FalhaRobo("Falta o pacote playwright: rode  pip install playwright")

    pasta_destino = Path(pasta_destino)
    pasta_destino.mkdir(parents=True, exist_ok=True)
    PERFIL.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PERFIL), channel="msedge", headless=not visivel, accept_downloads=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(URL, wait_until="domcontentloaded", timeout=60000)
            try:   # com o cookie do "Manter conectado", a Microsoft devolve sozinha
                page.wait_for_url(NO_SGF, timeout=25000)
            except Tempo:
                if not visivel:
                    log("A sessão da Microsoft expirou: abrindo a janela para entrar…")
                    ctx.close()
                    return baixar(pasta_destino, visivel=True, espera_login_s=espera_login_s, log=log)
                log("Entre com sua conta da FS na janela do Edge (marque 'Manter conectado').")
                try:
                    page.wait_for_url(NO_SGF, timeout=espera_login_s * 1000)
                except Tempo:
                    raise FalhaRobo("O login não foi feito a tempo.")
            page.wait_for_load_state("domcontentloaded")
            botao = _abrir_relatorio(page, log)
            log("Exportando para Excel…")
            with page.expect_download(timeout=600000) as d:
                botao.click()
            download = d.value
            ext = Path(download.suggested_filename or "").suffix or ".xlsx"
            destino = pasta_destino / f"SGF_{datetime.now():%Y%m%d_%H%M%S}{ext}"
            download.save_as(destino)
            return desempacotar(destino)
        finally:
            # Fecha as abas antes do navegador: fechar com a página ainda
            # navegando faz o driver imprimir um "TargetClosedError" (inofensivo).
            for pg in list(ctx.pages):
                try:
                    pg.close()
                except Exception:
                    pass
            try:
                ctx.close()
            except Exception:
                pass
