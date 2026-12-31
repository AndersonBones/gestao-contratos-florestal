import io
import time
import numpy as np
import pandas as pd
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from core.services.operacoes import apagar_em_lotes, em_segundo_plano
from django.core.cache import cache
from django.db import transaction
from core.db_router import alias_escrita
from datetime import date
from django.db.models import Q, Sum, Count, Max, Min

from core.models import Fbl1nLancamento, Fbl1nImportLog
from core.services import contatos as svc_contatos
from core.utils_lock import trava_operacao

# Relatório SAP FBL1N (partidas de fornecedor) — nomes de coluna EXATOS do
# export Excel, lidos da planilha de referência (media/FBL1N.xlsx, 38 colunas).
# Acentuação importa: o SAP exporta "Divisão", "Atribuição", "Nº documento"
# com os acentos, e uma chave sem acento simplesmente não casa.
COL_MAP = {
    "Símb.prtds.em aberto/comp":     "simbolo_partida",
    "Conta":                         "conta",
    "Nome":                          "nome",
    "Empresa":                       "empresa",
    "Divisão":                       "divisao",
    "Banco da empresa":              "banco_empresa",
    "Bloqueio pgto.":                "bloqueio_pgto",
    "Receb.pagto.":                  "receb_pagto",
    "Condições de pagamento":        "condicoes_pagamento",
    "FrmPgto":                       "forma_pagamento",
    "Data do documento":             "data_documento",
    "Data de lançamento":            "data_lancamento",
    "Data de pagamento":             "data_pagamento",
    "Vencimento líquido":            "vencimento_liquido",
    "Referência":                    "referencia",
    "Documento de compras":          "documento_compras",
    "Atribuição":                    "atribuicao",
    "Taxa câmbio efetiva":           "taxa_cambio",
    "Referência à fatura":           "referencia_fatura",
    "Nº documento":                  "numero_documento",
    "Doc.compensação":               "doc_compensacao",
    "Tipo de documento":             "tipo_documento",
    "Cód.Razão Especial":            "cod_razao_especial",
    "Símbolo de vencimento líquido": "simbolo_vencimento",
    "Mont.base desconto":            "montante_base_desconto",
    "Mont.moeda doc.":               "montante_moeda_doc",
    "Moeda do documento":            "moeda_documento",
    "Montante em moeda interna":     "montante",
    "Moeda interna":                 "moeda_interna",
    "Texto":                         "texto",
    "Nome do usuário":               "usuario",
    "Ordem":                         "ordem",
    "Montante base de IRF":          "montante_base_irf",
    "Montante IRF":                  "montante_irf",
    "Data de entrada":               "data_entrada",
    "Elemento PEP":                  "elemento_pep",
    "Denom. Material":               "denom_material",
    "Data de compensação":           "data_compensacao",
}

CAMPOS_DATA = [
    "data_documento", "data_lancamento", "data_pagamento",
    "vencimento_liquido", "data_entrada", "data_compensacao",
]
# BigIntegerField: vazio continua vazio (None), nunca vira 0 — documento 0 não
# existe, e um zero aqui viraria uma chave falsa na hora de cruzar com o KOB1.
CAMPOS_INT = [
    "numero_documento", "doc_compensacao", "documento_compras", "ordem",
    "empresa", "divisao",
]
CAMPOS_FLOAT = [
    "montante", "montante_moeda_doc", "montante_base_desconto",
    "montante_base_irf", "montante_irf", "taxa_cambio",
]
CAMPOS_TEXTO = [
    "nome", "tipo_documento", "referencia", "referencia_fatura", "atribuicao",
    "texto", "usuario", "denom_material", "elemento_pep", "banco_empresa",
    "bloqueio_pgto", "condicoes_pagamento", "forma_pagamento", "receb_pagto",
    "moeda_documento", "moeda_interna", "simbolo_partida", "cod_razao_especial",
    "simbolo_vencimento",
]


def _texto(v, limite):
    """
    Texto limpo e TRUNCADO no tamanho da coluna.

    O corte é o que impede o import inteiro de morrer por causa de uma linha:
    o SQLite não valida max_length, mas o Postgres de um dia valida, e o
    `Texto` do FBL1N é livre — vem "Lançto.de pagamento <razão social longa>".
    Perder o fim de um texto descritivo é melhor que perder o lançamento.
    """
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    # Número que veio para coluna de texto (Referência vem como 4152, int):
    # sem isso viraria "4152.0".
    if isinstance(v, float) and float(v).is_integer():
        v = int(v)
    return str(v).strip()[:limite]


def _normalizar(df):
    """
    Devolve (df_valido, avisos).

    Linha sem Data de lançamento é descartada: é dela que saem `exercicio` e
    `periodo`, que são NOT NULL e são por onde todo filtro da tela passa. Sem
    ela o lançamento existiria sem pertencer a mês nenhum — invisível em
    qualquer consulta, mas somando no total. Mesma decisão do KOB1 (ver
    core/views/kob1.py::OBRIGATORIOS_NUM).
    """
    seen = set()
    rename = {}
    for src, tgt in COL_MAP.items():
        if src in df.columns and tgt not in seen:
            rename[src] = tgt
            seen.add(tgt)
    df = df.rename(columns=rename)
    df = df[[c for c in dict.fromkeys(COL_MAP.values()) if c in df.columns]].copy()

    for col in CAMPOS_DATA:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")
        else:
            df[col] = pd.NaT

    avisos = []
    antes = len(df)
    df = df[df["data_lancamento"].notna()].copy()
    if len(df) < antes:
        avisos.append(
            f"{antes - len(df)} linha(s) ignorada(s) por virem sem Data de "
            "lançamento — é ela que define o exercício/período do lançamento."
        )
    if df.empty:
        return df, avisos

    # Exercício/período da data CONTÁBIL. Não é a data de documento nem a de
    # vencimento: é o lançamento que define a que mês a partida pertence.
    df["exercicio"] = df["data_lancamento"].dt.year.astype("int64")
    df["periodo"]   = df["data_lancamento"].dt.month.astype("int64")

    # Partida em aberto é a que não foi compensada — é a definição do próprio
    # FBL1N, e bate com a planilha de referência (1.015 linhas sem Doc. e sem
    # Data de compensação, exatamente as mesmas).
    df["em_aberto"] = df["data_compensacao"].isna()

    for col in CAMPOS_DATA:
        df[col] = df[col].dt.strftime("%Y-%m-%d").where(df[col].notna(), None)

    for col in CAMPOS_INT:
        if col in df.columns:
            # "Int64" (nullable, com I maiúsculo), e não `.apply(int ou None)`:
            # applying sobre coluna numérica faz o pandas RE-INFERIR float —
            # o número do documento voltava como 2000754200.0. O SQLite
            # converte sozinho por afinidade de coluna e esconde o problema,
            # mas é float indo para BigIntegerField.
            df[col] = pd.to_numeric(df[col], errors="coerce").round().astype("Int64")
        else:
            df[col] = pd.array([pd.NA] * len(df), dtype="Int64")

    for col in CAMPOS_FLOAT:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
        else:
            df[col] = 0.0

    limites = {f.name: f.max_length
               for f in Fbl1nLancamento._meta.get_fields()
               if getattr(f, "max_length", None)}
    for col in CAMPOS_TEXTO:
        limite = limites.get(col, 200)
        if col in df.columns:
            df[col] = df[col].apply(lambda v: _texto(v, limite))
        else:
            df[col] = ""

    # `conta` é NOT NULL e é o fornecedor: sem ela a linha não identifica ninguém.
    conta = pd.to_numeric(df["conta"], errors="coerce") if "conta" in df.columns \
        else pd.Series(dtype=float, index=df.index)
    antes = len(df)
    df = df[conta.notna()].copy()
    if len(df) < antes:
        avisos.append(f"{antes - len(df)} linha(s) ignorada(s) por virem sem Conta.")
    if df.empty:
        return df, avisos
    df["conta"] = conta.loc[df.index].astype("int64")

    campos = [f.name for f in Fbl1nLancamento._meta.get_fields()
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
    if isinstance(v, np.bool_):
        return bool(v)
    return v


@api_view(["POST"])
@parser_classes([MultiPartParser])
@em_segundo_plano("FBL1N", "importar")
@trava_operacao("import_fbl1n")
def importar(request):
    arquivo = request.FILES.get("arquivo")
    if not arquivo:
        return Response({"detail": "Arquivo não enviado"}, status=400)

    t0   = time.time()
    nome = arquivo.name or "arquivo.xlsx"

    try:
        df_raw = pd.read_excel(io.BytesIO(arquivo.read()))
    except Exception as e:
        return Response({"detail": f"Erro ao ler arquivo: {e}"}, status=400)

    if df_raw.empty:
        return Response({"detail": "Arquivo vazio"}, status=400)

    # As cinco que sustentam a tela: fornecedor, valor, data contábil e os dois
    # documentos. Sem uma delas não é um export de FBL1N — melhor recusar na
    # porta, com o nome da coluna, que importar um arquivo errado pela metade.
    obrig = {"Conta", "Nº documento", "Data de lançamento",
             "Montante em moeda interna", "Tipo de documento"}
    faltando = obrig - set(df_raw.columns)
    if faltando:
        return Response(
            {"detail": f"Colunas ausentes: {', '.join(sorted(faltando))}"}, status=400)

    df, avisos = _normalizar(df_raw)
    if df.empty:
        return Response({"detail": "Nenhuma linha válida encontrada "
                                   "(sem Conta/Data de lançamento preenchidos)."},
                        status=400)

    periodos = sorted(set(zip(df["exercicio"].tolist(), df["periodo"].tolist())))
    registros = [{k: _to_python(v) for k, v in row.items()}
                 for row in df.to_dict("records")]

    from core.services.importacao_diff import apagar_ids, diferenca, ler_existentes
    with transaction.atomic(using=alias_escrita()):
        # Troca o PERÍODO inteiro, não faz upsert linha a linha. O FBL1N não
        # tem chave natural estável por linha: o mesmo `Nº documento` aparece
        # em várias partidas, e uma partida muda de estado (abre → compensa)
        # entre dois exports do mesmo mês. Substituir o período é o que faz a
        # reimportação do mês refletir a compensação que aconteceu depois.
        # Desde 21/11/2026 a troca grava só a diferença (ver
        # core/services/importacao_diff.py): a partida que não mudou fica
        # como estava, e as outras máquinas sincronizam por linha.
        alias = alias_escrita()
        campos = list(df.columns)
        colunas = [Fbl1nLancamento._meta.get_field(c).column for c in campos]
        existentes = []
        for exercicio, periodo in periodos:
            existentes += ler_existentes(alias, Fbl1nLancamento._meta.db_table, colunas,
                                         "exercicio = %s AND periodo = %s", [int(exercicio), int(periodo)])
        objs = [Fbl1nLancamento(**row) for row in registros]
        apagar, novos, iguais = diferenca(existentes, [[row[c] for c in campos] for row in registros], objs)
        apagar_ids(alias, Fbl1nLancamento._meta.db_table, apagar)
        Fbl1nLancamento.objects.using(alias).bulk_create(novos, batch_size=500)

    duracao = round(time.time() - t0, 2)
    Fbl1nImportLog.objects.create(
        nome_arquivo=nome,
        total_lidas=len(df_raw),
        inseridas=len(objs),
        periodos=", ".join(f"{a}/{p:02d}" for a, p in periodos),
        duracao_segundos=duracao,
    )
    cache.clear()
    # A nota de bônus só vale estando na ZCP015 E na FBL1N: a fatura que acabou
    # de chegar pode liberar a sugestão nos fechamentos de bonificação
    # aguardando NF (ver core/services/fechamento_bonificacao.py). Falhar aqui
    # não pode derrubar a importação, que já foi gravada.
    try:
        from core.services.fechamento_bonificacao import sugerir_notas
        sugerir_notas()
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Falha ao sugerir notas de bonificação")

    return Response({
        "total_lidas": len(df_raw),
        "inseridas":   len(objs),
        "ignoradas":   len(df_raw) - len(objs),
        "periodos":    [f"{a}/{p:02d}" for a, p in periodos],
        # Só novas + removidas foram gravadas; as iguais ficaram como estavam.
        "novas": len(novos), "removidas": len(apagar), "iguais": iguais,
        "avisos":      avisos,
        "duracao_segundos": duracao,
    })


@api_view(["GET"])
def historico(request):
    logs = list(Fbl1nImportLog.objects.all()[:10].values())
    periodos = list(
        Fbl1nLancamento.objects.values_list("exercicio", "periodo")
        .distinct().order_by("exercicio", "periodo")
    )
    # `qtd_aberto`, e não `em_aberto`: um alias com o mesmo nome do CAMPO faz o
    # Django resolver o `filter=Q(em_aberto=True)` do agregado seguinte contra o
    # alias, e a query morre com "'em_aberto' is an aggregate".
    agg = Fbl1nLancamento.objects.aggregate(
        total=Count("id"),
        qtd_aberto=Count("id", filter=Q(em_aberto=True)),
        valor_aberto=Sum("montante", filter=Q(em_aberto=True)),
    )
    return Response({
        "total_registros":      agg["total"] or 0,
        "partidas_em_aberto":   agg["qtd_aberto"] or 0,
        "valor_em_aberto":      round(agg["valor_aberto"] or 0.0, 2),
        "periodos_cadastrados": [f"{a}/{p:02d}" for a, p in periodos],
        "ultimas_importacoes":  logs,
    })


@api_view(["DELETE"])
@em_segundo_plano("FBL1N", "remover")
def limpar(request):
    """Remove lançamentos FBL1N. Filtros opcionais: ?exercicio=YYYY&periodo=MM"""
    exercicio = request.GET.get("exercicio")
    periodo   = request.GET.get("periodo")
    qs = Fbl1nLancamento.objects.all()
    if exercicio:
        qs = qs.filter(exercicio=int(exercicio))
    if periodo:
        qs = qs.filter(periodo=int(periodo))
    total, _ = apagar_em_lotes(qs)
    cache.clear()
    return Response({
        "removidos": total,
        "exercicio": exercicio or "todos",
        "periodo":   periodo or "todos",
    })


@api_view(["GET"])
def dados(request):
    """
    Lançamentos FBL1N paginados. Parâmetros: exercicio, periodo, situacao
    (ABERTO/COMPENSADO), divisao, busca, limit (máx 2000), offset.
    """
    exercicio = request.GET.get("exercicio")
    periodo   = request.GET.get("periodo")
    situacao  = (request.GET.get("situacao") or "").upper()
    divisao   = request.GET.get("divisao")
    busca     = (request.GET.get("busca") or "").strip()
    limit     = min(int(request.GET.get("limit", 500)), 2000)
    offset    = int(request.GET.get("offset", 0))

    qs = Fbl1nLancamento.objects.all()
    if exercicio: qs = qs.filter(exercicio=int(exercicio))
    if periodo:   qs = qs.filter(periodo=int(periodo))
    if divisao:   qs = qs.filter(divisao=int(divisao))
    # Só os dois valores conhecidos filtram: querystring adulterada não pode
    # virar lista vazia silenciosa (mesma regra do `tem_bonus` em Gestão de
    # Contratos).
    if situacao in ("ABERTO", "COMPENSADO"):
        qs = qs.filter(em_aberto=(situacao == "ABERTO"))
    if busca:
        qs = qs.filter(
            Q(nome__icontains=busca) |
            Q(texto__icontains=busca) |
            Q(referencia__icontains=busca) |
            Q(atribuicao__icontains=busca) |
            Q(denom_material__icontains=busca) |
            Q(numero_documento__icontains=busca) |
            Q(documento_compras__icontains=busca)
        )

    agg = qs.aggregate(
        valor_total=Sum("montante"),
        valor_aberto=Sum("montante", filter=Q(em_aberto=True)),
        irf_total=Sum("montante_irf"),
    )
    total = qs.count()

    lancamentos = list(
        qs.order_by("-data_lancamento", "numero_documento")
          .values()[offset: offset + limit]
    )

    return Response({
        "total":        total,
        "offset":       offset,
        "limit":        limit,
        "valor_total":  round(agg["valor_total"] or 0.0, 2),
        "valor_aberto": round(agg["valor_aberto"] or 0.0, 2),
        "irf_total":    round(agg["irf_total"] or 0.0, 2),
        "lancamentos":  lancamentos,
    })


# ── Relatório Financeiro (aba de Gestão de Contratos) ────────────────────────
#
# Agrupa as partidas do FBL1N por FORNECEDOR. A chave é `conta`, que é o BP do
# cadastro: dos 63 fornecedores distintos no FBL1N, 53 casam com um
# `Fornecedor.bp` (os demais são credores que não são de biomassa, ou que ainda
# não foram cadastrados) — por isso o nome exibido cai para o `nome` do próprio
# FBL1N quando não há cadastro, em vez de a linha sumir.
#
# O QUE É NOTA: tudo menos os documentos de PAGAMENTO (ZP/KZ), que são o outro
# lado da compensação — ver core/services/relatorio_financeiro.py, que define
# a regra e o status (PAGO / A PAGAR / VENCIDO) usados aqui, no relatório e no
# e-mail. Os três estados são exclusivos, então os cards somam o total.
#
# SINAL: no FBL1N o crédito ao fornecedor vem NEGATIVO; a tela, o relatório e
# os cards mostram o valor do ponto de vista do fornecedor (nota positiva).

def _q_status(hoje):
    from core.services.relatorio_financeiro import TIPOS_PAGAMENTO
    nota    = ~Q(tipo_documento__in=TIPOS_PAGAMENTO)
    pago    = nota & Q(em_aberto=False)
    vencido = nota & Q(em_aberto=True, vencimento_liquido__lt=hoje)
    a_pagar = nota & Q(em_aberto=True) & (Q(vencimento_liquido__gte=hoje)
                                          | Q(vencimento_liquido__isnull=True))
    return nota, pago, a_pagar, vencido


def _fin_filtrado(request):
    """Queryset do Financeiro com os filtros da barra aplicados."""
    qs = Fbl1nLancamento.objects.all()
    exercicio = request.GET.get("exercicio")
    periodo   = request.GET.get("periodo")
    situacao  = (request.GET.get("situacao") or "").upper()
    conta     = request.GET.get("conta")
    busca     = (request.GET.get("busca") or "").strip()

    if exercicio: qs = qs.filter(exercicio=int(exercicio))
    if periodo:   qs = qs.filter(periodo=int(periodo))
    if conta:     qs = qs.filter(conta=int(conta))
    # Mesmos estados da lista e dos cards (ver _q_status), para nunca
    # discordarem.
    _nota, pago, a_pagar, vencido = _q_status(date.today())
    if situacao in ("PAGO", "A_PAGAR", "VENCIDO"):
        qs = qs.filter({"PAGO": pago, "A_PAGAR": a_pagar, "VENCIDO": vencido}[situacao])
    if busca:
        qs = qs.filter(
            Q(nome__icontains=busca) | Q(referencia__icontains=busca) |
            Q(texto__icontains=busca) | Q(numero_documento__icontains=busca) |
            Q(documento_compras__icontains=busca) |
            Q(denom_material__icontains=busca)
        )
    return qs


def _fin_agregados(hoje):
    """Anotações comuns aos totais e às linhas por fornecedor."""
    nota, pago, a_pagar, vencido = _q_status(hoje)
    return dict(
        qtd_notas=Count("id", filter=nota),
        qtd_pago=Count("id", filter=pago),
        qtd_a_pagar=Count("id", filter=a_pagar),
        qtd_vencido=Count("id", filter=vencido),
        # Sinal invertido em _fin_valores (ver SINAL no topo do bloco).
        v_pago=Sum("montante", filter=pago),
        v_a_pagar=Sum("montante", filter=a_pagar),
        v_vencido=Sum("montante", filter=vencido),
        proximo_venc=Min("vencimento_liquido", filter=a_pagar),
    )


def _fin_valores(d):
    for k in ("v_pago", "v_a_pagar", "v_vencido"):
        d[k] = round(-(d[k] or 0.0), 2) + 0.0     # + 0.0: sem "-0,00"
    return d


@api_view(["GET"])
def financeiro(request):
    """
    Um fornecedor por linha, com os totais do filtro. A tela expande cada um
    sob demanda (ver `financeiro_notas`) — mesmo desenho das outras abas de
    Gestão de Contratos, pelo mesmo motivo: a lista inteira de partidas de
    todos os fornecedores não cabe numa resposta só.
    """
    from core.models import Fornecedor

    qs = _fin_filtrado(request)
    hoje = date.today()
    tot = _fin_valores(qs.aggregate(**_fin_agregados(hoje)))
    linhas = list(
        qs.values("conta")
          .annotate(nome=Max("nome"), **_fin_agregados(hoje))
          .filter(qtd_notas__gt=0)
          .order_by("nome")
    )

    # Nome do CADASTRO quando existe: é como o fornecedor aparece no resto do
    # app, e o do FBL1N vem truncado em 34 caracteres pelo export do SAP.
    cadastro = {f.bp: f for f in Fornecedor.objects.exclude(bp="")}
    for l in linhas:
        f = cadastro.get(str(l["conta"]))
        l["fornecedor_id"] = f.id if f else None
        l["nome_cadastro"] = f.nome if f else ""
        l["nome_exibido"]  = l["nome_cadastro"] or l["nome"]
        l["sem_cadastro"]  = f is None
        l["tem_email"]     = bool(f and svc_contatos.emails_do_fornecedor(f))
        _fin_valores(l)

    return Response({
        "fornecedores": linhas,
        "totais": {
            "qtd_fornecedores": len(linhas),
            **{k: tot[k] or 0 for k in ("qtd_notas", "qtd_pago", "qtd_a_pagar",
                                        "qtd_vencido")},
            **{k: tot[k] for k in ("v_pago", "v_a_pagar", "v_vencido")},
        },
    })


def partidas_do_fornecedor(fornecedor, periodo, data_inicio=None, data_fim=None):
    """
    Partidas FBL1N de UM fornecedor no período do relatório de Faturamento —
    o anexo opcional do e-mail de conferência mensal (ver
    core/views/relatorio_fornecedor.py::_montar_anexos).

    O casamento é `conta` = `Fornecedor.bp`, o mesmo da aba Financeiro. BP
    vazio ou não numérico não casa com nada: devolve queryset vazio em vez de
    levantar, e a prévia desabilita a opção com o motivo escrito.

    `periodo` é o dict do relatório (`exercicio`, `periodo` com um ou vários
    meses). O recorte é pela data de LANÇAMENTO — a mesma de `exercicio`/
    `periodo` no import —, então o anexo traz o que foi contabilizado no mês
    de referência, aberto ou já compensado.

    `data_inicio`/`data_fim` (date): o PERÍODO DE CORTE escolhido no envio,
    quando o relatório financeiro não deve seguir o mês do faturamento.
    Informado qualquer um dos dois, ele manda e `periodo` é ignorado.
    """
    from core.views.romaneios import meses_de_texto

    bp = str(fornecedor.bp or "").strip()
    if not bp.isdigit():
        return Fbl1nLancamento.objects.none()
    qs = Fbl1nLancamento.objects.filter(conta=int(bp))
    if data_inicio or data_fim:
        if data_inicio:
            qs = qs.filter(data_lancamento__gte=data_inicio)
        if data_fim:
            qs = qs.filter(data_lancamento__lte=data_fim)
        return qs.order_by("data_lancamento", "referencia", "numero_documento")
    if periodo.get("exercicio"):
        qs = qs.filter(exercicio=int(periodo["exercicio"]))
    meses = meses_de_texto(periodo.get("periodo"))
    if meses:
        qs = qs.filter(periodo__in=meses)
    return qs.order_by("data_lancamento", "referencia", "numero_documento")


def _relatorio_financeiro(request, conta):
    """
    O relatório de UM fornecedor no recorte da barra — a MESMA estrutura
    alimenta a lista expandida, a prévia, o PDF e o e-mail.

    O POST do e-mail manda os filtros na query string, como os GETs: assim o
    recorte sai de `_fin_filtrado` nas duas rotas.
    """
    from core.models import Fornecedor
    from core.services.relatorio_financeiro import montar_relatorio_financeiro
    from core.services.relatorio_render import _rotulo_periodo

    qs = _fin_filtrado(request).filter(conta=int(conta))
    fornecedor = Fornecedor.objects.filter(bp=str(conta)).first()
    nome = (fornecedor.nome if fornecedor
            else (qs.values_list("nome", flat=True).first() or f"BP {conta}"))
    periodo = {k: request.GET.get(k) for k in ("exercicio", "periodo")}
    rel = montar_relatorio_financeiro(conta, qs, nome, _rotulo_periodo(periodo))
    return rel, fornecedor


@api_view(["GET"])
def financeiro_notas(request, conta):
    """As notas de UM fornecedor, no mesmo recorte da barra."""
    rel, _f = _relatorio_financeiro(request, conta)
    hoje = rel.posicao_em
    notas = [{
        "status": n.status,
        "referencia": n.nota_fiscal,
        "documento_compras": n.documento_compras,
        "denom_material": n.material,
        "data_lancamento": n.data_lancamento,
        "vencimento_liquido": n.vencimento,
        "data_pagamento": n.data_pagamento,
        "valor": n.valor,
        "texto": n.texto,
        "dias_vencida": (hoje - n.vencimento).days if n.status == "VENCIDO" else 0,
    } for n in reversed(rel.notas)][:2000]     # mais recente primeiro na tela
    return Response({"conta": int(conta), "notas": notas})


# ── Envio do Relatório Financeiro ────────────────────────────────────────────
# Mesmo rito dos outros relatórios a fornecedor: prévia no modal, rascunho no
# Outlook com o PDF anexo e a cópia interna no Cc. Quem envia é a pessoa.

MENSAGENS_FINANCEIRO = {
    "posicao": {
        "rotulo": "Posição financeira das notas",
        "texto": (
            "Prezados,\n\n"
            "Segue em anexo o relatório financeiro das notas fiscais de "
            "{fornecedor} referente a {periodo}, com a posição em {data}.\n\n"
            "Pago: R$ {pago}\nA pagar: R$ {a_pagar}\nVencido: R$ {vencido}\n\n"
            "Em caso de divergência, por favor nos informe.\n\n"
            "Atenciosamente,"
        ),
    },
    "nenhuma": {"rotulo": "Sem mensagem (escrever no Outlook)", "texto": ""},
}


def texto_email_financeiro(rel, modelo="posicao"):
    from core.services.relatorio_render import _data, _num
    m = MENSAGENS_FINANCEIRO.get(modelo) or MENSAGENS_FINANCEIRO["nenhuma"]
    if not m["texto"]:
        return ""

    def fmt(v):
        return _num(v) if v else "0,00"

    return m["texto"].format(
        fornecedor=rel.fornecedor_nome, periodo=rel.periodo_rotulo,
        data=_data(rel.posicao_em), pago=fmt(rel.pago),
        a_pagar=fmt(rel.a_pagar), vencido=fmt(rel.vencido))


def _filiais_financeiro(rel):
    """
    "FS Sorriso" / "FS Lucas do Rio Verde / FS Sorriso" — pela divisão das
    notas, como no assunto dos outros relatórios (ver _filiais_fs).
    """
    from core.models import Filial
    codigos = sorted({str(n.divisao) for n in rel.notas if n.divisao})
    nomes = dict(Filial.objects.filter(codigo__in=codigos)
                               .values_list("codigo", "nome"))
    return " / ".join(f"FS {nomes.get(c, c)}" for c in codigos)


def _assunto_e_anexos_financeiro(rel):
    """Num lugar só, para a prévia mostrar exatamente o que o envio gera."""
    from core.views.relatorio_fornecedor import _parte_arquivo_com_underscore
    assunto = "Relatório Financeiro - " + " - ".join(filter(None, [
        rel.periodo_rotulo, _filiais_financeiro(rel), rel.fornecedor_nome]))
    base = "_".join(filter(None, [
        _parte_arquivo_com_underscore(rel.fornecedor_nome) or "FORNECEDOR",
        "FINANCEIRO",
        _parte_arquivo_com_underscore(rel.periodo_rotulo.replace("/", "_"))]))
    return assunto, [f"{base}.pdf"]


@api_view(["GET"])
def financeiro_previa(request, conta):
    """Alimenta o modal: destinatários, assunto, anexos, corpo e o relatório."""
    from core.services.relatorio_financeiro import montar_html_financeiro
    from core.views.relatorio_fornecedor import COPIA_INTERNA

    rel, fornecedor = _relatorio_financeiro(request, conta)
    assunto, anexos = _assunto_e_anexos_financeiro(rel)
    return Response({
        "conta": int(conta),
        "fornecedor": {"id": fornecedor.id if fornecedor else None,
                       "nome": rel.fornecedor_nome},
        "emails": svc_contatos.emails_do_fornecedor(fornecedor) if fornecedor else [],
        "copia": list(COPIA_INTERNA),
        "periodo_rotulo": rel.periodo_rotulo,
        "qtd_notas": len(rel.notas),
        "pago": rel.pago, "a_pagar": rel.a_pagar, "vencido": rel.vencido,
        "assunto": assunto,
        "anexos": anexos,
        # Texto pronto, gerado pela mesma função do envio.
        "modelos_mensagem": [
            {"id": k, "rotulo": v["rotulo"], "texto": texto_email_financeiro(rel, k)}
            for k, v in MENSAGENS_FINANCEIRO.items()],
        "html": montar_html_financeiro(rel),
    })


def _anexos_financeiro(rel):
    from core.services.relatorio_financeiro import montar_pdf_financeiro
    assunto, nomes = _assunto_e_anexos_financeiro(rel)
    return assunto, [(nomes[0], montar_pdf_financeiro(rel), "application", "pdf")]


@api_view(["GET"])
def financeiro_exportar(request, conta):
    """PDF do relatório financeiro — o mesmo que o e-mail anexa."""
    from django.http import HttpResponse
    rel, _f = _relatorio_financeiro(request, conta)
    if not rel.notas:
        return Response({"detail": "Nenhuma nota fiscal no filtro selecionado."},
                        status=400)
    _assunto, anexos = _anexos_financeiro(rel)
    nome, dados, _t, _s = anexos[0]
    resp = HttpResponse(dados, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{nome}"'
    return resp


@api_view(["POST"])
def financeiro_email(request, conta):
    """
    Monta o PDF e abre o rascunho no Outlook. NÃO envia: quem clica em
    Enviar é a pessoa, depois de revisar.
    """
    from core.services import envio_outlook
    from core.views.relatorio_fornecedor import COPIA_INTERNA

    destinatarios = [e for e in (request.data.get("emails") or []) if e]
    if not destinatarios:
        return Response({"detail": "Informe ao menos um e-mail."}, status=400)
    rel, _f = _relatorio_financeiro(request, conta)
    if not rel.notas:
        return Response({"detail": "Nenhuma nota fiscal no filtro selecionado."},
                        status=400)

    assunto, anexos = _anexos_financeiro(rel)
    corpo = texto_email_financeiro(rel, request.data.get("mensagem") or "nenhuma")
    try:
        caminho = envio_outlook.abrir_rascunho(
            destinatarios, assunto, anexos=anexos, rotulo=rel.fornecedor_nome,
            corpo_texto=corpo, copia=COPIA_INTERNA)
    except OSError:
        pasta = envio_outlook.salvar_anexos(anexos, rotulo=rel.fornecedor_nome)
        return Response({"status": "salvo", "caminho": pasta,
                         "detail": "Não foi possível abrir seu cliente de e-mail. "
                                   f"Arquivos salvos em {pasta}"})
    return Response({"status": "rascunho", "caminho": caminho,
                     "destinatarios": destinatarios})
