"""
Abertura do rascunho de e-mail e do WhatsApp na máquina do usuário.

Única camada do sistema que toca o SO — é o alvo dos mock.patch nos testes: a
suíte nunca pode abrir Outlook nem navegador.

O que torna isto possível: este backend Django NÃO é um servidor remoto. Ele é
spawnado pelo Tauri e roda na sessão desktop do próprio usuário (ver
src-tauri/src/lib.rs), então o processo Python pode falar com a área de
trabalho dele. Numa aplicação web normal nada disto funcionaria.

Por que .eml e não automação COM do Outlook (pywin32):
  - zero dependência nova (email.message é biblioteca padrão)
  - o pywin32 custaria ~30 MB no bundle e traz a armadilha do `gencache`, que
    tenta escrever dentro do pacote — somente-leitura em sys._MEIPASS. Seria
    exatamente o "funciona em dev e quebra no .exe" que já assombra o projeto.

O header `X-Unsent: 1` (com From/Date/Message-ID omitidos) é o que faz o
Outlook abrir o arquivo como RASCUNHO EDITÁVEL, com o botão Enviar ativo, em
vez de mensagem recebida.

ASSINATURA: o Outlook só insere a assinatura automática em mensagem que ELE
cria (Novo e-mail, Responder, Encaminhar). Um .eml aberto do disco já é uma
mensagem pronta e chega sem assinatura nenhuma. Por isso o app lê a assinatura
que o próprio Outlook salva em %APPDATA%\\Microsoft\\Signatures e a coloca no
fim do corpo — ver `assinatura_outlook`.
"""
import html as _html
import os
import re
import unicodedata
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote, unquote


def pasta_envios():
    """
    %LOCALAPPDATA%\\Biomassa\\envios — sempre local, nunca na pasta de rede
    onde fica o banco (mesma convenção do CACHES em config/settings.py).
    """
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    destino = base / "Biomassa" / "envios"
    destino.mkdir(parents=True, exist_ok=True)
    return destino


def _slug(texto, limite=40):
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", texto).strip("_")[:limite] or "fornecedor"


# -- Assinatura do Outlook ------------------------------------------------------

def pasta_assinaturas():
    """Onde o Outlook clássico grava as assinaturas do usuário."""
    return Path(os.environ.get("APPDATA") or Path.home()) / "Microsoft" / "Signatures"


def _assinatura_padrao_registro():
    """Nome da assinatura padrão de "nova mensagem", quando o Outlook a grava
    no registro. Vazio quando não há (é o comum) ou fora do Windows."""
    try:
        import winreg
    except ImportError:
        return ""
    for versao in ("16.0", "15.0"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                rf"Software\Microsoft\Office\{versao}\Common\MailSettings") as k:
                nome, _ = winreg.QueryValueEx(k, "NewSignature")
                if nome:
                    return str(nome)
        except OSError:
            continue
    return ""


def _escolher_assinatura(pasta):
    """
    O .htm da assinatura a usar: a padrão do registro, se existir; senão a
    única da pasta; havendo várias, a que leva o login do Windows no nome
    (o Outlook nomeia "fulano (fulano@empresa)"); por fim a mais recente.
    """
    arquivos = sorted(pasta.glob("*.htm"))
    if not arquivos:
        return None
    padrao = _assinatura_padrao_registro()
    if padrao and (pasta / f"{padrao}.htm").is_file():
        return pasta / f"{padrao}.htm"
    if len(arquivos) == 1:
        return arquivos[0]
    login = (os.environ.get("USERNAME") or "").lower()
    if login:
        com_login = [a for a in arquivos if login in a.stem.lower()]
        if com_login:
            arquivos = com_login
    return max(arquivos, key=lambda a: a.stat().st_mtime)


def _ler_texto(caminho):
    """O Outlook grava o .htm em windows-1252 (declarado no <meta>) e o .txt
    às vezes em UTF-16 com BOM."""
    b = caminho.read_bytes()
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16")
    if b[:3] == b"\xef\xbb\xbf":
        return b[3:].decode("utf-8")
    m = re.search(rb"charset=[\"']?([\w-]+)", b[:3000])
    try:
        return b.decode(m.group(1).decode() if m else "cp1252")
    except (LookupError, UnicodeDecodeError):
        return b.decode("cp1252", errors="replace")


def assinatura_outlook():
    """
    A assinatura do Outlook do usuário, pronta para o .eml, ou None quando não
    há nenhuma (o e-mail segue sem, como antes).

    Devolve {"html", "estilo", "texto", "imagens": [(cid, bytes, subtipo)]}.

    As imagens LOCAIS da assinatura (a pasta "<nome>_arquivos" ao lado do .htm)
    viram anexos embutidos (cid:) — um caminho de disco no HTML não chega a
    quem recebe. Imagens da internet (http) ficam como estão.

    Os blocos VML do Word (<!--[if gte vml 1]>) saem: duplicam a imagem com
    outro caminho local, e o ramo <![if !vml]> já traz a mesma imagem em <img>.
    """
    try:
        arquivo = _escolher_assinatura(pasta_assinaturas())
        if arquivo is None:
            return None
        bruto = _ler_texto(arquivo)
    except OSError:
        return None

    cabeca = re.search(r"<head[^>]*>(.*?)</head>", bruto, re.S | re.I)
    estilo = "".join(re.findall(r"<style[^>]*>.*?</style>",
                                cabeca.group(1) if cabeca else "", re.S | re.I))
    corpo = re.search(r"<body[^>]*>(.*)</body>", bruto, re.S | re.I)
    corpo = corpo.group(1) if corpo else bruto
    corpo = re.sub(r"<!--\[if gte vml 1\]>.*?<!\[endif\]-->", "", corpo,
                   flags=re.S | re.I)
    corpo = re.sub(r"<!\[if !vml\]>|<!\[endif\]>", "", corpo, flags=re.I)

    imagens, por_arquivo = [], {}

    def embutir(m):
        src = _html.unescape(m.group(2))
        if re.match(r"(?i)(https?:|cid:|data:)", src):
            return m.group(0)
        local = arquivo.parent / unquote(src)
        if not local.is_file():
            return m.group(0)
        chave = str(local.resolve())
        if chave not in por_arquivo:
            cid = f"assinatura{len(imagens) + 1}@biomassa"
            subtipo = local.suffix.lstrip(".").lower().replace("jpg", "jpeg") or "png"
            imagens.append((cid, local.read_bytes(), subtipo))
            por_arquivo[chave] = cid
        return f'{m.group(1)}"cid:{por_arquivo[chave]}"'

    corpo = re.sub(r'(\bsrc=)"([^"]+)"', embutir, corpo, flags=re.I)

    txt = arquivo.with_suffix(".txt")
    if txt.is_file():
        texto = _ler_texto(txt)
    else:
        texto = _html.unescape(re.sub(r"<[^>]+>", " ", corpo))
    texto = "\n".join(l.rstrip() for l in texto.strip().splitlines())

    return {"html": corpo.strip(), "estilo": estilo, "texto": texto,
            "imagens": imagens}


def _html_de_texto(texto):
    """Corpo HTML equivalente ao texto puro — só quando a assinatura obriga a
    existir uma parte HTML. Sem texto, deixa uma linha em branco para o cursor
    cair ACIMA da assinatura."""
    paragrafos = "".join(
        f'<p style="margin:0 0 12px">{_html.escape(p).replace(chr(10), "<br>")}</p>'
        for p in (texto or "").split("\n\n") if p.strip())
    return ('<html><body style="font-family:Calibri,Arial,sans-serif;font-size:11pt">'
            f'{paragrafos or "<p><br></p>"}</body></html>')


def _com_assinatura(html_corpo, assinatura):
    """Põe a assinatura no fim do <body> e os estilos dela no <head>."""
    if "<body" not in html_corpo.lower():
        html_corpo = f"<html><body>{html_corpo}</body></html>"
    if assinatura["estilo"]:
        if re.search(r"</head>", html_corpo, re.I):
            html_corpo = re.sub(r"</head>", lambda _m: assinatura["estilo"] + "</head>",
                                html_corpo, count=1, flags=re.I)
        else:
            html_corpo = re.sub(r"<body", lambda _m: f"<head>{assinatura['estilo']}</head><body",
                                html_corpo, count=1, flags=re.I)
    bloco = f'<div class="assinatura-outlook"><br>{assinatura["html"]}</div>'
    i = html_corpo.lower().rfind("</body>")
    return html_corpo[:i] + bloco + html_corpo[i:]


def montar_eml(destinatarios, assunto, corpo_html="", anexos=(), copia=(),
               corpo_texto="", assinatura=None):
    """
    Bytes do .eml.

    `anexos`: [(nome_arquivo, bytes, mimetype_principal, subtipo)]
    `assinatura`: o retorno de `assinatura_outlook()`, ou None.

    Corpo VAZIO por padrão, de propósito: o relatório vai nos anexos e o corpo
    fica livre para a pessoa escrever o recado dela antes de enviar. É o ponto
    do fluxo de rascunho — se o app preenchesse o corpo, ela teria de apagar
    algo toda vez. Com assinatura, o corpo leva só ela, abaixo de uma linha em
    branco.

    Sem From/Date/Message-ID de propósito — quem preenche é o Outlook, com a
    conta do próprio usuário.
    """
    msg = EmailMessage()
    msg["To"] = ", ".join(destinatarios)
    if copia:
        msg["Cc"] = ", ".join(copia)
    msg["Subject"] = assunto
    msg["X-Unsent"] = "1"

    if assinatura:
        corpo_html = _com_assinatura(corpo_html or _html_de_texto(corpo_texto),
                                     assinatura)
        corpo_texto = ((corpo_texto.rstrip("\n") + "\n\n") if corpo_texto.strip()
                       else "\n\n") + assinatura["texto"] + "\n"

    # Corpo em branco: o cursor do Outlook cai aqui e a pessoa escreve. So'
    # monta a parte HTML se alguem realmente passar conteudo (ou houver
    # assinatura, que e' HTML).
    #
    # cte="8bit" (UTF-8 literal) em vez do quoted-printable que o Python usa
    # por padrao: o Outlook nao decodifica QP ao abrir um .eml marcado como
    # X-Unsent, e o texto chegava com "confer=C3=AAncia" e palavras partidas
    # por quebra de linha suave ("sinal=" + "izem"). Aqui o arquivo e' LIDO DO
    # DISCO, nunca transportado por SMTP, entao 8bit e' seguro — nao ha
    # servidor no caminho que precise de 8BITMIME.
    msg.set_content(corpo_texto, cte="8bit")
    if corpo_html:
        msg.add_alternative(corpo_html, subtype="html", cte="8bit")
        if assinatura and assinatura["imagens"]:
            parte_html = msg.get_body(preferencelist=("html",))
            for cid, dados, subtipo in assinatura["imagens"]:
                parte_html.add_related(dados, maintype="image", subtype=subtipo,
                                       cid=f"<{cid}>")

    for nome, dados, principal, subtipo in anexos:
        msg.add_attachment(dados, maintype=principal, subtype=subtipo, filename=nome)

    return msg.as_bytes()


def abrir_rascunho(destinatarios, assunto, corpo_html="", anexos=(), rotulo="",
                   corpo_texto="", copia=()):
    """
    Grava o .eml e abre no cliente de e-mail padrão. Devolve o caminho.

    Levanta OSError quando não há handler de .eml registrado — quem chama
    converte isso em "arquivos salvos em ...", com o caminho, em vez de falhar
    em silêncio.

    `copia`: endereços no Cc. O rascunho abre com eles preenchidos e a pessoa
    ainda pode tirar antes de enviar — como tudo mais neste fluxo, o app
    prepara e quem envia é ela.

    A assinatura do Outlook do usuário entra aqui, e não em quem chama: é
    coisa da máquina dele, como o próprio Outlook (ver o topo do módulo).
    """
    nome = f"{_slug(rotulo)}_{datetime.now():%Y%m%d_%H%M%S}.eml"
    caminho = pasta_envios() / nome
    caminho.write_bytes(
        montar_eml(destinatarios, assunto, corpo_html, anexos, copia=copia,
                   corpo_texto=corpo_texto, assinatura=assinatura_outlook()))
    os.startfile(str(caminho))       # ShellExecute: abre no Outlook
    return str(caminho)


def salvar_anexos(anexos, rotulo=""):
    """
    Fallback quando não dá para abrir o cliente de e-mail: grava os anexos em
    disco e devolve a pasta, para a UI mostrar onde ficaram.
    """
    destino = pasta_envios() / f"{_slug(rotulo)}_{datetime.now():%Y%m%d_%H%M%S}"
    destino.mkdir(parents=True, exist_ok=True)
    for nome, dados, _, _ in anexos:
        (destino / nome).write_bytes(dados)
    return str(destino)


def url_whatsapp(numero_e164, texto):
    """
    A URL é montada AQUI, no servidor, a partir de um número já normalizado —
    o webview nunca a controla. É o que dispensa dar ao frontend qualquer
    primitiva de "abrir URL" (e, com ela, o plugin shell/opener do Tauri).
    """
    return f"https://wa.me/{numero_e164}?text={quote(texto, safe='')}"


def abrir_whatsapp(numero_e164, texto):
    """Abre a conversa no WhatsApp Desktop (ou no navegador). Devolve a URL."""
    url = url_whatsapp(numero_e164, texto)
    try:
        os.startfile(url)
    except OSError:
        # Sem handler para http no shell: o navegador padrão resolve.
        import webbrowser
        webbrowser.open(url)
    return url
