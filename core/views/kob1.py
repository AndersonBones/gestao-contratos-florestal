import io
import json
import logging
import time
import datetime
import pandas as pd
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from core.services.operacoes import apagar_em_lotes, em_segundo_plano
from django.core.cache import cache
from django.db import connections, transaction
from core.db_router import alias_escrita, alias_leitura
from django.db.models import F, Q, Sum

logger = logging.getLogger(__name__)

from core.models import Kob1Lancamento, Kob1ImportLog, ClasseCusto, OrdemProducao, MaterialConversao
from core.utils_lock import trava_operacao

COL_MAP = {
    "Divisão":               "divisao",
    "Ordem":                 "ordem",
    "Denominação":           "denom_objeto",
    "Denominação objeto":    "denom_objeto",
    "Denominação de objeto": "denom_objeto",
    "Classe de custo":       "classe_custo_id",
    "Valor/MR":              "valor",
    "Qtd.total entrada":     "quantidade",
    "Unid.medida lançada":   "unidade",
    "Documento de compras":  "documento_compras",
    "Item":                  "item_doc",
    "Data do documento":     "data_documento",
    "Data de lançamento":    "data_lancamento",
    "Período":               "periodo",
    "Exercício":             "exercicio",
    "Tipo de documento":     "tipo_documento",
    "Operação ref.":         "operacao_ref",
    "Nº doc.de referência":  "nr_doc_referencia",
}


# Campos NOT NULL no modelo que chegam do arquivo como número. Linha sem um
# deles não entra — e o motivo não é só o INSERT falhar:
#
#   divisao   identifica a FILIAL do lançamento e é o que desambigua qual
#             pedido é dono do custo (core/views/analises.py::dono)
#   ordem     é a ordem de produção, o outro lado dessa mesma amarração
#   periodo   \
#   exercicio / situam o lançamento no tempo; todo relatório filtra por eles
#
# Preencher com 0, como se faz com `item_doc`, "resolveria" o INSERT e criaria
# lançamento que nenhum relatório encontra: o custo sumiria das Análises sem
# ninguém perceber. A base não tem nenhuma linha com 0 nestes campos hoje — as
# divisões são exatamente as cinco filiais —, e inventar a primeira seria
# estragar o dado para fazer o import passar.
#
# Então a linha vai para os IGNORADOS, contada e avisada, exatamente como já
# acontece com classe de custo sem cadastro.
OBRIGATORIOS_NUM = ("divisao", "ordem", "periodo", "exercicio")

_ROTULO_COLUNA = {"divisao": "Divisão", "ordem": "Ordem",
                  "periodo": "Período", "exercicio": "Exercício"}


def _normalizar(df, classes_validas):
    # Renomear colunas: para cada target, usar apenas o primeiro match de source
    seen = set()
    rename = {}
    for src, tgt in COL_MAP.items():
        if src in df.columns and tgt not in seen:
            rename[src] = tgt
            seen.add(tgt)
    df = df.rename(columns=rename)
    df = df[[c for c in dict.fromkeys(COL_MAP.values()) if c in df.columns]].copy()

    for col in ["data_documento", "data_lancamento"]:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce").dt.strftime("%Y-%m-%d")

    # Zero aqui e' legitimo, ao contrario dos campos de OBRIGATORIOS_NUM: valor
    # e quantidade sao GRANDEZAS, e "nao informado" e' zero mesmo. O modelo ja'
    # declara `default=0` para quantidade — mas default de Django nao vira
    # DEFAULT no schema SQLite, e o INSERT aqui e' SQL cru, entao a coluna
    # precisa existir no DataFrame mesmo quando o arquivo nao a traz.
    for col in ["valor", "quantidade"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
        else:
            df[col] = 0.0

    for col in ["divisao", "ordem", "classe_custo_id", "documento_compras", "item_doc", "periodo", "exercicio"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # item_doc nunca pode ser NULL — usa 0 como sentinela para "sem item"
    if "item_doc" in df.columns:
        df["item_doc"] = df["item_doc"].fillna(0).astype(int)
    else:
        df["item_doc"] = 0

    # nr_doc_referencia vem como float no Excel SAP (ex: 5003101579.0).
    # Converte para string inteira limpa: "5003101579" (sem ".0").
    if "nr_doc_referencia" not in df.columns:
        df["nr_doc_referencia"] = ""
    else:
        ser = pd.to_numeric(df["nr_doc_referencia"], errors="coerce")
        df["nr_doc_referencia"] = ser.apply(
            lambda v: str(int(v)) if pd.notna(v) and v != 0 else ""
        )
    df = df[df["nr_doc_referencia"] != ""]

    # Separar entradas com classe cadastrada das sem cadastro
    mask_classe = df["classe_custo_id"].apply(
        lambda c: not pd.isna(c) and int(c) in classes_validas)

    # E as que vieram sem algum campo obrigatório (ver OBRIGATORIOS_NUM).
    mask_num = pd.Series(True, index=df.index)
    sem_campo = {}
    for col in OBRIGATORIOS_NUM:
        vazio = df[col].isna() if col in df.columns else pd.Series(True, index=df.index)
        quantas = int(vazio.sum())
        if quantas:
            sem_campo[col] = quantas
        mask_num &= ~vazio

    mask = mask_classe & mask_num
    df_ignorado = df[~mask]
    df_valido   = df[mask].copy()

    # Contado sobre `~mask_classe`, e não sobre `df_ignorado`: senão as linhas
    # barradas por campo faltando entrariam na conta de "sem classe" e nas
    # classes listadas — que são válidas.
    classes_nao_mapeadas = set(
        int(c) for c in df[~mask_classe]["classe_custo_id"].dropna().unique()
    ) - classes_validas

    avisos = []
    if classes_nao_mapeadas:
        avisos.append(
            f"{int((~mask_classe).sum())} registros sem classe cadastrada — "
            "cadastre as classes em Contas Contábeis para incluí-los: "
            + ", ".join(str(c) for c in sorted(classes_nao_mapeadas))
        )
    if sem_campo:
        avisos.append(
            f"{int((~mask_num).sum())} registros ignorados por virem sem campo "
            "obrigatório (sem ele o lançamento não teria filial nem período, e "
            "não apareceria em relatório nenhum): "
            + ", ".join(f"{_ROTULO_COLUNA[c]} em {n}"
                        for c, n in sorted(sem_campo.items()))
        )

    # Depois do recorte não há mais NaN: grava inteiro limpo em vez de float
    # (1001.0), que é o que o pandas devolve quando a coluna teve algum vazio.
    for col in OBRIGATORIOS_NUM:
        if col in df_valido.columns:
            df_valido[col] = df_valido[col].astype("int64")

    return df_valido, df_ignorado, avisos


def _gravar_periodos(df):
    """
    Grava os lançamentos TROCANDO, em cada (exercício, período) do arquivo, as
    ordens que vieram nele: apaga o que já existe delas e insere tudo de novo.
    Devolve (inseridos, periodos).

    Era um upsert por chave composta (nr_doc_referencia, item_doc, ordem,
    classe_custo, valor, periodo, exercicio) com INSERT OR REPLACE. Trocou em
    15/10/2026 porque o KOB1 emite lançamentos de rateio no fechamento do mês
    — SF/BKPFF, contrapartida "COFINS a recuperar", sem quantidade e sem
    documento de compras — que são IDÊNTICOS nas 28 colunas do export: mesmo
    documento, item=0, mesma ordem, mesma classe, mesmo valor. Num arquivo real
    eram 805 linhas em 18 chaves (511 num grupo só), e o REPLACE guardava uma
    de cada, perdendo R$ 34.147,26 em setembro/2026.

    Não existe chave natural que os separe: testados Documento de compras, Data
    de lançamento e Qtd. total entrada, isolados e combinados — todos dão o
    mesmo colapso. Por isso a troca por período, que é o que a FBL1N já
    faz (ver core/views/fbl1n.py) e que mantém a
    reimportação idempotente: o mês é substituído, nunca somado em cima.

    Desde 26/10/2026 a troca é por (mês, ORDEM), não pelo mês inteiro: o
    arquivo é a verdade das ordens que traz, naqueles meses. As demais ordens
    do mês ficam como estavam (ver o comentário no DELETE abaixo).
    `importar()` continua devolvendo os meses tocados.

    Desde 21/11/2026 a troca grava só a DIFERENÇA (core/services/
    importacao_diff.py): as linhas gravadas dessas (mês, ordem) são casadas
    uma a uma com as do arquivo (todas as colunas); só a sobra é apagada ou
    inserida. Mesmo resultado da troca, mas um arquivo reimportado igual não
    grava nada — e a cópia local das outras máquinas sincroniza por linha em
    vez de copiar o banco inteiro. Devolve também {"novas", "removidas",
    "iguais"}.
    """
    if df.empty:
        return 0, [], {"novas": 0, "removidas": 0, "iguais": 0}

    periodos = sorted(set(zip(
        df["exercicio"].astype("int64").tolist(),
        df["periodo"].astype("int64").tolist(),
    )))

    colunas  = list(df.columns)
    cols_str = ", ".join(colunas)
    phs_vals = ", ".join(["%s"] * len(colunas))
    sql = (
        f"INSERT INTO core_kob1lancamento "
        f"(importado_em, {cols_str}) "
        f"VALUES (datetime('now'), {phs_vals})"
    )

    # Converter para lista de listas vetorizado (muito mais rápido que iterrows)
    import numpy as np
    def _conv(v):
        if v is None: return None
        try:
            if pd.isna(v): return None
        except (TypeError, ValueError):
            pass
        if isinstance(v, (np.integer,)): return int(v)
        if isinstance(v, (np.floating,)): return None if np.isnan(v) else float(v)
        return v

    registros = [[_conv(v) for v in row] for row in df[colunas].values.tolist()]

    # Em cada mês, troca só as ORDENS que vieram no arquivo (mudou em
    # 26/10/2026). Trocar o mês inteiro fazia um export parcial — uma ordem
    # só, para corrigir aquela ordem — apagar o realizado de todas as outras:
    # foram quatro perdas em dois dias (no pior caso o KOB1 caiu de 241 para 2
    # ordens em jan/2025–out/2026). Os lançamentos de rateio idênticos que
    # motivaram a troca por período têm ordem, então continuam entrando todos e
    # a reimportação continua idempotente. Com um export completo o resultado
    # é o mesmo de antes; a diferença é que uma ordem que SUMIU de um export
    # completo não é mais apagada sozinha — para isso existe "Remover por
    # ordem" na tela.
    ordens_por_periodo = (
        df.assign(_ex=df["exercicio"].astype("int64"), _pe=df["periodo"].astype("int64"),
                  _or=df["ordem"].astype("int64"))
          .groupby(["_ex", "_pe"])["_or"].apply(lambda s: sorted(set(s.tolist())))
    )

    from core.services.importacao_diff import apagar_ids, diferenca, ler_existentes
    batch = 500
    alias = alias_escrita()
    existentes = []
    for (exercicio, periodo), ordens in ordens_por_periodo.items():
        for i in range(0, len(ordens), batch):
            lote = ordens[i:i + batch]
            existentes += ler_existentes(
                alias, "core_kob1lancamento", colunas,
                f"exercicio = %s AND periodo = %s AND ordem IN ({', '.join(['%s'] * len(lote))})",
                [int(exercicio), int(periodo), *[int(o) for o in lote]])
    apagar, novos, iguais = diferenca(existentes, registros)
    apagar_ids(alias, "core_kob1lancamento", apagar)
    with connections[alias].cursor() as cur:
        for i in range(0, len(novos), batch):
            cur.executemany(sql, novos[i:i + batch])

    detalhe = {"novas": len(novos), "removidas": len(apagar), "iguais": iguais}
    return len(registros), [f"{a}/{p:02d}" for a, p in periodos], detalhe


@api_view(["POST"])
@parser_classes([MultiPartParser])
@em_segundo_plano("KOB1", "importar")
@trava_operacao("import_kob1")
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

    obrig = {"Nº doc.de referência", "Divisão", "Ordem", "Classe de custo",
             "Valor/MR", "Período", "Exercício"}
    faltando = obrig - set(df_raw.columns)
    if faltando:
        return Response({"detail": f"Colunas ausentes: {', '.join(faltando)}"}, status=400)

    classes_validas = set(ClasseCusto.objects.values_list("codigo", flat=True))
    df_valido, df_ignorado, avisos = _normalizar(df_raw, classes_validas)

    with transaction.atomic(using=alias_escrita()):
        inseridos, periodos, detalhe = _gravar_periodos(df_valido)

    duracao = round(time.time() - t0, 2)
    Kob1ImportLog.objects.create(
        nome_arquivo=nome,
        total_lidas=len(df_raw),
        inseridas=inseridos,
        periodos=", ".join(periodos),
        # Zero desde 15/10/2026: o período é substituído, não atualizado linha
        # a linha. O campo fica para os logs antigos continuarem legíveis.
        atualizadas=0,
        ignoradas=len(df_ignorado),
        avisos=json.dumps(avisos, ensure_ascii=False) if avisos else None,
        duracao_segundos=duracao,
    )

    # Pedido cadastrado ainda sem ordem ganha a ordem que os lançamentos dele
    # mostram (em vez de alguém consultar a ME23N) — ver
    # core/services/zmm172_cadastro.py. A importação já está gravada; uma falha
    # aqui só deixa o vínculo para a próxima vez.
    try:
        from core.services.zmm172_cadastro import vincular_ordens_pela_kob1
        ordens = vincular_ordens_pela_kob1()
    except Exception:
        logger.exception("Falha ao vincular ordens pela KOB1")
        ordens = None

    # Sem isso, a agregação cacheada (grade de Projeção de Compra e
    # "Recalcular") pode ficar até CACHE_TTL_SEGUNDOS desatualizada em
    # relação a este import — ver core/views/projecoes.py::_realizado_bulk.
    cache.clear()

    return Response({
        "ordens_vinculadas": ordens,
        "total_lidas": len(df_raw),
        "inseridas": inseridos,
        "atualizadas": 0,
        # Quais meses este arquivo SUBSTITUIU — o import troca o período
        # inteiro, então vale dizer na cara qual foi trocado.
        "periodos": periodos,
        # Quanto do arquivo era novo, quanto saiu e quanto já estava igual
        # (só novas + removidas foram gravadas — ver _gravar_periodos).
        **detalhe,
        "ignoradas": len(df_ignorado),
        "avisos": avisos,
        "duracao_segundos": duracao,
    })


@api_view(["GET"])
def historico(request):
    from django.db.models import Count, Max, Min
    stats = Kob1Lancamento.objects.aggregate(
        total=Count("id"),
        ultimo=Max("importado_em"),   # fallback: base de antes dos logs
        ex_min=Min("exercicio"),
        ex_max=Max("exercicio"),
    )
    logs = Kob1ImportLog.objects.all()[:10]
    return Response({
        "total_registros":  stats["total"] or 0,
        # Do log, não das linhas: desde 21/11/2026 a linha igual não é
        # regravada, então o importado_em dela é o da última MUDANÇA.
        "ultimo_import":    (logs[0].importado_em if logs else None) or stats["ultimo"],
        "exercicio_min":    stats["ex_min"],
        "exercicio_max":    stats["ex_max"],
        "imports_recentes": [
            {
                "id":               l.id,
                "nome_arquivo":     l.nome_arquivo,
                "total_lidas":      l.total_lidas,
                "inseridas":        l.inseridas,
                "atualizadas":      l.atualizadas,
                # Meses que aquele arquivo substituiu. Vazio nos logs
                # anteriores a 15/10/2026, quando o import ainda era upsert.
                "periodos":         l.periodos or "",
                "ignoradas":        l.ignoradas,
                "avisos":           json.loads(l.avisos) if l.avisos else [],
                "duracao_segundos": l.duracao_segundos,
                "importado_em":     l.importado_em.isoformat() if l.importado_em else None,
            }
            for l in logs
        ],
    })


def _ordens_do_request(request):
    """`?ordens=8000901,8000903` (vírgula, espaço, ponto e vírgula ou quebra de
    linha) -> (lista de int, lista do que não é número). None quando o
    parâmetro não veio."""
    bruto = request.GET.get("ordens")
    if bruto is None:
        return None, []
    partes = [p for p in bruto.replace(";", ",").replace("\n", ",").replace(" ", ",").split(",") if p.strip()]
    ordens, invalidas = [], []
    for p in partes:
        (ordens if p.strip().isdigit() else invalidas).append(p.strip())
    return sorted({int(o) for o in ordens}), invalidas


@api_view(["GET"])
def previa_ordens(request):
    """O que "Remover por ordem" apagaria: por ordem, quantos lançamentos, de
    qual a qual mês, o valor somado e quais contratos usam a ordem.

    Os contratos vêm junto porque uma ordem SAP pode ser compartilhada (a
    8000026 serve ao 4600000611 e ao 4600000669): apagá-la tira o realizado de
    TODOS os contratos dela, não só do que motivou a remoção.
    """
    from django.db.models import Count, Max, Min
    ordens, invalidas = _ordens_do_request(request)
    if not ordens:
        return Response({"detail": "Informe ao menos uma ordem numérica.", "invalidas": invalidas}, status=400)

    por_ordem = {
        r["ordem"]: r for r in Kob1Lancamento.objects.filter(ordem__in=ordens)
        .values("ordem").annotate(n=Count("id"), valor=Sum("valor"),
                                  de=Min(F("exercicio") * 100 + F("periodo")),
                                  ate=Max(F("exercicio") * 100 + F("periodo")))
    }
    contratos = {}
    for numero, contrato, filial in (OrdemProducao.objects
            .filter(numero_ordem__in=[str(o) for o in ordens])
            .values_list("numero_ordem", "pedido_filho__contrato__numero_contrato", "pedido_filho__filial")
            .distinct()):
        try:
            contratos.setdefault(int(str(numero).strip()), set()).add((contrato, filial))
        except ValueError:
            continue

    def _mes(v):
        return f"{v % 100:02d}/{v // 100}" if v else None

    itens = []
    for o in ordens:
        r = por_ordem.get(o, {})
        cs = sorted(contratos.get(o, ()))
        itens.append({
            "ordem":      o,
            "lancamentos": r.get("n", 0),
            "valor":      round(r.get("valor") or 0, 2),
            "de":         _mes(r.get("de")),
            "ate":        _mes(r.get("ate")),
            "contratos":  [{"contrato": c, "filial": f} for c, f in cs],
            "compartilhada": len({c for c, _f in cs}) > 1,
        })
    return Response({
        "ordens":    itens,
        "total":     sum(i["lancamentos"] for i in itens),
        "invalidas": invalidas,
    })


@api_view(["DELETE"])
@em_segundo_plano("KOB1", "remover")
def limpar(request):
    """Remove lançamentos KOB1 do banco. Filtros opcionais, combináveis:
    ?exercicio=YYYY&periodo=MM&ordens=8000901,8000903"""
    exercicio = request.GET.get("exercicio")
    periodo   = request.GET.get("periodo")
    ordens, _invalidas = _ordens_do_request(request)
    # `ordens` presente mas sem nenhum número válido NÃO pode cair no "apaga
    # tudo" de quando não há filtro: quem mandou o parâmetro queria recortar.
    if ordens is not None and not ordens:
        return Response({"detail": "Informe ao menos uma ordem numérica."}, status=400)
    qs = Kob1Lancamento.objects.all()
    if exercicio:
        qs = qs.filter(exercicio=int(exercicio))
    if periodo:
        qs = qs.filter(periodo=int(periodo))
    if ordens:
        qs = qs.filter(ordem__in=ordens)
    total, _ = apagar_em_lotes(qs)
    cache.clear()  # ver comentário em importar() — mesma janela de staleness
    return Response({
        "removidos": total,
        "exercicio": exercicio or "todos",
        "periodo":   periodo   or "todos",
        "ordens":    ordens or "todas",
    })


@api_view(["GET"])
def classes_nao_mapeadas(request):
    """
    Agrupa códigos de classe de custo que apareceram nos logs de importação KOB1
    mas ainda não estão cadastrados em ClasseCusto.
    """
    import json as _json, re as _re
    classes_cadastradas = set(ClasseCusto.objects.values_list("codigo", flat=True))

    # Extrair todos os códigos mencionados nos avisos de importação
    codigos_encontrados = set()
    for log in Kob1ImportLog.objects.exclude(avisos=None).values_list("avisos", flat=True):
        try:
            avisos = _json.loads(log)
        except Exception:
            avisos = [log]
        for aviso in (avisos if isinstance(avisos, list) else [avisos]):
            # Procura padrões de números de classe (5-9 dígitos)
            for m in _re.findall(r'\b\d{5,9}\b', str(aviso)):
                codigos_encontrados.add(int(m))

    nao_cadastradas = sorted(codigos_encontrados - classes_cadastradas)
    return Response({
        "total":   len(nao_cadastradas),
        "classes": [{"codigo": c} for c in nao_cadastradas],
    })


@api_view(["GET"])
def ordens_nao_cadastradas(request):
    """Ordens presentes no KOB1 que não têm contrato cadastrado.

    Filtros opcionais de período, mesmos nomes do resto do módulo
    (`limpar`, `dados`): ?exercicio=YYYY&periodo=MM.

    Com filtro, a pergunta que a análise responde muda de "quais ordens do
    KOB1 inteiro não têm cadastro" para "quais ordens COM LANÇAMENTO NESTE
    PERÍODO não têm cadastro" — e as colunas (lançamentos, valor total,
    exercícios) passam a contar só as linhas do período, senão a lista
    mostraria uma ordem do período com o valor histórico dela toda.
    """
    from core.models import OrdemProducao

    # Conjunto de ordens já cadastradas, calculado uma vez em Python — evita a
    # subconsulta correlacionada CAST(TRIM(...)) por linha de KOB1 (impedia
    # qualquer índice de ser usado). Ambas as tabelas são pequenas hoje (185
    # ordens distintas em KOB1, 287 em OrdemProducao), mas o padrão evita a
    # armadilha se crescerem.
    cadastradas = set()
    for numero in OrdemProducao.objects.values_list("numero_ordem", flat=True):
        n = (numero or "").strip()
        if n.lstrip("-").isdigit():
            cadastradas.add(int(n))

    exercicio = request.GET.get("exercicio")
    periodo   = request.GET.get("periodo")
    onde, params = [], []
    if exercicio:
        onde.append("kl.exercicio = %s")
        params.append(int(exercicio))
    if periodo:
        onde.append("kl.periodo = %s")
        params.append(int(periodo))
    where_sql = ("WHERE " + " AND ".join(onde)) if onde else ""

    sql = f"""
        SELECT
            kl.ordem,
            MAX(kl.denom_objeto) AS descricao,
            COUNT(*)             AS lancamentos,
            SUM(kl.valor)        AS valor_total,
            MIN(kl.exercicio)    AS exercicio_min,
            MAX(kl.exercicio)    AS exercicio_max
        FROM core_kob1lancamento kl
        {where_sql}
        GROUP BY kl.ordem
    """
    with connections[alias_leitura()].cursor() as cur:
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall() if r[0] not in cadastradas]
    rows.sort(key=lambda r: abs(r["valor_total"] or 0), reverse=True)
    return Response({
        "total_ordens": len(rows),
        "ordens": rows,
        "exercicio": int(exercicio) if exercicio else None,
        "periodo":   int(periodo) if periodo else None,
    })


@api_view(["GET"])
def valores_negativos(request):
    """Lançamentos com valor negativo agrupados por ordem e elemento de custo."""
    sql = """
        SELECT
            kl.ordem,
            MAX(kl.denom_objeto)   AS descricao_ordem,
            cc.elemento_custo,
            kl.exercicio,
            kl.periodo,
            SUM(kl.valor)          AS valor_total,
            COUNT(*)               AS lancamentos
        FROM core_kob1lancamento kl
        JOIN core_classecusto cc ON kl.classe_custo_id = cc.codigo
        WHERE kl.valor < 0
        GROUP BY kl.ordem, cc.elemento_custo, kl.exercicio, kl.periodo
        ORDER BY SUM(kl.valor) ASC
    """
    with connections[alias_leitura()].cursor() as cur:
        cur.execute(sql)
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    return Response({
        "total_registros": len(rows),
        "valor_total":     round(sum(r["valor_total"] for r in rows), 2),
        "registros":       rows,
    })


MESES_PT = ["Jan","Fev","Mar","Abr","Mai","Jun","Jul","Ago","Set","Out","Nov","Dez"]


@api_view(["GET"])
def dados(request):
    """
    Lançamentos KOB1 paginados com colunas calculadas via joins.
    Parâmetros: exercicio, periodo, busca, limit (max 2000), offset
    """
    exercicio = request.GET.get("exercicio")
    periodo   = request.GET.get("periodo")
    busca     = request.GET.get("busca", "").strip()
    limit     = min(int(request.GET.get("limit", 500)), 2000)
    offset    = int(request.GET.get("offset", 0))

    qs = Kob1Lancamento.objects.all()
    if exercicio: qs = qs.filter(exercicio=int(exercicio))
    if periodo:   qs = qs.filter(periodo=int(periodo))
    if busca:
        qs = qs.filter(
            Q(denom_objeto__icontains=busca) |
            Q(ordem__icontains=busca)
        )

    # Totais sobre todos os registros filtrados (eficiente via SQL)
    agg = qs.aggregate(valor_total=Sum("valor"), qtd_total=Sum("quantidade"))
    total = qs.count()

    # Página atual
    lancamentos = list(
        qs.order_by("exercicio", "periodo", "ordem")
          .values()[offset : offset + limit]
    )

    # ── Lookup maps ──────────────────────────────────────────────────────────
    cc_map  = {cc.codigo: cc for cc in ClasseCusto.objects.all()}
    mat_map = {m.codigo: m   for m in MaterialConversao.objects.all()}

    ordens_set = {
        str(int(l["ordem"])) for l in lancamentos
        if l.get("ordem") is not None
    }

    op_qs = (
        OrdemProducao.objects
        .filter(numero_ordem__in=ordens_set)
        .select_related("pedido_filho__contrato__fornecedor")
    )
    ordem_info = {}
    for op in op_qs:
        nr = op.numero_ordem
        if nr not in ordem_info:
            c = op.pedido_filho.contrato
            ordem_info[nr] = {
                "fornecedor":       c.fornecedor.nome,
                "modalidade_frete": c.modalidade_transporte or "",
                "material_codigo":  c.material_codigo or "",
            }

    # ── Montar registros ─────────────────────────────────────────────────────
    vol_eq_pagina = 0.0
    result = []
    for l in lancamentos:
        cc  = cc_map.get(l.get("classe_custo_id"))
        nr  = str(int(l["ordem"])) if l.get("ordem") is not None else ""
        info = ordem_info.get(nr, {})
        mat  = mat_map.get(info.get("material_codigo", ""))

        mes_nome = ""
        dl = l.get("data_lancamento")
        if dl:
            try:
                mes_nome = MESES_PT[datetime.datetime.strptime(str(dl), "%Y-%m-%d").month - 1]
            except Exception:
                pass

        qtd    = float(l.get("quantidade") or 0)
        fator  = mat.fator_conversao if mat else 1.0
        vol_eq = round(qtd * fator, 4)
        vol_eq_pagina += vol_eq

        result.append({
            # Colunas base
            "divisao":            l.get("divisao"),
            "ordem":              l.get("ordem"),
            "denom_objeto":       l.get("denom_objeto", ""),
            "classe_custo":       l.get("classe_custo_id"),
            "denom_classe_custo": cc.descricao       if cc  else "",
            "valor":              round(float(l.get("valor") or 0), 2),
            "texto_breve_mat":    mat.descricao       if mat else "",
            "quantidade":         qtd,
            "documento_compras":  l.get("documento_compras"),
            "data_documento":     l.get("data_documento", ""),
            "data_lancamento":    l.get("data_lancamento", ""),
            # Colunas calculadas
            "fornecedor":         info.get("fornecedor", ""),
            "modalidade_frete":   info.get("modalidade_frete", ""),
            "elemento_custo":     cc.elemento_custo   if cc  else "",
            "mes_lancamento":     mes_nome,
            "descricao_material": mat.label            if mat else "",
            "grupo_material":     mat.grupo             if mat else "",
            "vol_eq_euc":         vol_eq,
        })

    return Response({
        "total":   total,
        "offset":  offset,
        "limit":   limit,
        "registros": result,
        "totais": {
            "valor":      round(float(agg["valor_total"] or 0), 2),
            "volume":     round(float(agg["qtd_total"]   or 0), 3),
            "vol_eq_euc": round(vol_eq_pagina, 3),
        },
    })
