from .permissoes import perfil_de, tem_inicio


def perfil(request):
    """Menu (abas que o usuário acessa e o nível) e contadores."""
    p = perfil_de(getattr(request, "user", None))
    if p is None:
        return {}
    from apontamento.models import Apontamento, Notificacao
    acesso = p.acessos()
    ctx = {
        "perfil": p,
        "acesso": acesso,
        "mostra_inicio": tem_inicio(request.user),
        # App de campo (uso sem sinal, offline/): quem aponta carga ou lança ticket.
        "usa_campo": p.pode("apontar", escrita=True) or p.pode("descarga", escrita=True),
        "notificacoes_nao_lidas": Notificacao.objects.filter(usuario=request.user, lida_em__isnull=True).count(),
    }
    if "aprovacoes" in acesso:
        from apontamento.servicos import em_aprovacao
        ctx["aprovacoes_pendentes"] = em_aprovacao(request.user).filter(situacao=Apontamento.PENDENTE).count()
    return ctx
