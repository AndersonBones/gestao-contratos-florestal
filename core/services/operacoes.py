"""
Fila de gravação: importações e remoções das bases rodam UMA DE CADA VEZ,
em todas as máquinas, em segundo plano e com o andamento visível.

Por quê (08/12/2026): o banco é um arquivo SQLite no F:, e o SQLite trava o
ARQUIVO INTEIRO enquanto alguém grava. Remover um mês da ZCP015 pela tela
derrubou a importação da ZSD033N da suíte ("database is locked"), e a própria
remoção, pela VPN, passava do tempo da tela — o botão voltava e o servidor
seguia apagando. Duas peças:

1. Trava global `gravacao` (tabela OperacaoEmAndamento, no banco da rede):
   quem grava pesado pega a trava; quem chega depois ESPERA a vez, mostrando
   quem está gravando, em vez de disputar o arquivo. A suíte usa a mesma
   trava (core/services/suite_bases.py::_gravar_com_espera).
2. Segundo plano: a view decorada com `@em_segundo_plano` responde 202 com o
   número da operação e roda numa thread deste processo; a tela acompanha em
   /operacoes/<id> até terminar e recebe o mesmo resultado de antes (ver
   frontend/src/api.js::_aguardarOperacao). Só quando o pedido traz o
   cabeçalho X-Operacao: segundo-plano (o app manda) — sem ele (testes,
   chamadas antigas) a view roda na hora, como sempre.

A trava tem pulso: quem a segura renova `iniciado_em` a cada PULSO_S; parada
há mais de EXPIRA_S (processo que morreu no meio), o próximo assume.
"""
import itertools
import logging
import os
import socket
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from functools import wraps

from django.db import IntegrityError, OperationalError, connections, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

TRAVA = "gravacao"
PULSO_S = 30
EXPIRA_S = 600              # sem pulso por 10 min = quem gravava morreu
ESPERA_VOLTA_S = 3
ESPERA_MAX_S = 30 * 60      # na fila por mais que isso: desiste com erro claro
GUARDAR_S = 15 * 60         # operação terminada fica consultável por este tempo
CABECALHO = "HTTP_X_OPERACAO"

_ops = {}
_ops_lock = threading.Lock()
_seq = itertools.count(1)


def maquina():
    return os.environ.get("COMPUTERNAME") or socket.gethostname()


class FilaOcupada(Exception):
    """Esperou demais pela vez (mensagem pronta para o usuário)."""


# ── trava global ─────────────────────────────────────────────────────────────

def _quem(descricao, usuario):
    texto = f"{descricao} — {usuario or 'alguém'} em {maquina()}"
    return texto[:150]


def _tentar_pegar(descricao, usuario):
    """None se pegou; senão o texto de quem está com ela."""
    from core.db_router import alias_escrita
    from core.models import OperacaoEmAndamento
    limite = timezone.now() - timedelta(seconds=EXPIRA_S)
    with transaction.atomic(using=alias_escrita()):
        atual = OperacaoEmAndamento.objects.using(alias_escrita()).filter(nome=TRAVA).first()
        if atual is not None and atual.iniciado_em >= limite:
            return atual.usuario or "outra gravação"
        if atual is not None:
            atual.delete()
        try:
            OperacaoEmAndamento.objects.using(alias_escrita()).create(nome=TRAVA, usuario=_quem(descricao, usuario))
        except IntegrityError:
            return "outra gravação"
    return None


def _soltar():
    from core.db_router import alias_escrita
    from core.models import OperacaoEmAndamento
    for _ in range(5):
        try:
            OperacaoEmAndamento.objects.using(alias_escrita()).filter(nome=TRAVA).delete()
            return
        except OperationalError:          # banco ocupado num instante: tenta de novo
            time.sleep(2)
    logger.warning("Não deu para soltar a trava de gravação; ela expira sozinha em %s s", EXPIRA_S)


def _pulsar(parar):
    """Renova a trava enquanto a gravação roda (thread à parte). Falha é
    tolerada: a gravação em curso pode estar com o banco, e o pulso seguinte
    resolve; só morre de fato se ficar EXPIRA_S sem nenhum."""
    from core.db_router import alias_escrita
    from core.models import OperacaoEmAndamento
    try:
        while not parar.wait(PULSO_S):
            try:
                OperacaoEmAndamento.objects.using(alias_escrita()).filter(nome=TRAVA).update(
                    iniciado_em=timezone.now())
            except OperationalError:
                pass
    finally:
        connections.close_all()


@contextmanager
def vez_de_gravar(descricao, usuario="", ao_esperar=None, espera_max_s=ESPERA_MAX_S):
    """Espera a vez na fila (chamando `ao_esperar(quem)` enquanto espera),
    grava com a trava renovada e solta no fim. FilaOcupada se esperar demais."""
    inicio = time.monotonic()
    while True:
        try:
            quem = _tentar_pegar(descricao, usuario)
        except OperationalError as e:      # o arquivo travado por uma gravação em curso
            if "locked" not in str(e).lower():
                raise
            quem = "outra gravação no banco"
        if quem is None:
            break
        if ao_esperar:
            ao_esperar(quem)
        if time.monotonic() - inicio > espera_max_s:
            raise FilaOcupada(f"Esperou {espera_max_s // 60} min e o banco seguiu ocupado por: {quem}. "
                              "Tente de novo depois.")
        time.sleep(ESPERA_VOLTA_S)
    parar = threading.Event()
    threading.Thread(target=_pulsar, args=(parar,), daemon=True).start()
    try:
        yield
    finally:
        parar.set()
        _soltar()


def quem_grava():
    """Texto de quem está com a trava agora (ou None) — só leitura."""
    from core.db_router import alias_escrita
    from core.models import OperacaoEmAndamento
    limite = timezone.now() - timedelta(seconds=EXPIRA_S)
    t = OperacaoEmAndamento.objects.using(alias_escrita()).filter(nome=TRAVA, iniciado_em__gte=limite).first()
    return t.usuario if t else None


# ── gravar em lotes ──────────────────────────────────────────────────────────
# Uma transação só segura o arquivo do banco do começo ao fim: apagar um mês
# inteiro pela VPN travava todas as máquinas por minutos. Em lotes, cada um
# confirma em segundos e quem espera (outra máquina, a suíte) grava no meio.

APAGAR_LOTE = 1000


def apagar_em_lotes(qs, lote=APAGAR_LOTE):
    """Mesmo efeito de `qs.delete()` (devolve (total, None)), em transações
    de `lote` linhas. Os ids saem numa leitura só: refiltrar a cada lote
    varreria a tabela de novo pela rede."""
    from core.db_router import alias_escrita
    alias = alias_escrita()
    ids = list(qs.using(alias).values_list("pk", flat=True))
    total = 0
    for i in range(0, len(ids), lote):
        with transaction.atomic(using=alias):
            n, _ = qs.model.objects.using(alias).filter(pk__in=ids[i:i + lote]).delete()
        total += n
    return total, None


# ── operações em segundo plano ───────────────────────────────────────────────

def _agora():
    return timezone.localtime().isoformat(timespec="seconds")


def _publica(op):
    return {k: v for k, v in op.items() if not k.startswith("_")}


def consultar(op_id):
    with _ops_lock:
        op = _ops.get(op_id)
        return _publica(op) if op else None


def ativas():
    """As operações deste processo: as em andamento e as terminadas há pouco."""
    agora = time.monotonic()
    with _ops_lock:
        for k in [k for k, o in _ops.items() if o.get("_fim") and agora - o["_fim"] > GUARDAR_S]:
            del _ops[k]
        return [_publica(o) for o in sorted(_ops.values(), key=lambda o: o["id"], reverse=True)]


def iniciar(base, acao, trabalho, usuario=""):
    """Põe `trabalho()` na fila e devolve a operação (dict). `trabalho` devolve
    (status_http, dados) — o mesmo que a view devolveria."""
    op = {"id": f"{os.getpid()}-{next(_seq)}", "base": base, "acao": acao, "usuario": usuario,
          "situacao": "na_fila", "esperando": None, "criada_em": _agora(), "inicio": None, "fim": None,
          "resultado": None, "erro": None, "status": None}
    with _ops_lock:
        _ops[op["id"]] = op
    threading.Thread(target=_rodar, args=(op, trabalho), daemon=True,
                     name=f"operacao-{base}-{acao}").start()
    return _publica(op)


def _rodar(op, trabalho):
    from core.db_sync import disparar_sync_em_background, marcar_escrita
    rotulo = f"{'Importando' if op['acao'] == 'importar' else 'Removendo'} {op['base']}"

    def esperando(quem):
        op.update(situacao="na_fila", esperando=quem)
    try:
        with vez_de_gravar(rotulo, op["usuario"], ao_esperar=esperando):
            op.update(situacao="rodando", esperando=None, inicio=_agora())
            marcar_escrita()               # as leituras desta máquina vão à rede até a cópia refazer
            status, dados = trabalho()
        if status >= 400:
            op.update(situacao="erro", status=status,
                      erro=(dados or {}).get("detail") if isinstance(dados, dict) else str(dados), resultado=dados)
        else:
            op.update(situacao="ok", status=status, resultado=dados)
    except FilaOcupada as e:
        op.update(situacao="erro", status=409, erro=str(e))
    except Exception as e:                 # noqa: BLE001 — a operação registra o erro, a thread não morre calada
        logger.exception("Operação %s %s falhou", op["acao"], op["base"])
        op.update(situacao="erro", status=500, erro=f"{type(e).__name__}: {e}")
    finally:
        op.update(fim=_agora(), _fim=time.monotonic())
        try:
            marcar_escrita()
            disparar_sync_em_background()
        except Exception:                  # noqa: BLE001
            logger.exception("Falha ao disparar a cópia local depois da operação")
        if op["situacao"] == "ok":
            try:                           # base do retrato: o Portal de Campo recebe sozinho
                from core.services.ponte_online import agendar_apos_importacao
                agendar_apos_importacao(op["base"])
            except Exception:              # noqa: BLE001
                logger.exception("Falha ao agendar a atualização do Portal de Campo")
        connections.close_all()


# ── decorator das views ──────────────────────────────────────────────────────

class _RequisicaoCongelada:
    """O que a view usa do pedido, copiado para a thread: o Django fecha os
    arquivos enviados quando a resposta sai, e a thread segue depois disso."""

    def __init__(self, request):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.http import QueryDict
        from django.utils.datastructures import MultiValueDict
        arquivos = MultiValueDict()
        for chave, lista in request.FILES.lists():
            copias = []
            for f in lista:
                f.seek(0)
                copias.append(SimpleUploadedFile(f.name, f.read(), getattr(f, "content_type", None)))
            arquivos.setlist(chave, copias)
        # Sem deepcopy do request.data: ele carrega os arquivos abertos, que
        # não se copiam assim. Os campos de texto vão um a um; os arquivos,
        # já copiados acima.
        dados = QueryDict(mutable=True)
        if hasattr(request.data, "lists"):
            for chave, valores in request.data.lists():
                if chave not in arquivos:
                    dados.setlist(chave, valores)
        else:
            for chave, valor in dict(request.data or {}).items():
                dados[chave] = valor
        for chave in arquivos:
            dados.setlist(chave, arquivos.getlist(chave))
        self.FILES = arquivos
        self.data = dados
        self.GET = request.GET.copy()
        self.query_params = self.GET
        self.method = request.method
        self.path = request.path
        self.user = request.user
        self.META = {}
        self._request = self


def em_segundo_plano(base, acao):
    """Aplicar POR DENTRO de @api_view/@parser_classes (como trava_operacao).
    Com o cabeçalho do app, enfileira e responde 202 {operacao}; sem ele, roda
    na hora, como antes (testes e chamadas que esperam a resposta pronta)."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            usuario = getattr(request.user, "email", "") or getattr(request.user, "username", "") or ""
            if request.META.get(CABECALHO) != "segundo-plano":
                return view_func(request, *args, **kwargs)
            congelada = _RequisicaoCongelada(request)

            def trabalho():
                resp = view_func(congelada, *args, **kwargs)
                return resp.status_code, getattr(resp, "data", None)
            from rest_framework.response import Response
            return Response({"operacao": iniciar(base, acao, trabalho, usuario)}, status=202)
        return wrapper
    return decorator
