"""
Configuração do talhão no Portal (10/12/2026): o que muda com a operação é
do Portal; o que é fixo (código, área, m³/ha do inventário) é do desktop.

- Limites de transporte (o do talhão e o padrão da fazenda): editados aqui,
  valem na hora — bloqueio e saldo até o bloqueio são refeitos com a mesma
  conta do desktop (core/views/florestal.py::_tolerancias) — e o desktop
  recebe pela ponte.
- Talhão novo: criado aqui com código, área e m³/ha; aparece na hora como
  "aguardando o desktop" e, depois que o desktop o cria, vem no retrato
  como qualquer outro.

O retrato do desktop reescreve fazendas e talhões a cada envio; por isso
`aplicar_portal` roda depois dele e depois de cada edição.
"""


def _limite_proprio(dados, op):
    """% do talhão: o do Portal, se já mexido aqui; senão o que veio do desktop."""
    if op is not None and op.limite_definido:
        return op.limite_transporte_pct
    return dados.get("limite_transporte_pct")


def _linha_pendente(op):
    """Linha do talhão criado no Portal que o desktop ainda não recebeu."""
    area = float(op.area_ha or 0)
    volume = round(area * float(op.volume_m3_ha or 0), 3)
    return {"talhao": op.talhao, "status": op.status or "EM_PE", "area_ha": area,
            "volume_m3_ha": op.volume_m3_ha, "volume_m3": volume, "transportado_m3": 0.0,
            "saldo_m3": volume, "pct_transportado": 0.0, "conversao": None,
            "colhido_m3": op.colhido_m3, "arrastado_m3": op.arrastado_m3, "estoque_m3": op.estoque_m3,
            "pendente": True}


def aplicar_portal(fazenda):
    """Põe na fazenda o que é do Portal: os talhões criados aqui que o
    desktop ainda não mandou e os limites de transporte, refazendo o
    bloqueio de cada talhão."""
    from .models import OperacaoFazenda, OperacaoTalhao, Talhao

    ops = {o.talhao: o for o in OperacaoTalhao.objects.filter(fazenda=fazenda)}
    existentes = set(fazenda.talhoes.values_list("codigo", flat=True))
    Talhao.objects.bulk_create([
        Talhao(fazenda=fazenda, codigo=o.talhao, status=o.status or "EM_PE", dados=_linha_pendente(o))
        for o in ops.values() if o.novo and o.talhao not in existentes])

    opf = OperacaoFazenda.objects.filter(fazenda=fazenda).first()
    if opf is not None and fazenda.limite_transporte_pct != opf.limite_transporte_pct:
        fazenda.limite_transporte_pct = opf.limite_transporte_pct
        fazenda.save(update_fields=["limite_transporte_pct"])
    padrao = fazenda.limite_transporte_pct

    alterados = []
    for t in fazenda.talhoes.all():
        d = dict(t.dados)
        op = ops.get(t.codigo)
        proprio = _limite_proprio(d, op)
        # Sem nada do Portal que mexa neste talhão, vale a conta do desktop
        # como veio no retrato.
        do_portal = (d.get("pendente") or (op is not None and op.limite_definido)
                     or (opf is not None and proprio is None))
        if not do_portal:
            continue
        efetivo = proprio if proprio is not None else padrao
        transportado = float(d.get("transportado_m3") or 0)
        vol_tra = round(float(d.get("volume_m3") or 0) * efetivo / 100, 3) if efetivo is not None else None
        saldo = round(vol_tra - transportado, 3) if vol_tra is not None else None
        bloqueado = vol_tra is not None and transportado >= vol_tra
        d.update({"limite_transporte_pct": proprio, "limite_transporte_efetivo": efetivo,
                  "volume_limite_transporte_m3": vol_tra, "saldo_ate_bloqueio_m3": saldo,
                  "bloqueado": bloqueado})
        if d != t.dados or t.bloqueado != bloqueado or t.saldo_ate_bloqueio_m3 != saldo:
            t.dados, t.bloqueado, t.saldo_ate_bloqueio_m3 = d, bloqueado, saldo
            alterados.append(t)
    Talhao.objects.bulk_update(alterados, ["dados", "bloqueado", "saldo_ate_bloqueio_m3"])


def ler_pct(v, contexto):
    """Percentual de bloqueio: vazio = sem valor; senão entre 1 e 300 (a
    mesma regra do desktop, core/views/florestal.py::_ler_pct)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        v = float(str(v).strip().replace(",", "."))
    except (TypeError, ValueError):
        raise ValueError(f"{contexto}: informe um número.")
    if not 1 <= v <= 300:
        raise ValueError(f"{contexto}: informe um percentual entre 1 e 300.")
    return round(v, 2)
