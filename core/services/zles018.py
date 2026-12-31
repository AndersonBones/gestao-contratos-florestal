"""
Importação da ZLES018 (contratos de frete do SAP) para a Tabela de Frete
(TarifaFrete), 14/12/2026. A tela mostra uma prévia do que muda e só grava
quando o usuário aplica.

Como a planilha vira tarifa (decisões do usuário em 14/12/2026):

- Cada linha é um preço de UMA transportadora num pedido ("Contrato de
  Fretes", o nº do PedidoFilho) e numa modalidade ("Tipo de expedição":
  01 Dedicado, 12 Reversa, 11 Boi Piranha; 13 Oportunidade não tem
  modalidade no app e fica de fora). O pedido diz o contrato e a filial.
- Preço atual de uma transportadora = a linha de início de validade mais
  recente que já começou. Preço da tarifa = MÉDIA das transportadoras
  (o app não separa por transportadora), na unidade do contrato: preço em KG
  num contrato em TO vira R$/t (× 1000); unidade que não converte fica de fora.
- Contrato + filial SEM frete nenhum no app: cria as modalidades da planilha.
  Contrato + filial que já tem frete: só atualiza as modalidades que ele já
  tem — a Projeção de Compra usa a MÉDIA das modalidades do mês
  (core/views/projecoes.py::_tarifa_frete_map), e uma modalidade a mais
  mudaria o frete projetado (69 casos em 14/12/2026; o usuário preferiu não).
- Atualizar: preço novo com início depois do da tarifa vigente fecha a
  vigente na véspera e abre outra; senão o preço é trocado na própria tarifa.
  Tarifa futura cadastrada no app não é mexida.
- Vigência (14/12/2026, a pedido do usuário): a tarifa vai até o fim do
  pedido (ou do contrato), sem passar do fim de validade do SAP (9999 = sem
  fim). Tarifa vigente com o preço igual que acaba antes disso é ESTENDIDA
  (senão a Projeção segue com "frete a cadastrar" nos meses depois dela).
  Nunca encurta e nunca invade uma tarifa futura da mesma modalidade.
- Só contrato FOB recebe tarifa (o cadastro manual também só oferece FOB).
- Pedido ou contrato já encerrado no app fica de fora; tarifa nova vai até o
  fim do pedido (ou do contrato) e nunca termina antes de começar.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta

MODALIDADE = {"01": "DEDICADO", "12": "REVERSA", "11": "BIO_PIRANHA"}
FIM_PADRAO = date(2099, 12, 31)
COLUNAS = ("Contrato de Fretes", "Parceiro Destino", "Frete", "Unidade de medida", "Fornecedor serviços",
           "Tipo de expedição", "Início da validade", "Fim da validade")


class PlanilhaInvalida(Exception):
    pass


def _texto(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _pedido(v):
    return _texto(v).lstrip("0")


def _data(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = _texto(v)
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    return None


def ler(arquivo):
    """Linhas da planilha (dicts com as COLUNAS). Lê tudo como texto/objeto
    (pandas tiraria o zero à esquerda dos códigos)."""
    import pandas as pd
    try:
        df = pd.read_excel(arquivo, dtype=object)
    except Exception as e:
        raise PlanilhaInvalida(f"Não deu para ler a planilha: {e}")
    faltam = [c for c in COLUNAS if c not in df.columns]
    if faltam:
        raise PlanilhaInvalida("Não parece a ZLES018: faltam as colunas " + ", ".join(faltam))
    df = df.where(pd.notna(df), None)
    if "Código de eliminação" in df.columns:
        df = df[df["Código de eliminação"].fillna("Não").astype(str).str.strip().str.lower() != "sim"]
    return df.to_dict("records")


def _converter(preco, unidade_preco, unidade_contrato):
    """Preço na unidade do contrato, ou None se não converte."""
    up, uc = (unidade_preco or "").upper(), (unidade_contrato or "M3").upper()
    if up == uc:
        return preco
    if up == "KG" and uc == "TO":
        return preco * 1000
    if up == "TO" and uc == "KG":
        return preco / 1000
    return None


def plano(linhas, hoje=None, using=None):
    """O que a importação faria, sem gravar: {"acoes": [...], "ignorados":
    [...], "resumo": {...}}. Cada ação: acao (criar/atualizar/fechar_e_criar/
    igual), ids e valores para gravar e os campos para a tela. `using`: de
    onde ler o cadastro (aplicar() lê do banco de escrita, não da cópia local)."""
    from core.models import PedidoFilho, TarifaFrete

    hoje = hoje or date.today()
    ignorados = defaultdict(set)      # motivo -> pedidos
    # (pedido, modalidade, transportadora) -> linha atual
    atual = {}
    destino_do_pedido = defaultdict(set)
    for l in linhas:
        pedido = _pedido(l.get("Contrato de Fretes"))
        if not pedido:
            continue
        mod = MODALIDADE.get(_texto(l.get("Tipo de expedição")).zfill(2))
        if mod is None:
            ignorados["modalidade sem par no app (Oportunidade)"].add(pedido)
            continue
        inicio = _data(l.get("Início da validade"))
        fim = min(_data(l.get("Fim da validade")) or FIM_PADRAO, FIM_PADRAO)   # 9999-12-31 = sem fim
        try:
            preco = float(l.get("Frete"))
        except (TypeError, ValueError):
            continue
        if inicio is None or inicio > hoje or fim < hoje:
            continue
        destino_do_pedido[pedido].add(_texto(l.get("Parceiro Destino")))
        k = (pedido, mod, _texto(l.get("Fornecedor serviços")))
        if k not in atual or inicio >= atual[k]["inicio"]:
            atual[k] = {"inicio": inicio, "fim": fim, "preco": preco,
                        "unidade": _texto(l.get("Unidade de medida"))}

    por_pm = defaultdict(list)        # (pedido, modalidade) -> linhas atuais das transportadoras
    for (pedido, mod, _t), v in atual.items():
        por_pm[(pedido, mod)].append(v)

    pedidos = defaultdict(list)
    for p in PedidoFilho.objects.using(using).select_related("contrato__fornecedor").exclude(numero_pedido=None):
        pedidos[_pedido(p.numero_pedido)].append(p)
    tarifas = defaultdict(list)
    for t in TarifaFrete.objects.using(using).all():
        tarifas[(t.contrato_id, str(t.filial), t.modalidade)].append(t)
    com_frete = {(c, f) for c, f, _m in tarifas}

    acoes = []
    vistos = set()
    for (pedido, mod), ls in sorted(por_pm.items()):
        pfs = pedidos.get(pedido)
        if not pfs:
            ignorados["pedido sem cadastro no app"].add(pedido)
            continue
        for pf in pfs:
            c = pf.contrato
            filial = str(pf.filial)
            if filial not in destino_do_pedido[pedido]:
                ignorados["filial do pedido no app diferente da ZLES018"].add(pedido)
                continue
            if (c.modalidade_transporte or "").upper() != "FOB":
                ignorados["contrato não é FOB"].add(pedido)
                continue
            if pf.data_fim and pf.data_fim < hoje:
                ignorados["pedido encerrado no app"].add(pedido)
                continue
            if c.data_fim and c.data_fim < hoje:
                ignorados["contrato encerrado no app"].add(pedido)
                continue
            precos = [_converter(v["preco"], v["unidade"], c.unidade_medida) for v in ls]
            if any(p is None for p in precos):
                ignorados["unidade do frete não converte para a do contrato"].add(pedido)
                continue
            chave = (c.id, filial, mod)
            if chave in vistos:       # o mesmo pedido duas vezes no app
                continue
            vistos.add(chave)
            novo = round(sum(precos) / len(precos), 2)
            inicio = max(v["inicio"] for v in ls)
            # até onde a tarifa vale: fim do pedido (ou do contrato), sem
            # passar do fim de validade do SAP
            alvo = min(pf.data_fim or c.data_fim or FIM_PADRAO, max(v["fim"] for v in ls))
            base = {"contrato_id": c.id, "numero_contrato": c.numero_contrato or "", "numero_pedido": pedido,
                    "fornecedor": c.fornecedor.nome if c.fornecedor_id else "", "filial": filial,
                    "modalidade": mod, "preco_novo": novo, "transportadoras": len(ls),
                    "precos_transportadoras": sorted({round(p, 2) for p in precos})}
            existentes = tarifas.get(chave, [])
            vigentes = sorted((t for t in existentes if t.data_inicio <= hoje <= t.data_fim),
                              key=lambda t: t.data_inicio)
            futuras = sorted((t for t in existentes if t.data_inicio > hoje), key=lambda t: t.data_inicio)
            if not existentes:
                if (c.id, filial) in com_frete:
                    ignorados["modalidade que o contrato + filial ainda não tem (mudaria a média)"].add(pedido)
                    continue
                fim = alvo
                if fim < inicio:
                    ignorados["preço começa depois do fim do contrato/pedido"].add(pedido)
                    continue
                acoes.append({**base, "acao": "criar", "preco_atual": None, "inicio": inicio, "fim": fim})
                continue
            if not vigentes:
                if futuras:
                    ignorados["só tem tarifa futura no app"].add(pedido)
                    continue
                ultima = max(existentes, key=lambda t: t.data_fim)
                ini = max(inicio, ultima.data_fim + timedelta(days=1))
                fim = alvo
                if fim < ini:
                    ignorados["preço começa depois do fim do contrato/pedido"].add(pedido)
                    continue
                acoes.append({**base, "acao": "criar", "preco_atual": None, "inicio": ini, "fim": fim})
                continue
            t = vigentes[-1]
            # vigência: nunca encurta; estende até o alvo, sem encostar numa
            # tarifa futura da mesma modalidade
            fim = max(t.data_fim, alvo)
            if futuras:
                fim = max(t.data_fim, min(fim, futuras[0].data_inicio - timedelta(days=1)))
            comum = {**base, "tarifa_id": t.id, "preco_atual": t.preco, "fim_atual": t.data_fim}
            if abs(t.preco - novo) < 0.005:
                acao = "estender" if fim > t.data_fim else "igual"
                acoes.append({**comum, "acao": acao, "inicio": t.data_inicio, "fim": fim})
            elif inicio > t.data_inicio:
                acoes.append({**comum, "acao": "fechar_e_criar", "fecha_em": inicio - timedelta(days=1),
                              "inicio": inicio, "fim": fim})
            else:
                acoes.append({**comum, "acao": "atualizar", "inicio": t.data_inicio, "fim": fim})

    conta = defaultdict(int)
    for a in acoes:
        conta[a["acao"]] += 1
    lista_ign = [{"motivo": m, "pedidos": len(ps), "exemplos": sorted(ps)[:8]} for m, ps in ignorados.items()]
    lista_ign.sort(key=lambda x: -x["pedidos"])
    return {"acoes": acoes, "ignorados": lista_ign,
            "resumo": {"criar": conta["criar"], "atualizar": conta["atualizar"] + conta["fechar_e_criar"],
                       "estender": conta["estender"], "iguais": conta["igual"], "linhas": len(linhas)}}


def aplicar(linhas, hoje=None):
    """Refaz o plano lendo do banco de escrita e grava, numa transação só.
    Devolve o plano gravado."""
    from django.core.cache import cache
    from django.db import transaction
    from django.utils import timezone

    from core.db_router import alias_escrita
    from core.models import TarifaFrete

    alias = alias_escrita()
    agora = timezone.now()
    with transaction.atomic(using=alias):
        p = plano(linhas, hoje, using=alias)
        for a in p["acoes"]:
            if a["acao"] == "criar":
                TarifaFrete.objects.using(alias).create(
                    contrato_id=a["contrato_id"], filial=a["filial"], modalidade=a["modalidade"],
                    preco=a["preco_novo"], data_inicio=a["inicio"], data_fim=a["fim"])
            elif a["acao"] == "atualizar":
                TarifaFrete.objects.using(alias).filter(pk=a["tarifa_id"]).update(
                    preco=a["preco_novo"], data_fim=a["fim"], atualizado_em=agora)
            elif a["acao"] == "estender":
                TarifaFrete.objects.using(alias).filter(pk=a["tarifa_id"]).update(data_fim=a["fim"],
                                                                                   atualizado_em=agora)
            elif a["acao"] == "fechar_e_criar":
                TarifaFrete.objects.using(alias).filter(pk=a["tarifa_id"]).update(data_fim=a["fecha_em"],
                                                                                   atualizado_em=agora)
                TarifaFrete.objects.using(alias).create(
                    contrato_id=a["contrato_id"], filial=a["filial"], modalidade=a["modalidade"],
                    preco=a["preco_novo"], data_inicio=a["inicio"], data_fim=a["fim"])
    cache.clear()   # ver core/views/projecoes.py::_tarifa_frete_map
    return p
