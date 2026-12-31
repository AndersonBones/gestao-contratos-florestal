"""
Controle de acesso por seção do menu (Cadastros/Planejamento/Dados/
Administração — "Gestão" fica de fora por decisão de produto).

Aplicado nos arquivos core/urls_*.py (não dentro das views): a seção de uma
rota é uma decisão de roteamento/produto, não do domínio da view em si.
"""
from functools import wraps

from django.http import JsonResponse
from django.urls import path
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed

NIVEL_ORDEM = {"NENHUM": 0, "VISUALIZACAO": 1, "EDICAO": 2}

_METODOS_ESCRITA = {"POST", "PUT", "PATCH", "DELETE"}
_token_auth = TokenAuthentication()


def _usuario_do_token(request):
    """
    Autentica o request via Token (mesma classe usada globalmente pelo DRF,
    ver DEFAULT_AUTHENTICATION_CLASSES). Não dá pra confiar em request.user
    aqui: esse wrapper roda ANTES da view (já decorada com @api_view) fazer
    sua própria autenticação — request.user, neste ponto, é só o que o
    AuthenticationMiddleware do Django resolve por SESSÃO (sempre anônimo,
    já que a autenticação real é por Token, não por sessão/cookie).
    """
    try:
        resultado = _token_auth.authenticate(request)
    except AuthenticationFailed:
        return None
    return resultado[0] if resultado else None


def nivel_usuario(user, secao):
    """Nível de acesso do usuário numa seção. Superusuário sempre tem EDICAO."""
    if user is None or not getattr(user, "is_authenticated", False):
        return "NENHUM"
    if getattr(user, "is_superuser", False):
        return "EDICAO"
    perfil = getattr(user, "perfil", None)
    if perfil is None:
        return "NENHUM"
    return getattr(perfil, secao, "NENHUM")


def _tem_nivel(user, secoes, nivel_minimo):
    minimo = NIVEL_ORDEM[nivel_minimo]
    return any(NIVEL_ORDEM.get(nivel_usuario(user, s), 0) >= minimo for s in secoes)


def secao_view(view_func, *secoes, escrita_apenas=False, nivel_minimo_escrita="EDICAO",
                escrita_anonima_ok=False):
    """
    Envolve uma view function-based do DRF exigindo nível de acesso numa (ou
    mais, em OR) seção do menu.

    - Métodos de escrita (POST/PUT/PATCH/DELETE): sempre exigem login E, por
      padrão, EDICAO em pelo menos uma das `secoes` — nunca liberado sem
      login. `nivel_minimo_escrita="VISUALIZACAO"` baixa essa exigência pra
      rotas que gravam dado derivado/recalculado a partir de dados já
      importados (não edição manual do usuário) — login continua
      obrigatório, só o nível exigido muda. `escrita_anonima_ok=True` vai
      além disso e libera a escrita mesmo SEM login — usar só em rotas que
      não aceitam nenhum dado arbitrário do usuário e cujo próprio código já
      restringe o que pode ser alterado (ex. recalcular-realizados só
      sobrescreve meses passados a partir do já importado, nunca projeção
      manual do mês corrente/futuro). A view em si também precisa liberar
      AllowAny (ver @permission_classes), senão o DRF barra antes de chegar
      aqui.
    - Métodos seguros (GET/HEAD/OPTIONS): exigem VISUALIZACAO — a menos que
      `escrita_apenas=True` (usado quando o GET é lido por telas de outras
      seções fora deste controle, ex. dropdowns/cards de "Gestão").
    - Modo "somente leitura" (sem login): leitura é liberada mesmo sem
      autenticar, EXCETO pra "administracao" (lista nome/e-mail de todos os
      usuários — não deve ficar visível a quem não logou). Quem já logou
      continua sujeito ao nível gravado no PerfilUsuario normalmente (login
      pode, inclusive, ser MAIS restritivo que o modo somente-leitura, se o
      admin configurou NENHUM pra alguma seção daquele usuário).

    Retorna JsonResponse diretamente (não levanta exceção do DRF): este
    wrapper roda FORA do ciclo de dispatch/exception-handling do DRF (recebe
    o request Django cru, antes de chegar na view decorada), então uma
    exceção do rest_framework aqui viraria erro 500 não tratado — só o
    próprio DRF, dentro de view_func, sabe converter suas exceções em JSON.
    """
    leitura_anonima_ok = "administracao" not in secoes

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        eh_leitura = request.method not in _METODOS_ESCRITA
        user = _usuario_do_token(request)

        if user is None:
            if eh_leitura and (escrita_apenas or leitura_anonima_ok):
                return view_func(request, *args, **kwargs)
            if not eh_leitura and escrita_anonima_ok:
                return view_func(request, *args, **kwargs)
            return JsonResponse(
                {"detail": "Faça login para continuar."}, status=401)

        if not eh_leitura:
            if not _tem_nivel(user, secoes, nivel_minimo_escrita):
                return JsonResponse(
                    {"detail": "Sem permissão de edição para esta seção."}, status=403)
        elif not escrita_apenas:
            if not _tem_nivel(user, secoes, "VISUALIZACAO"):
                return JsonResponse(
                    {"detail": "Sem permissão de acesso a esta seção."}, status=403)
        return view_func(request, *args, **kwargs)
    return wrapper


def secoes_urlpatterns(urlpatterns, *secoes, escrita_apenas=False, nivel_minimo_escrita="EDICAO",
                        escrita_anonima_ok=False):
    """Aplica secao_view em todos os path() de uma lista de urlpatterns."""
    novos = []
    for p in urlpatterns:
        novos.append(path(
            str(p.pattern),
            secao_view(p.callback, *secoes, escrita_apenas=escrita_apenas,
                       nivel_minimo_escrita=nivel_minimo_escrita,
                       escrita_anonima_ok=escrita_anonima_ok),
            name=p.name,
        ))
    return novos


__all__ = ["NIVEL_ORDEM", "nivel_usuario", "secao_view", "secoes_urlpatterns"]
