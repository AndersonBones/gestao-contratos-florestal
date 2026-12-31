"""
Base de romaneios do SGF (sistema de gestão florestal) — a informação de
TALHÃO de cada carga, que o SAP não tem. Ver core/models.py::SgfRomaneio.

O export do SGF ("export_<usuário>_<data>.xlsx", uma aba) traz 64 colunas;
ficam as que descrevem a carga. As que vieram sempre vazias ou constantes no
primeiro export (Licença, Ordem Transporte, Observação, Carga Manual,
Equip.Carga/Descarga, Cálculo Logmeter...) ficam de fora.
"""
import io
import re
import time
import unicodedata
from datetime import datetime
from html.parser import HTMLParser

import pandas as pd
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Max, Min, Q, Sum
from django.utils import timezone
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from core.services.operacoes import apagar_em_lotes, em_segundo_plano
from core.db_router import alias_escrita
from core.models import SgfImportLog, SgfRomaneio, ZSD033NLancamento
from core.utils_lock import trava_operacao


def _norm(nome):
    """Nome de coluna sem acento, minúsculo e com espaços simples: o export do
    SGF já veio com o acento estragado em outras ferramentas, e casar o nome
    exato quebraria por um "ã"."""
    sem_acento = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.lower().split())


# coluna do SGF (normalizada, ver _norm) -> campo do SgfRomaneio. "Projeto"
# aparece duas vezes no export (código e nome); o pandas chama a segunda de
# "Projeto.1".
COL_MAP = {
    "id":                      "id_sgf",
    "num cem":                 "num_cem",
    "serie":                   "serie",
    "aprovacao":               "aprovacao",
    "extra 01":                "romaneio_sap",
    "nota fiscal":             "nota_fiscal",
    "unidade gestao":          "unidade_gestao",
    "regiao":                  "regiao",
    "projeto":                 "projeto_codigo",
    "projeto.1":               "projeto",
    "talhao/patio":            "talhao",
    "quadra pilha":            "quadra_pilha",
    "data emissao":            "data_emissao",
    "inicio carga":            "inicio_carga",
    "fim carga":               "fim_carga",
    "data chegada balanca":    "chegada_balanca",
    "data saida balanca":      "saida_balanca",
    "inicio descarga":         "inicio_descarga",
    "fim descarga":            "fim_descarga",
    "data vencimento":         "data_vencimento",
    "registro":                "registro",
    "localidade":              "localidade",
    "distancia":               "distancia",
    "distancia chao":          "distancia_chao",
    "distancia asfalto":       "distancia_asfalto",
    "empresa":                 "transportadora",
    "fornecedor":              "fornecedor",
    "fornecedor carregamento": "fornecedor_carregamento",
    "tipo conjunto":           "tipo_conjunto",
    "cavalo mecanico":         "cavalo_mecanico",
    "implementos":             "implementos",
    "peso bruto":              "peso_bruto",
    "tara":                    "tara",
    "peso liquido":            "peso_liquido",
    "volume":                  "volume",
    "volume pivotex":          "volume_pivotex",
    "produto origem":          "produto_origem",
    "produto destino":         "produto_destino",
    "local destino":           "local_destino",
    "patio destino":           "patio_destino",
    "criado por":              "criado_por",
    "modificado por":          "modificado_por",
    "ultima atualizacao":      "ultima_atualizacao",
}

CAMPOS_DATAHORA = ["data_emissao", "inicio_carga", "fim_carga", "chegada_balanca",
                   "saida_balanca", "inicio_descarga", "fim_descarga", "ultima_atualizacao"]
CAMPOS_DATA = ["data_vencimento", "registro"]
CAMPOS_FLOAT = ["distancia", "distancia_chao", "distancia_asfalto", "peso_bruto", "tara",
                "peso_liquido", "volume", "volume_pivotex"]
# Números que são CÓDIGOS: sem isto o romaneio SAP 1000881755 viraria
# "1000881755.0" (o Excel o guarda como número).
CAMPOS_CODIGO = ["romaneio_sap", "nota_fiscal"]

# Sem estas não é um export de romaneios do SGF.
OBRIGATORIAS = {"id", "num cem", "talhao/patio", "data emissao", "volume"}


def _texto(v, limite):
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(v, float) and float(v).is_integer():
        v = int(v)
    return str(v).strip()[:limite]


# ── Export do SGF em HTML ("Exportar dados para Excel" baixa um .xls que é
# uma tabela HTML). O robô (core/services/sgf_robo.py) baixa assim; antes, o
# usuário abria no Excel e salvava como .xlsx. Lido aqui direto, com as datas
# e os números no padrão brasileiro convertidos (o pandas leria "04/12/2026"
# como 12 de abril) e o texto intacto (talhão "049" continua "049").
_DATA_BR = re.compile(r"^(\d{2})/(\d{2})/(\d{4})(?:\s+(\d{2}):(\d{2})(?::(\d{2}))?)?$")
_NUM_BR = re.compile(r"^-?(\d{1,3}(\.\d{3})+|\d+),\d+$")


class _TabelaHtml(HTMLParser):
    def __init__(self):
        super().__init__()
        self.linhas, self._linha, self._celula = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._linha = []
        elif tag in ("td", "th") and self._linha is not None:
            self._celula = ""

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._celula is not None:
            self._linha.append(self._celula.strip())
            self._celula = None
        elif tag == "tr" and self._linha is not None:
            self.linhas.append(self._linha)
            self._linha = None

    def handle_data(self, data):
        if self._celula is not None:
            self._celula += data


def _celula_br(v):
    if not v:
        return None
    m = _DATA_BR.match(v)
    if m:
        d, mes, a, h, mi, s = m.groups()
        return datetime(int(a), int(mes), int(d), int(h or 0), int(mi or 0), int(s or 0))
    if _NUM_BR.match(v):
        return float(v.replace(".", "").replace(",", "."))
    return v


def _ler_planilha(fonte):
    """DataFrame (tudo object) do export do SGF: .xlsx, ou o .xls em HTML que
    o "Exportar dados para Excel" baixa."""
    dados = fonte.read() if hasattr(fonte, "read") else open(fonte, "rb").read()
    inicio = dados[:4096].lstrip(b"\xef\xbb\xbf \r\n\t").lower()
    if not (inicio.startswith(b"<") and b"<table" in dados[:200000].lower()):
        # O export do SGF abre com o título "Guia CEM" ANTES da tabela. No .xls
        # em HTML ele fica fora das células (o leitor abaixo nem vê); salvo como
        # .xlsx pelo Excel, vira a 1ª linha e empurra o cabeçalho para a 2ª
        # (08/12/2026). Então o cabeçalho é a primeira linha, entre as 10
        # primeiras, que tem as colunas obrigatórias.
        bruto = pd.read_excel(io.BytesIO(dados), dtype=object, header=None, nrows=10)
        linha_cab = 0
        for i, valores in enumerate(bruto.itertuples(index=False)):
            if OBRIGATORIAS <= {_norm(v) for v in valores if isinstance(v, str)}:
                linha_cab = i
                break
        return pd.read_excel(io.BytesIO(dados), dtype=object, header=linha_cab)
    tab = _TabelaHtml()
    tab.feed(dados.decode("utf-8-sig", errors="replace"))
    linhas = [l for l in tab.linhas if any(l)]
    if not linhas:
        return pd.DataFrame()
    cab, vistos = [], {}
    for c in linhas[0]:                 # repetida vira "Nome.1", como o pandas faz
        n = vistos.get(c, 0)
        cab.append(c if n == 0 else f"{c}.{n}")
        vistos[c] = n + 1
    corpo = [[_celula_br(c) for c in (l + [""] * len(cab))[:len(cab)]] for l in linhas[1:]]
    return pd.DataFrame(corpo, columns=cab, dtype=object)


def _datahora(serie):
    """Datas/horas do SGF são locais (Cuiabá) e vêm sem fuso."""
    d = pd.to_datetime(serie, errors="coerce")
    fuso = timezone.get_default_timezone()
    return [timezone.make_aware(x.to_pydatetime(), fuso) if pd.notna(x) else None for x in d]


def _normalizar(df_raw):
    """Devolve (lista de dicts prontos para o modelo, avisos)."""
    df = df_raw.copy()
    df.columns = [_norm(c) for c in df.columns]
    df = df.rename(columns={k: v for k, v in COL_MAP.items() if k in df.columns})
    df = df[[c for c in COL_MAP.values() if c in df.columns]].copy()

    avisos = []
    ids = pd.to_numeric(df["id_sgf"], errors="coerce")
    antes = len(df)
    df = df[ids.notna()].copy()
    if len(df) < antes:
        avisos.append(f"{antes - len(df)} linha(s) ignorada(s) por virem sem Id do SGF.")
    df["id_sgf"] = pd.to_numeric(df["id_sgf"]).astype("int64")
    repetidos = int(df["id_sgf"].duplicated().sum())
    if repetidos:
        df = df.drop_duplicates("id_sgf", keep="last")
        avisos.append(f"{repetidos} Id(s) repetido(s) no arquivo — ficou a última linha de cada.")

    limites = {f.name: f.max_length for f in SgfRomaneio._meta.get_fields()
               if getattr(f, "max_length", None)}
    registros = []
    colunas = {}
    for campo in [f.name for f in SgfRomaneio._meta.get_fields()
                  if f.name not in ("id", "importado_em")]:
        if campo not in df.columns:
            # Coluna que o export não trouxe: texto fica vazio (o campo não
            # aceita nulo), o resto fica sem valor.
            vazio = "" if campo in limites else None
            colunas[campo] = [vazio] * len(df)
            continue
        s = df[campo]
        if campo in CAMPOS_DATAHORA:
            colunas[campo] = _datahora(s)
        elif campo in CAMPOS_DATA:
            d = pd.to_datetime(s, errors="coerce")
            colunas[campo] = [x.date() if pd.notna(x) else None for x in d]
        elif campo in CAMPOS_FLOAT:
            colunas[campo] = [None if pd.isna(x) else float(x)
                              for x in pd.to_numeric(s, errors="coerce")]
        elif campo in ("id_sgf", "num_cem"):
            colunas[campo] = [None if pd.isna(x) else int(x)
                              for x in pd.to_numeric(s, errors="coerce")]
        else:
            limite = limites.get(campo, 200)
            colunas[campo] = [_texto(x, limite) for x in s]
    for i in range(len(df)):
        registros.append({campo: valores[i] for campo, valores in colunas.items()})

    sem_sap = sum(1 for r in registros if not r["romaneio_sap"])
    if sem_sap:
        avisos.append(f"{sem_sap} romaneio(s) sem nº SAP (Extra 01) — entram, mas não "
                      "ligam com a ZSD033N.")
    return registros, avisos


@api_view(["POST"])
@parser_classes([MultiPartParser])
@em_segundo_plano("SGF", "importar")
@trava_operacao("import_sgf")
def importar(request):
    arquivo = request.FILES.get("arquivo")
    if not arquivo:
        return Response({"detail": "Arquivo não enviado"}, status=400)
    try:
        return Response(importar_planilha(io.BytesIO(arquivo.read()), arquivo.name or "arquivo.xlsx"))
    except ErroImportacao as e:
        return Response({"detail": str(e)}, status=400)


class ErroImportacao(ValueError):
    pass


def importar_planilha(fonte, nome):
    """Importa um export de romaneios do SGF (`fonte`: caminho ou arquivo
    aberto). Usada pela tela (upload) e pelo robô que baixa o relatório do
    SGF (core/services/sgf_robo.py). Levanta ErroImportacao com a mensagem
    para o usuário."""
    t0 = time.time()
    try:
        # dtype=object: sem isto o pandas converte para número uma coluna em
        # que TODO texto parece número — os talhões "049" e "050" virariam 49
        # e 50 num export só de talhões sem letra. A conversão de cada campo é
        # feita depois, em _normalizar.
        df_raw = _ler_planilha(fonte)
    except Exception as e:
        raise ErroImportacao(f"Erro ao ler arquivo: {e}")
    if df_raw.empty:
        raise ErroImportacao("Arquivo vazio")

    faltando = OBRIGATORIAS - {_norm(c) for c in df_raw.columns}
    if faltando:
        raise ErroImportacao("Não parece um export de romaneios do SGF — colunas "
                             f"ausentes: {', '.join(sorted(faltando))}")

    registros, avisos = _normalizar(df_raw)
    if not registros:
        raise ErroImportacao("Nenhuma linha válida encontrada (sem Id do SGF).")

    # Acumula: troca só os romaneios que vieram (pelo Id do SGF) e mantém os
    # de importações anteriores — o export do SGF é por período. E só os que
    # MUDARAM: o romaneio idêntico ao gravado não é tocado, então as outras
    # máquinas trazem só a diferença pela sincronização por linha
    # (core/sync_linhas.py) — mesma regra da ZCP015/ZSD033N
    # (core/views/romaneios.py::_so_alteradas).
    from core.views.romaneios import _canon
    campos = list(registros[0])
    por_id = {r["id_sgf"]: r for r in registros}
    ids = list(por_id)
    with transaction.atomic(using=alias_escrita()):
        gravados = {}
        for i in range(0, len(ids), 500):
            for g in SgfRomaneio.objects.filter(id_sgf__in=ids[i:i + 500]).values(*campos):
                gravados[g["id_sgf"]] = g
        trocar = [i for i, r in por_id.items() if i in gravados
                  and any(_canon(r[c]) != _canon(gravados[i][c]) for c in campos)]
        novos = [i for i in por_id if i not in gravados]
        for i in range(0, len(trocar), 500):
            SgfRomaneio.objects.filter(id_sgf__in=trocar[i:i + 500]).delete()
        SgfRomaneio.objects.bulk_create([SgfRomaneio(**por_id[i]) for i in trocar + novos], batch_size=500)

    duracao = round(time.time() - t0, 2)
    atualizadas = len(trocar)
    inseridas = len(novos)
    sem_alteracao = len(por_id) - len(trocar) - len(novos)
    ignoradas = len(df_raw) - len(registros)
    SgfImportLog.objects.create(nome_arquivo=nome, total_lidas=len(df_raw), inseridas=inseridas,
                                atualizadas=atualizadas, ignoradas=ignoradas,
                                duracao_segundos=duracao)
    cache.clear()
    return {
        "total_lidas": len(df_raw),
        "inseridas":   inseridas,
        "atualizadas": atualizadas,
        "sem_alteracao": sem_alteracao,
        "ignoradas":   ignoradas,
        "avisos":      avisos,
        "duracao_segundos": duracao,
    }


def _romaneios_zsd(romaneios):
    """{nº romaneio SAP: dados da ZSD033N}. Um romaneio pode ter mais de uma
    linha na ZSD033N (split 30/70 intercompany) — junta contratos e notas."""
    mapa = {}
    lista = [r for r in romaneios if r]
    for i in range(0, len(lista), 500):
        for nr, contrato, nota, cliente, volume in (
                ZSD033NLancamento.objects.filter(nr_romaneio__in=lista[i:i + 500])
                .values_list("nr_romaneio", "contrato_venda", "nr_nota_fiscal", "nome_cliente",
                             "volume_m3")):
            m = mapa.setdefault(nr, {"contratos": set(), "notas": set(), "cliente": cliente,
                                     "volume": 0.0})
            if contrato:
                m["contratos"].add(contrato)
            if nota:
                m["notas"].add(nota)
            m["volume"] += volume or 0.0
    return {nr: {"contrato_venda": ", ".join(sorted(m["contratos"])),
                 "nota_fiscal_sap": ", ".join(sorted(m["notas"])),
                 "cliente": m["cliente"], "volume_sap": round(m["volume"], 3)}
            for nr, m in mapa.items()}


@api_view(["GET"])
def historico(request):
    agg = SgfRomaneio.objects.aggregate(
        total=Count("id"), primeira=Min("data_emissao"), ultima=Max("data_emissao"),
        talhoes=Count("talhao", distinct=True))
    romaneios = list(SgfRomaneio.objects.exclude(romaneio_sap="")
                     .values_list("romaneio_sap", flat=True))
    na_zsd = _romaneios_zsd(romaneios)
    com_zsd = sum(1 for r in romaneios if r in na_zsd)

    def distintos(campo):
        return sorted(v for v in SgfRomaneio.objects.order_by()
                      .values_list(campo, flat=True).distinct() if v)

    projetos = list(SgfRomaneio.objects.order_by().values("projeto_codigo", "projeto").distinct())
    return Response({
        "total_registros":  agg["total"] or 0,
        "primeira_emissao": agg["primeira"],
        "ultima_emissao":   agg["ultima"],
        "talhoes":          agg["talhoes"] or 0,
        "com_zsd033n":      com_zsd,
        "projetos":         sorted(projetos, key=lambda p: p["projeto"] or ""),
        "lista_talhoes":    distintos("talhao"),
        "locais_destino":   distintos("local_destino"),
        "ultimas_importacoes": list(SgfImportLog.objects.all()[:10].values()),
    })


def _periodo_para_remover(params):
    """(queryset, erro) dos romaneios a remover: com data_inicio e/ou
    data_fim (data de EMISSÃO, dia local), e projeto opcional; sem nenhum
    deles, a base inteira. Romaneio sem data de emissão só sai na limpeza
    total."""
    from datetime import date as _date
    g = lambda k: (params.get(k) or "").strip()
    qs = SgfRomaneio.objects.all()
    try:
        ini = _date.fromisoformat(g("data_inicio")) if g("data_inicio") else None
        fim = _date.fromisoformat(g("data_fim")) if g("data_fim") else None
    except ValueError:
        return None, "Data inválida (use AAAA-MM-DD)."
    if ini and fim and ini > fim:
        return None, "A data inicial é depois da final."
    if ini:
        qs = qs.filter(data_emissao__date__gte=ini)
    if fim:
        qs = qs.filter(data_emissao__date__lte=fim)
    if g("projeto"):
        qs = qs.filter(projeto_codigo=g("projeto"))
    return qs, None


@api_view(["GET"])
def limpar_previa(request):
    """Quantos romaneios a remoção por período/projeto tiraria (ver
    _periodo_para_remover) — a tela mostra antes de confirmar."""
    qs, erro = _periodo_para_remover(request.GET)
    if erro:
        return Response({"detail": erro}, status=400)
    from django.db.models import Max, Min
    r = qs.aggregate(n=Count("id"), de=Min("data_emissao"), ate=Max("data_emissao"))
    return Response({"removeriam": r["n"], "primeira_emissao": r["de"], "ultima_emissao": r["ate"]})


@api_view(["DELETE"])
@em_segundo_plano("SGF", "remover")
@trava_operacao("import_sgf")      # mesma trava da importação: não corre junto com a suíte
def limpar(request):
    """Remove romaneios do SGF: com data_inicio/data_fim (emissão) e projeto
    opcional, só os do período; sem parâmetros, a base inteira. Os romaneios
    voltam numa nova importação (o robô traz os últimos 30 dias)."""
    qs, erro = _periodo_para_remover(request.query_params)
    if erro:
        return Response({"detail": erro}, status=400)
    total, _ = apagar_em_lotes(qs)
    cache.clear()
    return Response({"removidos": total})


def _filtrado(request):
    qs = SgfRomaneio.objects.all()
    g = lambda k: (request.GET.get(k) or "").strip()
    if g("data_inicio"):
        qs = qs.filter(data_emissao__date__gte=g("data_inicio"))
    if g("data_fim"):
        qs = qs.filter(data_emissao__date__lte=g("data_fim"))
    if g("projeto"):
        qs = qs.filter(projeto_codigo=g("projeto"))
    if g("talhao"):
        qs = qs.filter(talhao=g("talhao"))
    if g("local_destino"):
        qs = qs.filter(local_destino=g("local_destino"))
    busca = g("busca")
    if busca:
        qs = qs.filter(
            Q(romaneio_sap__icontains=busca) | Q(num_cem__icontains=busca) |
            Q(quadra_pilha__icontains=busca) | Q(cavalo_mecanico__icontains=busca) |
            Q(transportadora__icontains=busca) | Q(local_destino__icontains=busca) |
            Q(talhao__icontains=busca)
        )
    return qs


_TOLERANCIA_VOLUME = 0.01  # m³


@api_view(["GET"])
def analise(request):
    """
    Conciliação dos romaneios do SGF com a ZSD033N, com os mesmos filtros de
    `dados`. Grupos (medidos no primeiro export, 14/11/2026):

    - SEM REGISTRO NA ZSD033N, separado pelo motivo — é o que importa saber
      antes de cobrar alguém:
        * `aguardando`: emitido no último dia da ZSD033N importada ou depois —
          a ZSD033N só ainda não chegou até lá (232 de 246 no 1º export);
        * `sem_numero`: o SGF não tem o nº do romaneio SAP (Extra 01);
        * `nao_encontrado`: o período já está na ZSD033N e o nº não aparece —
          o problema de verdade (4 no 1º export).
    - `sap_repetido`: o mesmo nº SAP em mais de um romaneio do SGF.
    - `volume_divergente`: volume do SGF diferente da soma das linhas da
      ZSD033N do romaneio (as linhas de split 30/70 somam).
    - `zsd_sem_sgf`: o caminho inverso — linhas da ZSD033N dos MESMOS
      contratos de venda, no período do filtro, sem romaneio no SGF
      (faturado sem talhão).
    """
    qs = _filtrado(request)
    campos = ("id", "data_emissao", "num_cem", "romaneio_sap", "projeto", "talhao",
              "quadra_pilha", "transportadora", "cavalo_mecanico", "local_destino", "volume")
    linhas = list(qs.order_by("-data_emissao", "-num_cem").values(*campos))
    zsd = _romaneios_zsd({l["romaneio_sap"] for l in linhas})
    ultima_zsd = ZSD033NLancamento.objects.aggregate(m=Max("data_documento"))["m"]

    def dia(dt):
        return timezone.localtime(dt).date() if dt else None

    sem_zsd, divergentes, ligados = [], [], 0
    por_sap = {}
    for l in linhas:
        if l["romaneio_sap"]:
            por_sap.setdefault(l["romaneio_sap"], []).append(l)
        z = zsd.get(l["romaneio_sap"])
        if z:
            ligados += 1
            dif = (l["volume"] or 0.0) - (z["volume_sap"] or 0.0)
            if abs(dif) > _TOLERANCIA_VOLUME:
                divergentes.append({**l, "contrato_venda": z["contrato_venda"],
                                    "nota_fiscal_sap": z["nota_fiscal_sap"],
                                    "volume_sap": z["volume_sap"], "diferenca": round(dif, 3)})
            continue
        if not l["romaneio_sap"]:
            motivo = "sem_numero"
        elif ultima_zsd is None or (dia(l["data_emissao"]) and dia(l["data_emissao"]) >= ultima_zsd):
            motivo = "aguardando"
        else:
            motivo = "nao_encontrado"
        sem_zsd.append({**l, "motivo": motivo})
    ordem = {"nao_encontrado": 0, "sem_numero": 1, "aguardando": 2}
    sem_zsd.sort(key=lambda l: ordem[l["motivo"]])  # estável: mantém a data desc

    repetidos = [{"romaneio_sap": sap, "romaneios": ls}
                 for sap, ls in sorted(por_sap.items()) if len(ls) > 1]

    # Caminho inverso: contratos ligados no filtro, período do filtro.
    contratos = {c for z in zsd.values() for c in z["contrato_venda"].split(", ") if c}
    datas = [dia(l["data_emissao"]) for l in linhas if l["data_emissao"]]
    zsd_sem_sgf = []
    if contratos and datas:
        no_sgf = set(SgfRomaneio.objects.exclude(romaneio_sap="")
                     .values_list("romaneio_sap", flat=True))
        agrupado = {}
        for nr, data, contrato, cliente, nota, vol in (
                ZSD033NLancamento.objects
                .filter(contrato_venda__in=contratos,
                        data_documento__gte=min(datas), data_documento__lte=max(datas))
                .values_list("nr_romaneio", "data_documento", "contrato_venda",
                             "nome_cliente", "nr_nota_fiscal", "volume_m3")):
            if nr in no_sgf:
                continue
            g = agrupado.setdefault(nr, {"nr_romaneio": nr, "data_documento": data,
                                         "contrato_venda": contrato, "cliente": cliente,
                                         "notas": set(), "volume": 0.0})
            if nota:
                g["notas"].add(nota)
            g["volume"] += vol or 0.0
        for g in agrupado.values():
            g["notas"] = ", ".join(sorted(g["notas"]))
            g["volume"] = round(g["volume"], 3)
            zsd_sem_sgf.append(g)
        zsd_sem_sgf.sort(key=lambda g: (g["data_documento"].isoformat() if g["data_documento"] else "",
                                        g["nr_romaneio"]), reverse=True)

    contagem = {m: sum(1 for l in sem_zsd if l["motivo"] == m) for m in ordem}
    return Response({
        "ultima_data_zsd033n": ultima_zsd,
        "resumo": {
            "total":             len(linhas),
            "ligados":           ligados,
            "sem_zsd":           len(sem_zsd),
            **contagem,
            "sap_repetido":      len(repetidos),
            "volume_divergente": len(divergentes),
            "zsd_sem_sgf":       len(zsd_sem_sgf),
            "zsd_sem_sgf_volume": round(sum(g["volume"] for g in zsd_sem_sgf), 3),
        },
        "sem_zsd":           sem_zsd,
        "sap_repetido":      repetidos,
        "volume_divergente": divergentes,
        "zsd_sem_sgf":       zsd_sem_sgf,
    })


@api_view(["GET"])
def dados(request):
    """
    Romaneios do SGF paginados, com o contrato de venda, a nota e o cliente da
    ZSD033N (pelo nº do romaneio SAP) e o resumo do filtro POR TALHÃO.
    Parâmetros: data_inicio, data_fim, projeto, talhao, local_destino, busca,
    limit (máx 2000), offset.
    """
    limit = min(int(request.GET.get("limit", 500)), 2000)
    offset = int(request.GET.get("offset", 0))
    qs = _filtrado(request)

    por_talhao = list(
        qs.order_by().values("projeto_codigo", "projeto", "talhao").annotate(
            cargas=Count("id"), volume=Sum("volume"), peso_liquido=Sum("peso_liquido"),
            primeira=Min("data_emissao"), ultima=Max("data_emissao"),
        ).order_by("projeto", "talhao"))
    for t in por_talhao:
        t["volume"] = round(t["volume"] or 0.0, 3)
        t["peso_liquido"] = round(t["peso_liquido"] or 0.0, 3)

    linhas = list(qs.order_by("-data_emissao", "-num_cem").values()[offset: offset + limit])
    zsd = _romaneios_zsd([l["romaneio_sap"] for l in linhas])
    for l in linhas:
        z = zsd.get(l["romaneio_sap"])
        l["contrato_venda"] = z["contrato_venda"] if z else ""
        l["nota_fiscal_sap"] = z["nota_fiscal_sap"] if z else ""
        l["cliente_sap"] = z["cliente"] if z else ""
        l["volume_sap"] = z["volume_sap"] if z else None
        l["na_zsd033n"] = z is not None

    return Response({
        "total": qs.count(), "offset": offset, "limit": limit,
        "por_talhao": por_talhao,
        "linhas": linhas,
    })
