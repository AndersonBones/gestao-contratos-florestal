"""
Medição Clientes — o volume medido pelos clientes externos em cada nota da FS
Florestal (core/models.py::MedicaoCliente), cruzado com a ZSD033N
(core/services/medicao_clientes.py).

A planilha "Medição Clientes" é mantida à mão com todo o histórico, então
cada importação SUBSTITUI a base. As colunas de chave que a planilha calcula
(nota_fiscal_id, centro_id, Centro — XLOOKUP numa ZSD033N externa) são
ignoradas: o cruzamento é feito aqui.
"""
import io
import time
import unicodedata
from datetime import date

import pandas as pd
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from core.services.operacoes import apagar_em_lotes, em_segundo_plano
from core.db_router import alias_escrita
from core.models import MedicaoCliente, MedicaoClienteImportLog
from core.services.medicao_clientes import cruzar, normalizar_bp, normalizar_nota, resumo
from core.utils_lock import trava_operacao


def _norm(nome):
    sem_acento = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.lower().split())


# coluna da planilha (normalizada, ver _norm) -> campo do MedicaoCliente
COL_MAP = {
    "cliente":                     "cliente",
    "bp [cliente]":                "bp_cliente",
    "localidade":                  "localidade",
    "dt. pesagem inicial":         "data_pesagem",
    "nota fiscal [fs florestal]":  "nota_fiscal",
    "nota fiscal [terceiro]":      "nota_fiscal_terceiro",
    "um":                          "unidade",
    "bp [transportadora]":         "bp_transportadora",
    "transportadora":              "transportadora",
    "qtde. entregue":              "quantidade",
    "umidade":                     "umidade",
}
# "UM" não é obrigatória nem usada: a unidade é a do material de venda da
# nota (ver core/services/medicao_clientes.py) e a coluna sai da planilha.
OBRIGATORIAS = {"bp [cliente]", "nota fiscal [fs florestal]", "qtde. entregue"}


def _texto(v, limite=200):
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()[:limite]


def _numero(v):
    try:
        if v is None or pd.isna(v) or str(v).strip() == "":
            return None
        return float(str(v).replace(",", ".")) if isinstance(v, str) else float(v)
    except (TypeError, ValueError):
        return None


def _data(v):
    d = pd.to_datetime(v, errors="coerce", dayfirst=True)
    return d.date() if pd.notna(d) else None


@api_view(["POST"])
@parser_classes([MultiPartParser])
@em_segundo_plano("Medição Clientes", "importar")
@trava_operacao("import_medicao_clientes")
def importar(request):
    arquivo = request.FILES.get("arquivo")
    if not arquivo:
        return Response({"detail": "Arquivo não enviado"}, status=400)
    t0 = time.time()
    nome = arquivo.name or "arquivo.xlsx"
    try:
        # dtype=object: nº de nota e BP são códigos, não números.
        df = pd.read_excel(io.BytesIO(arquivo.read()), dtype=object)
    except Exception as e:
        return Response({"detail": f"Erro ao ler arquivo: {e}"}, status=400)
    if df.empty:
        return Response({"detail": "Arquivo vazio"}, status=400)
    df.columns = [_norm(c) for c in df.columns]
    faltando = OBRIGATORIAS - set(df.columns)
    if faltando:
        return Response({"detail": "Não parece a planilha de Medição Clientes — colunas ausentes: "
                                   + ", ".join(sorted(faltando))}, status=400)

    objs, ignoradas = [], 0
    for i, row in enumerate(df.to_dict("records"), start=2):
        v = {campo: row.get(col) for col, campo in COL_MAP.items()}
        bp, nota = normalizar_bp(_texto(v["bp_cliente"])), normalizar_nota(_texto(v["nota_fiscal"]))
        if not bp or not nota:
            ignoradas += 1
            continue
        objs.append(MedicaoCliente(
            linha_planilha=i, cliente=_texto(v["cliente"]), bp_cliente=bp,
            localidade=_texto(v["localidade"], 100), data_pesagem=_data(v["data_pesagem"]),
            nota_fiscal=nota, nota_fiscal_terceiro=_texto(v["nota_fiscal_terceiro"], 30),
            unidade=_texto(v["unidade"], 5).upper(), bp_transportadora=_texto(v["bp_transportadora"], 20),
            transportadora=_texto(v["transportadora"]), quantidade=_numero(v["quantidade"]),
            umidade=_numero(v["umidade"]),
        ))
    if not objs:
        return Response({"detail": "Nenhuma linha com BP do cliente e nº da nota."}, status=400)

    # A planilha é a base inteira: o resultado é o da troca da tabela, mas só a
    # diferença é gravada (core/services/importacao_diff.py, 21/11/2026) —
    # reimportar a planilha com umas linhas novas no fim grava só essas, e as
    # outras máquinas sincronizam por linha em vez de copiar o banco inteiro.
    # linha_planilha entra na comparação: desempata nota duplicada.
    from core.services.importacao_diff import apagar_ids, diferenca, ler_existentes
    campos = [f.name for f in MedicaoCliente._meta.concrete_fields if f.name not in ("id", "importado_em")]
    colunas = [MedicaoCliente._meta.get_field(c).column for c in campos]
    with transaction.atomic(using=alias_escrita()):
        alias = alias_escrita()
        existentes = ler_existentes(alias, MedicaoCliente._meta.db_table, colunas, "1 = 1", [])
        apagar, novos, iguais = diferenca(existentes, [[getattr(o, c) for c in campos] for o in objs], objs)
        apagar_ids(alias, MedicaoCliente._meta.db_table, apagar)
        MedicaoCliente.objects.using(alias).bulk_create(novos, batch_size=500)

    duracao = round(time.time() - t0, 2)
    MedicaoClienteImportLog.objects.create(nome_arquivo=nome, total_lidas=len(df), inseridas=len(objs),
                                           ignoradas=ignoradas, duracao_segundos=duracao)
    cache.clear()
    avisos = [f"{ignoradas} linha(s) sem BP do cliente ou nº da nota — ignorada(s)."] if ignoradas else []
    return Response({"total_lidas": len(df), "inseridas": len(objs), "ignoradas": ignoradas,
                     "novas": len(novos), "removidas": len(apagar), "iguais": iguais,
                     "avisos": avisos, "duracao_segundos": duracao})


@api_view(["GET"])
def historico(request):
    qs = MedicaoCliente.objects.all()
    clientes = (qs.order_by().values_list("bp_cliente", "cliente").distinct())
    nomes = {}
    for bp, nome in clientes:
        nomes.setdefault(bp, nome)
    datas = [d for d in qs.order_by("data_pesagem").values_list("data_pesagem", flat=True) if d]
    return Response({
        "total_registros": qs.count(),
        "primeira_pesagem": datas[0] if datas else None,
        "ultima_pesagem": datas[-1] if datas else None,
        "clientes": sorted([{"bp": bp, "nome": n} for bp, n in nomes.items()], key=lambda c: c["nome"] or ""),
        "ultimas_importacoes": list(MedicaoClienteImportLog.objects.all()[:10].values()),
    })


@api_view(["DELETE"])
@em_segundo_plano("Medição Clientes", "remover")
def limpar(request):
    total, _ = apagar_em_lotes(MedicaoCliente.objects.all())
    cache.clear()
    return Response({"removidos": total})


_FILTRO_SITUACAO = {"casada", "ambigua", "fora_periodo", "nao_encontrada"}
_FILTRO_ALERTA = {"sem_medicao", "divergente"}


@api_view(["GET"])
def dados(request):
    """
    Medições cruzadas com a ZSD033N + resumo do filtro. Parâmetros: cliente
    (BP), data_inicio/data_fim (pesagem), busca (nota, cliente, transportadora,
    localidade), situacao (casada, ambigua, fora_periodo, nao_encontrada) ou
    alerta (sem_medicao, divergente), limit (máx 2000),
    offset. As linhas duplicadas não vêm (só a contagem, no resumo).
    """
    g = lambda k: (request.GET.get(k) or "").strip()
    qs = MedicaoCliente.objects.all()
    if g("cliente"):
        qs = qs.filter(bp_cliente=normalizar_bp(g("cliente")))
    if g("data_inicio"):
        qs = qs.filter(data_pesagem__gte=g("data_inicio"))
    if g("data_fim"):
        qs = qs.filter(data_pesagem__lte=g("data_fim"))
    if g("busca"):
        b = g("busca")
        qs = qs.filter(Q(nota_fiscal__icontains=normalizar_nota(b) or b) | Q(cliente__icontains=b)
                       | Q(transportadora__icontains=b) | Q(localidade__icontains=b)
                       | Q(nota_fiscal_terceiro__icontains=b))

    linhas = cruzar(list(qs.order_by("-data_pesagem", "bp_cliente", "nota_fiscal").values()))
    r = resumo(linhas)   # resumo do filtro, antes do recorte por situação/alerta
    # Duplicadas (mesma nota da ZSD033N em mais de uma linha) saem da lista.
    linhas = [l for l in linhas if not l["duplicada"]]
    if g("situacao") in _FILTRO_SITUACAO:
        linhas = [l for l in linhas if l["situacao"] == g("situacao")]
    if g("alerta") in _FILTRO_ALERTA:
        linhas = [l for l in linhas if l[g("alerta")]]

    limit = min(int(request.GET.get("limit", 500)), 2000)
    offset = int(request.GET.get("offset", 0))
    return Response({"resumo": r, "total": len(linhas), "offset": offset, "limit": limit,
                     "linhas": linhas[offset: offset + limit]})
