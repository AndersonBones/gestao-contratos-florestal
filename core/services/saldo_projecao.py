"""
"Saldo á Projetar" nunca negativo.

Saldo á Projetar de um contrato = (Qtde Ctr − Entregue) − projeção futura, em
que a projeção futura soma, em TODAS as filiais, os meses do mês corrente em
diante (mesma conta da tela de Projeção de Compra e de
core/views/projecoes.py::projecao_futura_por_contrato_id).

Quando a conta fica negativa, `ajustar_excesso_projecao` tira o excesso do
ÚLTIMO mês projetado; se esse mês não bastar, zera-o e segue para o mês
anterior, até zerar o excesso. Regras:

- o mês corrente nunca é mexido (nem os passados): é o mês em andamento, e o
  que já foi entregue nele está saindo do saldo;
- mês fechado (Projecao.fechado) também não, mesmo no futuro;
- vários pedidos do contrato no mesmo mês (filiais) perdem na proporção do
  volume de cada um;
- contrato sem Qtde Ctr cadastrada fica de fora — sem quantidade não há saldo
  para comparar, e cortar ali zeraria a projeção inteira;
- contrato com a projeção em revisão (Contrato.projecao_em_revisao) também
  fica de fora, até o usuário desmarcar no cadastro;
- se nem os meses seguintes ao corrente bastarem (excesso todo no mês
  corrente), sobra o negativo — não há o que cortar pela regra.

Chamado depois de gravar projeção (salvar_campo/bulk/lista/atualizar) e de
mudar a Qtde Ctr ou a revisão do contrato — só para aquele contrato — e, para
todos, no fim da importação da ZCP015 (entrega nova diminui o saldo).

Histórico: de 19/11 a 02/12/2026 (1.4.2 a 1.4.3) o corte não rodava na
importação, porque cortaria de uma vez contratos com cadastro errado. Em
02/12/2026 o usuário pôs os suspeitos em revisão (migração 0122) e pediu o
corte de volta na importação.
"""
import math
from datetime import date

from django.db import transaction
from django.db.models import Q

from core.db_router import alias_escrita

# Excesso abaixo disto é arredondamento (volume com 3 casas).
_TOLERANCIA = 0.01


def ajustar_excesso_projecao(contrato_ids=None, hoje=None, dry_run=False):
    """
    Corta a projeção futura que passa do saldo de cada contrato (ver o
    docstring do módulo). `contrato_ids=None` verifica todos.

    Devolve a lista do que mudou, um item por Projecao:
    {contrato_id, numero_contrato, pedido_filho_id, mes, ano,
     volume_anterior, volume_m3}.
    """
    from core.models import Contrato, PedidoFilho, Projecao
    from core.views.romaneios import entregue_por_contrato_id

    hoje = hoje or date.today()
    atual = (hoje.year, hoje.month)

    contratos = Contrato.objects.filter(quantidade_contrato__gt=0, projecao_em_revisao=False)
    if contrato_ids is not None:
        ids = {int(c) for c in contrato_ids if c}
        if not ids:
            return []
        contratos = contratos.filter(id__in=ids)
    qtde_por_contrato = dict(contratos.values_list("id", "quantidade_contrato"))
    if not qtde_por_contrato:
        return []
    numero_por_contrato = dict(
        Contrato.objects.filter(id__in=qtde_por_contrato).values_list("id", "numero_contrato"))

    contrato_do_pedido = dict(
        PedidoFilho.objects.filter(contrato_id__in=qtde_por_contrato).values_list("id", "contrato_id"))
    if not contrato_do_pedido:
        return []

    futuras = (Projecao.objects
               .filter(pedido_filho_id__in=contrato_do_pedido)
               .filter(Q(ano__gt=atual[0]) | Q(ano=atual[0], mes__gte=atual[1]))
               .values_list("id", "pedido_filho_id", "mes", "ano", "volume_m3", "fechado"))

    projetado = {}      # contrato_id -> projeção do mês corrente em diante
    cortaveis = {}      # contrato_id -> [(ano, mes, id, pid, volume)] depois do mês corrente
    for pk, pid, mes, ano, volume, fechado in futuras:
        cid = contrato_do_pedido[pid]
        volume = volume or 0
        projetado[cid] = projetado.get(cid, 0) + volume
        if (ano, mes) > atual and not fechado and volume > 0:
            cortaveis.setdefault(cid, []).append((ano, mes, pk, pid, volume))

    entregue = entregue_por_contrato_id()
    ajustes = []
    for cid, total in projetado.items():
        saldo = max(0.0, (qtde_por_contrato[cid] or 0) - (entregue.get(cid, 0) or 0))
        excesso = total - saldo
        if excesso <= _TOLERANCIA or cid not in cortaveis:
            continue
        por_mes = {}
        for ano, mes, pk, pid, volume in cortaveis[cid]:
            por_mes.setdefault((ano, mes), []).append((pk, pid, volume))
        for (ano, mes) in sorted(por_mes, reverse=True):
            if excesso <= _TOLERANCIA:
                break
            linhas = por_mes[(ano, mes)]
            total_mes = sum(v for _pk, _pid, v in linhas)
            if total_mes <= excesso:
                fator = 0.0
                excesso -= total_mes
            else:
                fator = (total_mes - excesso) / total_mes
                excesso = 0.0
            for pk, pid, volume in linhas:
                # Arredonda PARA CIMA (3 casas): o corte nunca deixa a
                # projeção abaixo do saldo — o portão do bônus Fim de Contrato
                # (bonus_engine.py) exige entregue + projeção >= Qtde Ctr.
                novo = min(volume, math.ceil(volume * fator * 1000 - 1e-6) / 1000)
                if abs(novo - volume) < 1e-9:
                    continue
                ajustes.append({
                    "id": pk, "contrato_id": cid,
                    "numero_contrato": numero_por_contrato.get(cid) or "",
                    "pedido_filho_id": pid, "mes": mes, "ano": ano,
                    "volume_anterior": volume, "volume_m3": novo,
                })

    if ajustes and not dry_run:
        with transaction.atomic(using=alias_escrita()):
            for a in ajustes:
                p = Projecao.objects.get(pk=a["id"])
                p.volume_m3 = a["volume_m3"]
                p.save(update_fields=["volume_m3", "atualizado_em"])
    for a in ajustes:
        del a["id"]
    return ajustes


def ajustar_contratos_dos_pedidos(pedido_ids):
    """Atalho para as views de projeção: ajusta só os contratos dos pedidos gravados."""
    from core.models import PedidoFilho

    cids = set(PedidoFilho.objects.filter(id__in=list(pedido_ids))
               .exclude(contrato_id=None).values_list("contrato_id", flat=True))
    return ajustar_excesso_projecao(cids) if cids else []
