def perfil(request):
    """Perfil do usuário logado e as pendências que aparecem no menu."""
    u = getattr(request, "user", None)
    if not (u and u.is_authenticated):
        return {}
    p = getattr(u, "perfil", None)
    if p is None:
        return {}
    ctx = {"perfil": p}
    if p.equipe:
        from relatorios.models import Assinatura, Contestacao
        ctx["em_analise"] = Assinatura.objects.filter(
            situacao=Assinatura.EM_ANALISE, documento__substituido_em__isnull=True).count()
        ctx["contestacoes_abertas"] = Contestacao.objects.filter(
            respondido_em__isnull=True, documento__substituido_em__isnull=True).count()
    elif p.fornecedor_id:
        from relatorios.models import Documento
        ctx["pendentes"] = sum(1 for d in Documento.objects.filter(
            fornecedor_id=p.fornecedor_id, substituido_em__isnull=True) if d.pendente)
    return ctx
