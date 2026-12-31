import io
import time

import numpy as np
import pandas as pd
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Min, Q, Sum
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from core.services.operacoes import apagar_em_lotes, em_segundo_plano
from core.db_router import alias_escrita
from core.models import Zmm172ImportLog, Zmm172Item
from core.utils_lock import trava_operacao

# Relatório SAP ZMM172 (contratos de compra × pedidos) — nomes de coluna EXATOS
# do export Excel. Layout de 18/11/2026: 52 colunas (as 28 do layout de
# 08/11/2026, em outra ordem, mais 24 novas, de "Projeto" a "Cod. Modalidade
# Pagamento"). As colunas são lidas pelo NOME, então a ordem não importa e o
# arquivo do layout antigo continua aceito (as novas ficam vazias). Atenção ao
# "Nº" de Nº JUR/Nº Contrato e ao "N°" (grau) de N° Pedido: o SAP exporta os
# dois símbolos diferentes, e trocar um pelo outro não casa.
COL_MAP = {
    "Empresa":                      "empresa",
    "Safra":                        "safra",
    "Status do Contrato":           "status_contrato",
    "Nº JUR":                       "numero_jur",
    "Nº Contrato":                  "numero_contrato",
    "Item":                         "item",
    "N° Pedido":                    "numero_pedido",
    "Item do Pedido":               "item_pedido",
    "Fornecedor":                   "fornecedor",
    "Nome Fornecedor":              "nome_fornecedor",
    "Fazenda/Origem":               "fazenda_origem",
    "Municipio":                    "municipio",
    "Início per.validade":          "inicio_validade",
    "Fim da validade":              "fim_validade",
    "Código Material":              "material_codigo",
    "Texto breve material":         "material_descricao",
    "UM pedido":                    "unidade",
    "Modalidade de Pagamento":      "modalidade_pagamento",
    "Área(ha)":                     "area_ha",
    "Expectativ min (mst/ha)":      "expectativa_min_mst_ha",
    "Data IPCA":                    "data_ipca",
    "Preço Bruto":                  "preco_bruto",
    "Valor pedido bruto(contrato)": "valor_pedido_bruto",
    "Qtd. Contrato":                "qtd_contrato",
    "Quantidade do Pedido":         "qtd_pedido",
    "Quantidade Entregue":          "qtd_entregue",
    "Saldo Pedido":                 "saldo_pedido",
    "Saldo Contrato":               "saldo_contrato",
    # ── layout de 18/11/2026 ──
    "Projeto":                      "projeto",
    "Tipo de fornecedor":           "tipo_fornecedor",
    "Centro":                       "centro",
    "Matrícula da Fazenda":         "matricula_fazenda",
    "Complemento":                  "complemento",
    "Quantidade Faturada":          "qtd_faturada",
    "Cadência Mensal":              "cadencia_mensal",
    "Modalidade de Bônus":          "modalidade_bonus",
    "Valor total Adiantado":        "valor_adiantado",
    "Valor total Compensado":       "valor_compensado",
    "Saldo do Adiantamento":        "saldo_adiantamento",
    "Regra de Abatimento":          "regra_abatimento",
    "Nr. Rotações":                 "nr_rotacoes",
    "Região":                       "regiao",
    "Elemento PEP":                 "elemento_pep",
    "Cessão Onerosa":               "cessao_onerosa",
    "Mais Valia":                   "mais_valia",
    "Garantias":                    "garantias",
    "Ordem":                        "ordem",
    "Incoterms":                    "incoterms",
    "Colheita própria":             "colheita_propria",
    "Custo estrada":                "custo_estrada",
    "Preço Unitário":               "preco_unitario",
    "Cod. Modalidade Pagamento":    "cod_modalidade_pagamento",
}

CAMPOS_DATA = ["inicio_validade", "fim_validade", "data_ipca"]
# Vazio continua vazio (None), nunca 0: pedido 0 não existe, e um zero viraria
# uma chave falsa ao cruzar com PedidoFilho.numero_pedido.
CAMPOS_INT = ["empresa", "numero_contrato", "item", "numero_pedido", "item_pedido",
              "fornecedor", "modalidade_bonus", "nr_rotacoes", "cod_modalidade_pagamento"]
CAMPOS_FLOAT = ["area_ha", "preco_bruto", "valor_pedido_bruto", "qtd_contrato",
                "qtd_pedido", "qtd_entregue", "saldo_pedido", "saldo_contrato"]
# Vazio é "não informado", diferente de zero (e vazio em todo arquivo do
# layout antigo).
CAMPOS_FLOAT_NULO = ["expectativa_min_mst_ha", "complemento", "qtd_faturada", "cadencia_mensal",
                     "valor_adiantado", "valor_compensado", "saldo_adiantamento", "mais_valia",
                     "preco_unitario"]
# Ordem e Centro são CÓDIGOS (vêm como 8000021.0 / 1001.0 do Excel): texto,
# sem o ".0" (ver _texto).
CAMPOS_TEXTO = ["safra", "status_contrato", "numero_jur", "nome_fornecedor",
                "fazenda_origem", "municipio", "material_codigo", "material_descricao",
                "unidade", "modalidade_pagamento",
                "projeto", "tipo_fornecedor", "centro", "matricula_fazenda", "regra_abatimento",
                "regiao", "elemento_pep", "cessao_onerosa", "garantias", "ordem", "incoterms",
                "colheita_propria", "custo_estrada"]

OBRIGATORIAS = {"Nº Contrato", "Status do Contrato", "N° Pedido", "Código Material",
                "Qtd. Contrato", "Quantidade Entregue"}


def _texto(v, limite):
    """Texto limpo e truncado no tamanho da coluna (ver fbl1n._texto)."""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    # Número em coluna de texto (Código Material 200003): sem isto viraria
    # "200003.0".
    if isinstance(v, float) and float(v).is_integer():
        v = int(v)
    return str(v).strip()[:limite]


def _normalizar(df):
    """Devolve (df_valido, avisos). Linha sem Nº Contrato é descartada: é a
    chave do relatório, sem ela a linha não pertence a contrato nenhum."""
    df = df.rename(columns={k: v for k, v in COL_MAP.items() if k in df.columns})
    df = df[[c for c in COL_MAP.values() if c in df.columns]].copy()

    avisos = []
    contrato = pd.to_numeric(df["numero_contrato"], errors="coerce")
    antes = len(df)
    df = df[contrato.notna()].copy()
    if len(df) < antes:
        avisos.append(f"{antes - len(df)} linha(s) ignorada(s) por virem sem Nº Contrato.")
    if df.empty:
        return df, avisos

    for col in CAMPOS_DATA:
        if col in df.columns:
            d = pd.to_datetime(df[col], errors="coerce")
            df[col] = d.dt.strftime("%Y-%m-%d").where(d.notna(), None)
        else:
            df[col] = None

    for col in CAMPOS_INT:
        if col in df.columns:
            # "Int64" nullable: o N° Pedido vem como float no Excel
            # (4.700015e+09), e sem isto ia para o banco como 4700015103.0.
            df[col] = pd.to_numeric(df[col], errors="coerce").round().astype("Int64")
        else:
            df[col] = pd.array([pd.NA] * len(df), dtype="Int64")

    for col in CAMPOS_FLOAT:
        df[col] = (pd.to_numeric(df[col], errors="coerce").fillna(0.0)
                   if col in df.columns else 0.0)
    for col in CAMPOS_FLOAT_NULO:
        df[col] = (pd.to_numeric(df[col], errors="coerce")
                   if col in df.columns else np.nan)

    limites = {f.name: f.max_length for f in Zmm172Item._meta.get_fields()
               if getattr(f, "max_length", None)}
    for col in CAMPOS_TEXTO:
        limite = limites.get(col, 200)
        df[col] = df[col].apply(lambda v: _texto(v, limite)) if col in df.columns else ""

    campos = [f.name for f in Zmm172Item._meta.get_fields()
              if f.name not in ("id", "importado_em")]
    return df[campos], avisos


def _to_python(v):
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.floating):
        return float(v)
    return v


@api_view(["POST"])
@parser_classes([MultiPartParser])
@em_segundo_plano("ZMM172", "importar")
@trava_operacao("import_zmm172")
def importar(request):
    arquivo = request.FILES.get("arquivo")
    if not arquivo:
        return Response({"detail": "Arquivo não enviado"}, status=400)

    t0 = time.time()
    nome = arquivo.name or "arquivo.xlsx"
    try:
        df_raw = pd.read_excel(io.BytesIO(arquivo.read()))
    except Exception as e:
        return Response({"detail": f"Erro ao ler arquivo: {e}"}, status=400)
    if df_raw.empty:
        return Response({"detail": "Arquivo vazio"}, status=400)

    # Sem estas não é um export da ZMM172 — recusa na porta, com o nome da
    # coluna, em vez de apagar a base e importar um arquivo errado pela metade.
    faltando = OBRIGATORIAS - set(df_raw.columns)
    if faltando:
        return Response({"detail": f"Colunas ausentes: {', '.join(sorted(faltando))}"},
                        status=400)

    df, avisos = _normalizar(df_raw)
    if df.empty:
        return Response({"detail": "Nenhuma linha válida encontrada (sem Nº Contrato)."},
                        status=400)

    objs = [Zmm172Item(**{k: _to_python(v) for k, v in row.items()})
            for row in df.to_dict("records")]
    with transaction.atomic(using=alias_escrita()):
        # Início: vale SEMPRE o mais antigo já visto do contrato. Quando o
        # contrato é aditivado, o SAP passa o "Início per.validade" para a data
        # do aditivo (4600000278: 20/03/2024 → 22/10/2026); sem isto a
        # substituição abaixo apagaria o início original, que é o que o
        # cadastro automático usa (core/services/zmm172_cadastro.py).
        anteriores = {nc: d.isoformat() for nc, d in
                      Zmm172Item.objects.exclude(inicio_validade=None).order_by()
                      .values("numero_contrato").annotate(m=Min("inicio_validade"))
                      .values_list("numero_contrato", "m")}
        mantidos = set()
        for o in objs:
            antigo = anteriores.get(o.numero_contrato)
            if antigo and (not o.inicio_validade or antigo < str(o.inicio_validade)):
                o.inicio_validade = antigo
                mantidos.add(o.numero_contrato)
        if mantidos:
            avisos.append(f"{len(mantidos)} contrato(s) mantiveram o início de validade mais "
                          "antigo da importação anterior (o SAP trouxe uma data posterior, "
                          "de aditivo).")
        # Fotografia da posição atual: substitui a base INTEIRA. Um contrato
        # encerrado ou um pedido que saiu do relatório não pode ficar para trás
        # de uma importação anterior.
        Zmm172Item.objects.all().delete()
        Zmm172Item.objects.bulk_create(objs, batch_size=500)

    # Layout de 18/11/2026: a ZMM172 traz a ordem de cada pedido — o pedido
    # cadastrado ainda sem ordem ganha a dela (ver
    # core/services/zmm172_cadastro.py). A importação já está gravada; uma
    # falha aqui só deixa o vínculo para a próxima vez.
    ordens = []
    try:
        from core.services.zmm172_cadastro import vincular_ordens_pela_zmm172
        ordens = vincular_ordens_pela_zmm172()["vinculadas"]
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Falha ao vincular ordens pela ZMM172")
    if ordens:
        avisos.append(f"{len(ordens)} pedido(s) sem ordem receberam a ordem da ZMM172.")

    duracao = round(time.time() - t0, 2)
    Zmm172ImportLog.objects.create(nome_arquivo=nome, total_lidas=len(df_raw),
                                   inseridas=len(objs), duracao_segundos=duracao)
    cache.clear()
    return Response({
        "total_lidas": len(df_raw),
        "inseridas":   len(objs),
        "ignoradas":   len(df_raw) - len(objs),
        "ordens_vinculadas": ordens,
        "avisos":      avisos,
        "duracao_segundos": duracao,
    })


@api_view(["GET"])
def historico(request):
    agg = Zmm172Item.objects.aggregate(
        total=Count("id"),
        contratos=Count("numero_contrato", distinct=True),
        ativos=Count("numero_contrato", distinct=True, filter=Q(status_contrato="Ativo")),
    )
    # Opções dos filtros saem do que JÁ está na base: oferecer valor que não
    # existe só gera filtro que não acha nada.
    def distintos(campo):
        return sorted(v for v in Zmm172Item.objects.order_by()
                      .values_list(campo, flat=True).distinct() if v)

    return Response({
        "total_registros":     agg["total"] or 0,
        "contratos":           agg["contratos"] or 0,
        "contratos_ativos":    agg["ativos"] or 0,
        "safras":              distintos("safra"),
        "status":              distintos("status_contrato"),
        "unidades":            distintos("unidade"),
        "ultimas_importacoes": list(Zmm172ImportLog.objects.all()[:10].values()),
    })


@api_view(["DELETE"])
@em_segundo_plano("ZMM172", "remover")
def limpar(request):
    """Remove toda a base ZMM172 (é uma fotografia: não há recorte por mês)."""
    total, _ = apagar_em_lotes(Zmm172Item.objects.all())
    cache.clear()
    return Response({"removidos": total})


def _filtrado(request):
    qs = Zmm172Item.objects.all()
    safra = (request.GET.get("safra") or "").strip()
    status = (request.GET.get("status") or "").strip()
    unidade = (request.GET.get("unidade") or "").strip()
    busca = (request.GET.get("busca") or "").strip()
    if safra:
        qs = qs.filter(safra=safra)
    if status:
        qs = qs.filter(status_contrato=status)
    if unidade:
        qs = qs.filter(unidade=unidade)
    if busca:
        qs = qs.filter(
            Q(numero_jur__icontains=busca) |
            Q(numero_contrato__icontains=busca) |
            Q(numero_pedido__icontains=busca) |
            Q(nome_fornecedor__icontains=busca) |
            Q(fornecedor__icontains=busca) |
            Q(fazenda_origem__icontains=busca) |
            Q(municipio__icontains=busca) |
            Q(material_codigo__icontains=busca) |
            Q(material_descricao__icontains=busca)
        )
    return qs


@api_view(["GET"])
def dados(request):
    """
    Linhas da ZMM172 paginadas. Parâmetros: safra, status, unidade, busca, limit
    (máx 2000), offset. Os totais saem POR UNIDADE: o relatório mistura M3, KG
    e TO, e um total único somaria tonelada com metro cúbico.
    """
    limit = min(int(request.GET.get("limit", 500)), 2000)
    offset = int(request.GET.get("offset", 0))
    qs = _filtrado(request)

    totais = list(
        qs.order_by().values("unidade").annotate(
            linhas=Count("id"),
            qtd_contrato=Sum("qtd_contrato"),
            qtd_pedido=Sum("qtd_pedido"),
            qtd_entregue=Sum("qtd_entregue"),
            saldo_pedido=Sum("saldo_pedido"),
            saldo_contrato=Sum("saldo_contrato"),
            valor_pedido_bruto=Sum("valor_pedido_bruto"),
        ).order_by("unidade"))
    for t in totais:
        for k, v in t.items():
            if isinstance(v, float):
                t[k] = round(v, 2)

    linhas = list(qs.order_by("numero_jur", "numero_contrato", "item", "numero_pedido",
                              "item_pedido").values()[offset: offset + limit])
    return Response({
        "total":  qs.count(),
        "offset": offset,
        "limit":  limit,
        "totais_por_unidade": totais,
        "linhas": linhas,
    })


# ── Cadastro a partir da ZMM172 (ver core/services/zmm172_cadastro.py) ───────

@api_view(["GET"])
def pendentes(request):
    """Pedidos e contratos da ZMM172 sem cadastro. ?historico=1 inclui
    encerrados/cancelados. `contratos`: os que a lista de pedidos não mostra
    (sem pedido ou com o pedido cadastrado em outro contrato)."""
    from core.services.zmm172_cadastro import contratos_pendentes, pedidos_pendentes
    incluir = request.GET.get("historico") in ("1", "true")
    return Response({"pedidos": pedidos_pendentes(incluir_historico=incluir),
                     "contratos": contratos_pendentes(incluir_historico=incluir)})


@api_view(["POST"])
@trava_operacao("cadastro_zmm172")
def cadastrar(request):
    """Body: {itens: [{numero_pedido, filial, modalidade_transporte}
                     | {numero_contrato, modalidade_transporte}]} — o segundo
    cria só o contrato (contrato da ZMM172 sem pedido)."""
    from core.services.zmm172_cadastro import cadastrar as _cadastrar
    itens = request.data.get("itens") or []
    if not itens:
        return Response({"detail": "Selecione ao menos um pedido."}, status=400)
    resultado = _cadastrar(itens)
    cache.clear()
    return Response(resultado)


@api_view(["POST"])
@trava_operacao("cadastro_zmm172")
def vincular_ordens(request):
    """Vincula a ordem de todo pedido cadastrado que ainda não tem: a da
    ZMM172 primeiro, a da KOB1 para quem continuar sem."""
    from core.services.zmm172_cadastro import (vincular_ordens_pela_kob1,
                                               vincular_ordens_pela_zmm172)
    da_zmm = vincular_ordens_pela_zmm172()
    resultado = vincular_ordens_pela_kob1()
    resultado["vinculadas"] = da_zmm["vinculadas"] + resultado["vinculadas"]
    resultado["ambiguas"] = da_zmm["ambiguas"] + resultado["ambiguas"]
    cache.clear()
    return Response(resultado)


@api_view(["GET"])
def divergencias(request):
    from core.services.zmm172_cadastro import divergencias as _divergencias
    return Response({"divergencias": _divergencias()})


@api_view(["POST"])
@trava_operacao("cadastro_zmm172")
def aplicar_divergencias(request):
    """Body: {itens: [{contrato_id, campo}]} — traz o valor da ZMM172."""
    from core.services.zmm172_cadastro import aplicar_divergencias as _aplicar
    itens = request.data.get("itens") or []
    if not itens:
        return Response({"detail": "Selecione ao menos uma divergência."}, status=400)
    resultado = _aplicar(itens)
    cache.clear()
    return Response(resultado)
