"""
Contas que a suíte usa (13/12/2026, app "Suíte de Atualização", suite_app/):
conferir se a sessão do SGF e do LogBio ainda vale, entrar e TROCAR de conta,
e a lista de conexões do SAP Logon da máquina.

SGF e LogBio guardam o login no perfil do Edge de cada robô
(%LOCALAPPDATA%\\Biomassa\\sgf_navegador e viagens_navegador) — a senha
nunca passa por aqui nem fica salva. Trocar de conta = apagar esse perfil e
entrar de novo na janela do Edge. O perfil é do usuário do Windows que roda a
suíte: os logins têm de ser feitos com ele logado.

O SAP entra pelo Windows (SSO): a conta do SAP é a do usuário do Windows; o
que se escolhe é a conexão do SAP Logon (config.json da suíte, sap_conexao).
"""
import os
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path


class FalhaConta(RuntimeError):
    """Mensagem para a tela."""


def _sgf():
    from core.services import sgf_robo
    return {"nome": "SGF", "perfil": sgf_robo.PERFIL, "url": sgf_robo.URL,
            "logado": lambda page: bool(sgf_robo.NO_SGF.match(page.url)),
            "espera_s": 25}


def _logbio():
    from core.services import viagens_robo
    return {"nome": "LogBio", "perfil": viagens_robo.PERFIL, "url": f"{viagens_robo.URL}/romaneios",
            "logado": lambda page: not viagens_robo._na_tela_de_login(page),
            "espera_s": 15}


SISTEMAS = {"SGF": _sgf, "LogBio": _logbio}


def _sistema(nome):
    if nome not in SISTEMAS:
        raise FalhaConta(f"Sistema desconhecido: {nome}")
    return SISTEMAS[nome]()


def _ocupada():
    """A suíte está rodando agora? (o robô estaria usando o perfil)"""
    try:
        from core.services import suite_bases
        return bool(suite_bases.ler_estado().get("rodando"))
    except Exception:   # noqa: BLE001 — sem a pasta da suíte: não impede
        return False


def _abrir(s, visivel):
    from playwright.sync_api import sync_playwright
    s["perfil"].mkdir(parents=True, exist_ok=True)
    p = sync_playwright().start()
    try:
        ctx = p.chromium.launch_persistent_context(str(s["perfil"]), channel="msedge", headless=not visivel)
    except Exception as e:
        p.stop()
        if "user data directory is already in use" in str(e).lower() or "existing browser session" in str(e).lower():
            raise FalhaConta(f"O perfil do {s['nome']} está aberto em outro Edge (o robô rodando?): "
                             "espere terminar e tente de novo.")
        raise FalhaConta(f"Não abriu o Edge: {str(e).splitlines()[0][:200]}")
    return p, ctx


def _fechar(p, ctx):
    for pg in list(ctx.pages):
        try:
            pg.close()
        except Exception:   # noqa: BLE001
            pass
    try:
        ctx.close()
    finally:
        p.stop()


def _esperar_logado(page, s, segundos):
    import time
    fim = time.time() + segundos
    while time.time() < fim:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:   # noqa: BLE001 — navegando
            pass
        if s["logado"](page):
            # Firme: a página pode estar no site um instante antes de o
            # login redirecionar (Microsoft, /login do LogBio).
            page.wait_for_timeout(3000)
            if s["logado"](page):
                return True
        page.wait_for_timeout(1000)
    return False


def conferir(nome):
    """(True, texto) se a sessão guardada ainda entra sem pedir login."""
    s = _sistema(nome)
    if not s["perfil"].exists():
        return False, "Nunca entrou nesta máquina com este usuário do Windows."
    if _ocupada():
        return None, "A suíte está rodando agora: confira quando terminar."
    p, ctx = _abrir(s, visivel=False)
    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(s["url"], wait_until="domcontentloaded", timeout=60000)
        if _esperar_logado(page, s, s["espera_s"]):
            return True, "Sessão válida: a suíte entra sozinha."
        return False, "Sessão expirada: clique em Entrar."
    except FalhaConta:
        raise
    except Exception as e:   # noqa: BLE001 — sem internet etc.
        return False, f"Não deu para conferir: {str(e).splitlines()[0][:160]}"
    finally:
        _fechar(p, ctx)


def entrar(nome, trocar=False, espera_s=300, log=print):
    """Abre o Edge do robô para a pessoa entrar (e, com `trocar`, apaga antes
    a sessão guardada — entra com outra conta). Volta quando o login termina."""
    s = _sistema(nome)
    if _ocupada():
        raise FalhaConta("A suíte está rodando agora: troque a conta quando terminar.")
    if trocar and s["perfil"].exists():
        try:
            shutil.rmtree(s["perfil"])
        except OSError as e:
            raise FalhaConta(f"Não deu para apagar a sessão do {nome} (o Edge do robô está aberto?): {e}")
    p, ctx = _abrir(s, visivel=True)
    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(s["url"], wait_until="domcontentloaded", timeout=60000)
        log(f"Entre no {nome} na janela do Edge"
            + (" (marque 'Manter conectado: Sim')." if nome == "SGF" else "."))
        if not _esperar_logado(page, s, espera_s):
            raise FalhaConta(f"O login no {nome} não foi feito em {espera_s // 60} min.")
        page.wait_for_timeout(2000)       # deixa o site gravar a sessão no perfil
        return True
    finally:
        _fechar(p, ctx)


# ── SAP ──────────────────────────────────────────────────────────────────────

def _arquivos_sap():
    base = Path(os.environ.get("APPDATA") or Path.home()) / "SAP" / "Common"
    return [base / "SAPUILandscape.xml", base / "SAPUILandscapeGlobal.xml"]


def conexoes_sap(arquivos=None):
    """As conexões do SAP Logon desta máquina: [{"nome", "sistema", "sso"}],
    sem repetir, na ordem do arquivo. Sem SAP Logon: []."""
    vistas, out = set(), []
    for arq in arquivos or _arquivos_sap():
        try:
            raiz = ET.parse(arq).getroot()
        except (OSError, ET.ParseError):
            continue
        for sv in raiz.iter("Service"):
            nome = (sv.get("name") or "").strip()
            if sv.get("type", "SAPGUI") != "SAPGUI" or not nome or nome in vistas:
                continue
            vistas.add(nome)
            out.append({"nome": nome, "sistema": sv.get("systemid") or "",
                        "sso": sv.get("sncop") == "9" or "single sign-on" in nome.lower()})
    return out
