"""
O banco de REDE está acessível agora? — decide o MODO OFFLINE do app instalado.

Sem a rede (VPN caída, F: desconectado) o app não pode depender dela para
nada: lê TUDO da cópia local — inclusive usuário e token, que normalmente vão
sempre para a rede (ver core/db_router.py) — e recusa escrita com uma mensagem
clara em vez de "Internal Server Error" (ver core/middleware.py). Gravar
offline e reconciliar depois não existe de propósito: duas máquinas editando a
mesma projeção sem rede não têm como ser juntadas sem perder uma das edições.

A checagem é `os.path.exists` do arquivo de rede numa thread com TIMEOUT: num
drive mapeado sobre VPN instável, o exists sozinho pode travar por dezenas de
segundos (mesmo problema de scripts/server_entry.py::_caminho_acessivel). O
resultado fica guardado por alguns segundos para não sondar a rede a cada
requisição — a tela dispara várias de uma vez.

Sem-op (sempre "disponível") quando DUAL_DB_ATIVO é False: em dev/teste o
"banco de rede" é o próprio arquivo local.
"""
import os
import threading
import time

from django.conf import settings

# Quanto tempo o último resultado vale. Fora do ar, sonda mais vezes para
# voltar ao normal logo que a VPN reconecta.
_TTL_DISPONIVEL_S = 15.0
_TTL_FORA_S = 5.0
_TIMEOUT_SONDA_S = 3.0

_lock = threading.Lock()
_estado = {"disponivel": True, "checado_em": None}

MSG_OFFLINE = ("Sem conexão com o banco da rede (F:) — o app está em modo "
               "somente leitura, com os dados da última sincronização. "
               "Verifique a VPN e tente de novo.")


def _sondar(caminho, timeout_s):
    resultado = {}

    def _checar():
        resultado["ok"] = os.path.exists(caminho)

    t = threading.Thread(target=_checar, daemon=True)
    t.start()
    t.join(timeout_s)
    return resultado.get("ok", False)


def rede_disponivel():
    if not settings.DUAL_DB_ATIVO:
        return True
    agora = time.monotonic()
    with _lock:
        checado_em = _estado["checado_em"]
        ttl = _TTL_DISPONIVEL_S if _estado["disponivel"] else _TTL_FORA_S
        if checado_em is not None and agora - checado_em < ttl:
            return _estado["disponivel"]
    ok = _sondar(settings.DATABASES["rede"]["NAME"], _TIMEOUT_SONDA_S)
    with _lock:
        _estado.update(disponivel=ok, checado_em=time.monotonic())
    return ok


def marcar_rede_fora():
    """A rede caiu NO MEIO de uma requisição (o exists passou, a query não):
    vale como uma sondagem negativa, para as próximas já irem para o local."""
    with _lock:
        _estado.update(disponivel=False, checado_em=time.monotonic())


def eh_erro_de_rede(exc):
    """OperationalError do SQLite que significa "não alcancei o arquivo"."""
    msg = str(exc).lower()
    return "unable to open database file" in msg or "disk i/o error" in msg
