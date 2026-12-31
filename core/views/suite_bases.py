"""
Painel "Atualização das bases" (Base de Dados): a suíte SGF → ZSD033N →
ZCP015 (core/services/suite_bases.py) — andamento, histórico, "Atualizar
agora", agendamento e configuração do SAP. Funciona de qualquer PC: tudo vai
pela pasta da suíte na rede, e a vigia da máquina da suíte é quem roda.
"""
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core.services import suite_bases as suite


def _quem(request):
    u = request.user
    return (getattr(u, "email", "") or getattr(u, "username", "") or "") if u and u.is_authenticated else ""


def _painel():
    try:
        return Response(suite.painel())
    except suite.FalhaSuite as e:          # sem F:/VPN
        return Response({"detail": str(e)}, status=503)


@api_view(["GET"])
def painel(request):
    return _painel()


@api_view(["GET"])
def acompanhar(request):
    """O mesmo painel, consultado de 2 em 2 s enquanto roda — silencioso no
    front (sem "Carregando dados…")."""
    return _painel()


@api_view(["GET"])
def status(request):
    """Indicador do menu (todas as telas): roda agora? em que passo? e a
    última, como terminou."""
    try:
        return Response(suite.status())
    except OSError:
        return Response({"disponivel": False})


@api_view(["POST"])
def executar(request):
    try:
        return Response(suite.disparar(request.data.get("etapas") or [], _quem(request)))
    except suite.SuiteOcupada as e:
        return Response({"detail": str(e)}, status=409)
    except suite.FalhaSuite as e:
        return Response({"detail": str(e)}, status=400)


@api_view(["POST"])
def configurar(request):
    try:
        return Response({"config": suite.gravar_config(request.data or {})})
    except suite.FalhaSuite as e:
        return Response({"detail": str(e)}, status=400)


@api_view(["POST"])
def agendamento(request):
    try:
        horas = request.data.get("horas") or request.data.get("hora")
        return Response({"agenda": suite.alterar_agendamento(request.data.get("ativa"), horas,
                                                             request.data.get("logbio_min"))})
    except suite.FalhaSuite as e:
        return Response({"detail": str(e)}, status=400)
