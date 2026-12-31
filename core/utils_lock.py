"""
Trava leve entre processos para operações sensíveis a corrida quando o banco
é compartilhado por rede entre várias instalações do app (ver
core/models.py::OperacaoEmAndamento e a análise de viabilidade multi-PC).

Uso: aplicar como decorator SEMPRE por DENTRO de @api_view (mais próximo da
função), nunca por fora — @api_view autentica o request (Token) e monta o
Request do DRF antes de chamar a view; aplicado por fora, `request.user`
ainda estaria anônimo (ver core/permissoes_secao.py).

    @api_view(["POST"])
    @trava_operacao("fechar_mes")
    def fechar_mes(request):
        ...
"""
from contextlib import contextmanager
from datetime import timedelta
from functools import wraps

from django.db import IntegrityError, transaction
from core.db_router import alias_escrita
from django.utils import timezone
from rest_framework.response import Response

from core.models import OperacaoEmAndamento

# Tempo após o qual uma trava é considerada "travada" por um processo que
# caiu sem liberar (ex. app fechado no meio de uma importação) — passado
# esse tempo, a próxima chamada assume stale e retoma normalmente.
TRAVA_EXPIRA_MINUTOS = 5

_MSG_OCUPADO = ("{usuario} está processando isso agora "
                "— tente novamente em alguns instantes.")


class OperacaoOcupada(Exception):
    """Outro processo está com a trava (mensagem pronta para o usuário)."""


@contextmanager
def travar(nome, usuario=""):
    """A trava como bloco `with` — para quem não é view (a suíte de
    atualização das bases, core/services/suite_bases.py). Levanta
    OperacaoOcupada se outro processo estiver com ela."""
    limite = timezone.now() - timedelta(minutes=TRAVA_EXPIRA_MINUTOS)

    # Checar, e se preciso liberar+recriar, a trava inteira dentro de
    # uma única transação: evita que dois processos decidam ao mesmo
    # tempo que a trava está stale e ambos tentem recriá-la (o que
    # violaria o unique=True em `nome` com um IntegrityError não
    # tratado). select_for_update() é ignorado pelo backend SQLite,
    # mas o BEGIN da transação já serializa escritores concorrentes
    # no arquivo compartilhado.
    with transaction.atomic(using=alias_escrita()):
        trava = (OperacaoEmAndamento.objects
                 .select_for_update()
                 .filter(nome=nome)
                 .first())
        if trava is not None and trava.iniciado_em >= limite:
            raise OperacaoOcupada(_MSG_OCUPADO.format(usuario=trava.usuario or "Outro usuário"))
        if trava is not None:
            # Trava velha (processo anterior não liberou) — assume stale, retoma.
            trava.delete()
        try:
            trava = OperacaoEmAndamento.objects.create(nome=nome, usuario=usuario)
        except IntegrityError:
            # Outro processo venceu a corrida e recriou a trava entre
            # o SELECT e o CREATE acima.
            raise OperacaoOcupada(_MSG_OCUPADO.format(usuario="Outro usuário"))
    trava_id = trava.id
    try:
        yield
    finally:
        # Deleta pelo id que este processo criou, nunca pelo `nome` —
        # se outro processo já reivindicou a trava como stale e a
        # recriou (id diferente), este finally não deve apagá-la.
        OperacaoEmAndamento.objects.filter(pk=trava_id, nome=nome).delete()


def trava_operacao(nome):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            usuario = getattr(request.user, "email", "") or getattr(request.user, "username", "") or ""
            try:
                with travar(nome, usuario):
                    return view_func(request, *args, **kwargs)
            except OperacaoOcupada as e:
                return Response({"detail": str(e)}, status=409)
        return wrapper
    return decorator
