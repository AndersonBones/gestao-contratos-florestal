import hashlib, io, json, os, re, time
import datetime as _dt
import pandas as pd
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from core.services.operacoes import apagar_em_lotes, em_segundo_plano
from django.core.cache import cache
from django.db import connections, transaction
from core.db_router import alias_escrita, alias_leitura

from core.models import ZCP015Lancamento, ZCP015ImportLog, ZSD033NLancamento, ZSD033NImportLog
from core.utils_lock import trava_operacao

# ── Cache de agregações caras (KOB1/ZCP015 têm ~150-170 mil linhas cada) ──────
# Sem expiração automática (None) — o cache agora persiste em disco, por
# máquina (ver config/settings.py::CACHES), sobrevivendo a fechar/abrir o
# app; um TTL curto só forçaria refetch por tempo de novo, que é exatamente
# o que se quer evitar. Invalidação é só explícita: o botão "Atualizar"/
# "Recalcular" em Projeção de Compra (core/views/projecoes.py
# ::recalcular_realizados), qualquer import/limpeza de KOB1/ZCP015/KKML0, e
# qualquer escrita em Contrato/PedidoFilho (core/views/contratos.py,
# core/views/pedidos.py — mudam o join contrato_compra/numero_pedido→
# contrato_id e os campos de bônus usados pelos mapas bulk deste módulo)
# chamam cache.clear(). Trade-off aceito: uma máquina só vê o que outra
# importou depois que alguém clicar em "Atualizar" nela também — não há
# mais um limite de tempo automático bound-ando essa defasagem entre PCs.
CACHE_TTL_SEGUNDOS = None


def _cache_key(prefixo, *partes):
    """Chave de cache determinística a partir de ids/listas/tuplas (ordem não importa)."""
    raw = "|".join(
        ",".join(str(x) for x in sorted(p)) if isinstance(p, (list, set, tuple)) else str(p)
        for p in partes
    )
    return f"{prefixo}:{hashlib.md5(raw.encode()).hexdigest()}"


# ── Mapeamentos exatos dos relatórios SAP ─────────────────────────────────────

ZCP015_MAP = {
    "Romaneio":              "nr_romaneio",
    "Pedido":               "contrato_compra",    # nome atual no SAP; nome antigo "Contrato" tratado como fallback abaixo
    "Parceiro":              "bp_fornecedor",
    "Nome Parceiro":         "nome_fornecedor",
    "Centro":                "filial_destino",
    "Denom. Centro":         "centro_descricao",
    "Material":              "material_codigo",
    "Denom. Material":       "material_descricao",
    "Quantidade":            "volume_m3",
    "UM básica":             "unidade",
    "Peso Bruto":            "peso_bruto",
    "Peso Líquido":          "peso_liquido",
    "Peso na Nota Fiscal":   "peso_nota_fiscal",
    "Nº Nota Fiscal":        "nr_nota_fiscal",
    "Série Nota Fiscal":     "serie_nota_fiscal",
    "Data Nota Fiscal":      "data_nota_fiscal",
    "Valor total":           "valor_total",
    "Valor do Frete Bruto":  "valor_frete_bruto",   # col SAP real (nome antigo mapeado "Valor frete bruto" nunca batia)
    "Valor frete prov.":     "valor_frete_prov",
    "Val Imp. sobre Frete":  "valor_imp_frete",     # col SAP real (nome antigo mapeado "Valor imp.frete" nunca batia)
    "Dt. Pesagem Inicial":   "data_pesagem",
    "Hora Pesagem Inicial":  "hora_pesagem",
    "Dt. Agendamento":       "data_agendamento",
    "Transportador":         "bp_transportador",
    "Nome do transportado":  "nome_transportador",
    "Tp. Roman.":            "tipo_romaneio",
    "Denom. Tipo":           "tipo_romaneio_descricao",
    "Fluxo":                 "fluxo",
    "Incoterms":             "incoterms",
    "Descrição":             "descricao_frete",
    "Guia Florestal":        "guia_florestal",
    "Placa Caminhão":        "placa_caminhao",
    "Placa Carreta":         "placa_carreta",
    "Placa 2ª Carreta":      "placa_carreta2",
    "Placa 3ª Carreta":      "placa_carreta3",
    "Cidade Origem Roman.":  "cidade_origem",
    "Observação":            "observacao",
    "Nome Usuário":          "usuario_criacao",      # apesar do nome, é código numérico, não o nome
    "Data de criação":       "data_criacao_sap",
    "Hora Criação":          "hora_criacao_sap",
}

ZSD033N_MAP = {
    "Romaneio":              "nr_romaneio",
    "Nº documento":          "nr_documento",
    "Doc. Origem (Contr/OV)":"contrato_venda",
    "Referência cliente":    "referencia_cliente",
    "Cliente Recebedor":     "bp_cliente",
    "Nome Recebedor":        "nome_cliente",
    "Material":              "material_codigo",
    "Texto breve material":  "material_descricao",
    "Centro":                "centro_vendedor",
    "Quantidade":            "volume_m3",
    "UMB":                   "unidade",
    "Valor Unitário":        "valor_unitario",
    "Valor Total":           "valor_total",
    "PIS":                   "pis",
    "COFINS":                "cofins",
    "ICMS":                  "icms",
    "Número de nota fiscal eletrônica": "nr_nota_fiscal",
    "Data documento":        "data_documento",
}


def _coerce_codigo_sap(v):
    """Converte código SAP que chega como float do Excel (ex: 800159.0) pra
    string inteira ("800159"); mantém como texto quando não é numérico (ex:
    login de usuário "MLEITE" em vez de um código puramente numérico)."""
    if pd.isna(v):
        return ""
    try:
        return str(int(float(v)))
    except (ValueError, TypeError):
        return str(v).strip()


def _coerce_hora(v):
    """
    hora_pesagem/hora_criacao_sap são CharField (col: "HH:MM:SS", ver
    core/models.py::ZCP015Lancamento) — mas a célula de origem no Excel pode
    estar formatada como HORA de verdade, não texto (varia entre exports do
    mesmo relatório SAP, aparentemente dependendo de quem salvou/reabriu o
    arquivo). Nesse caso o pandas/openpyxl entrega um datetime.time (ou
    datetime.datetime, se a coluna também carregar uma data junto) em vez de
    string — e o sqlite3 não sabe gravar esse tipo cru como parâmetro de
    INSERT (ProgrammingError: "type 'datetime.time' is not supported"),
    quebrando a importação inteira só por causa da formatação da célula, não
    do conteúdo. Normaliza pra string "HH:MM:SS" nos dois casos; texto que já
    vier como string passa direto.
    """
    if pd.isna(v):
        return None
    if isinstance(v, _dt.datetime):
        return v.strftime("%H:%M:%S")
    if isinstance(v, _dt.time):
        return v.strftime("%H:%M:%S")
    return str(v).strip()


def _normalizar_zcp015(df):
    df.columns = df.columns.str.strip()
    # Matching case-insensitive: monta mapa { nome_excel_original → campo_interno }
    col_lower = {c.lower(): c for c in df.columns}
    rename = {}
    for sap_name, field_name in ZCP015_MAP.items():
        matched = col_lower.get(sap_name.lower())
        if matched:
            rename[matched] = field_name
    if "contrato_compra" not in rename.values():
        # Nome antigo da coluna, de antes do SAP renomear pra "Pedido" (mai/2026)
        matched = col_lower.get("contrato")
        if matched:
            rename[matched] = "contrato_compra"
    df = df.rename(columns=rename)
    df = df[[c for c in ZCP015_MAP.values() if c in df.columns]].copy()

    for col in ["data_pesagem", "data_agendamento", "data_nota_fiscal", "data_criacao_sap"]:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce").dt.strftime("%Y-%m-%d")
    for col in ["volume_m3", "peso_bruto", "peso_liquido", "peso_nota_fiscal", "valor_total"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

    # Campos CharField que chegam como numérico no Excel (ex: 800159.0) →
    # converter para string inteira; alguns desses campos (ex: usuario_criacao)
    # às vezes vêm como texto puro (login de usuário como "MLEITE" em vez de
    # um código numérico) — mantém como texto nesse caso, em vez de quebrar.
    for col in ["nr_romaneio", "contrato_compra", "bp_fornecedor", "nr_nota_fiscal",
                "bp_transportador", "usuario_criacao", "guia_florestal",
                "serie_nota_fiscal", "tipo_romaneio"]:
        if col in df.columns:
            df[col] = df[col].apply(_coerce_codigo_sap)

    for col in ["hora_pesagem", "hora_criacao_sap"]:
        if col in df.columns:
            df[col] = df[col].apply(_coerce_hora)

    # Garantir campos NOT NULL obrigatórios com defaults
    for col, default in [
        ("contrato_compra", ""),
        ("bp_fornecedor",   ""),
        ("volume_m3",       0.0),
        ("unidade",         "M3"),
    ]:
        if col not in df.columns:
            df[col] = default

    # Preencher nulos em campos NOT NULL
    if "unidade" in df.columns:
        df["unidade"] = df["unidade"].fillna("M3")
    if "contrato_compra" in df.columns:
        df["contrato_compra"] = df["contrato_compra"].fillna("")
    if "bp_fornecedor" in df.columns:
        df["bp_fornecedor"] = df["bp_fornecedor"].fillna("")

    if "nr_romaneio" not in df.columns:
        return df  # validação posterior retornará erro

    df = df[df["nr_romaneio"].notna() & (df["nr_romaneio"] != "nan") & (df["nr_romaneio"] != "")]

    # Extrair periodo/exercicio da data
    if "data_pesagem" in df.columns:
        datas = pd.to_datetime(df["data_pesagem"], errors="coerce")
        df["periodo"]  = datas.dt.month
        df["exercicio"] = datas.dt.year

    # filial_destino: manter só primeiros 4 chars (centro SAP → filial)
    if "filial_destino" in df.columns:
        df["filial_destino"] = df["filial_destino"].astype(str).str.strip().str[:10]

    return df


def _texto_chave(v):
    """Célula da chave de acesso como texto. Se o Excel a gravou como NÚMERO,
    os 44 dígitos já se perderam (ponto flutuante) e a chave não passa no
    dígito verificador — vira aviso na importação."""
    if v is None or (hasattr(v, "__float__") and pd.isna(v)):
        return ""
    if isinstance(v, (int, float)):
        return "numero"     # 44 dígitos não cabem num número do Excel: sempre perdeu dígitos
    return str(v)


def _normalizar_zsd033n(df):
    import unicodedata
    from core.chave_nfe import normalizar_chave, numero_da_chave

    df.columns = df.columns.str.strip()
    col_lower = {c.lower(): c for c in df.columns}
    rename = {}
    for sap_name, field_name in ZSD033N_MAP.items():
        matched = col_lower.get(sap_name.lower())
        if matched:
            rename[matched] = field_name
    # Chave de acesso da NF-e (layout novo, 11/2026): a primeira coluna com
    # "chave" no nome — o título exato depende do layout salvo no SAP.
    for c in df.columns:
        sem_acento = unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode().lower()
        if c not in rename and "chave" in sem_acento:
            rename[c] = "chave_nfe"
            break
    df = df.rename(columns=rename)
    df = df[[c for c in [*ZSD033N_MAP.values(), "chave_nfe"] if c in df.columns]].copy()

    chaves_invalidas = chaves_outra_nota = 0
    if "chave_nfe" in df.columns:
        brutas = [_texto_chave(v) for v in df["chave_nfe"]]
        df["chave_nfe"] = [normalizar_chave(t) for t in brutas]
        chaves_invalidas = sum(1 for t, c in zip(brutas, df["chave_nfe"]) if t.strip() and not c)
        if "nr_nota_fiscal" in df.columns:
            chaves_outra_nota = sum(
                1 for c, n in zip(df["chave_nfe"], df["nr_nota_fiscal"])
                if c and str(n).strip().lstrip("0").split(".")[0] not in ("", "nan", numero_da_chave(c)))

    if "data_documento" in df.columns:
        df["data_documento"] = pd.to_datetime(df["data_documento"], errors="coerce").dt.strftime("%Y-%m-%d")
    for col in ["volume_m3","valor_unitario","valor_total","pis","cofins","icms"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    df["nr_romaneio"] = df["nr_romaneio"].astype(str).str.strip()
    if "nr_documento" in df.columns:
        df["nr_documento"] = df["nr_documento"].astype(str).str.strip()
    if "bp_cliente" in df.columns:
        df["bp_cliente"] = df["bp_cliente"].astype(str).str.strip()
    if "contrato_venda" in df.columns:
        df["contrato_venda"] = df["contrato_venda"].astype(str).str.strip()

    df = df[df["nr_romaneio"].notna() & (df["nr_romaneio"] != "nan") & (df["nr_romaneio"] != "")]

    if "data_documento" in df.columns:
        datas = pd.to_datetime(df["data_documento"], errors="coerce")
        df["periodo"]   = datas.dt.month
        df["exercicio"] = datas.dt.year

    # Lidos por zsd033n_importar para os avisos (não viram coluna).
    df.attrs["chaves_invalidas"] = chaves_invalidas
    df.attrs["chaves_outra_nota"] = chaves_outra_nota
    return df


def _avisos_chave_zsd033n(df):
    avisos = []
    if df.attrs.get("chaves_invalidas"):
        avisos.append(f"{df.attrs['chaves_invalidas']} linha(s) com chave de acesso inválida "
                      "(dígito verificador, modelo ou tamanho) — gravadas sem a chave. Se a coluna "
                      "veio como número no Excel, exporte-a como texto.")
    if df.attrs.get("chaves_outra_nota"):
        avisos.append(f"{df.attrs['chaves_outra_nota']} linha(s) em que o nº da chave de acesso "
                      "não é o da coluna de nota fiscal — confira o layout.")
    return avisos


# ── Progresso de importação ZCP015 ───────────────────────────────────────────
_zcp015_progress = {"fase": "idle", "total": 0, "done": 0}
_zsd033n_progress = {"fase": "idle", "total": 0, "done": 0}


# ── Importação gravando só o que mudou ─────────────────────────────────────
# A ZCP015 e a ZSD033N vêm do SAP com o período inteiro todo dia: regravar
# todas as linhas (o INSERT OR REPLACE de antes) escrevia milhares de linhas
# idênticas no banco da rede e forçava cópia inteira nas outras máquinas.
# Agora a importação compara com o que já está gravado e só escreve a linha
# nova (INSERT) ou alterada (UPDATE no próprio id) — as outras máquinas
# trazem só essas pela sincronização por linha (core/sync_linhas.py). Medido
# com o arquivo real de 18/11/2026: 2.429 linhas, todas iguais ao gravado.

_DATA_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}:\d{2})(?:\.\d+)?)?$")


def _canon(v):
    """Forma comparável de um valor — o da planilha (pandas) e o gravado
    (texto ISO, número) —, para decidir se a linha mudou. Na dúvida, diz que
    mudou: regravar uma linha igual só custa tempo; o contrário perderia dado."""
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        m = _DATA_ISO.match(s)
        if m:
            return m.group(1) if m.group(2) in (None, "00:00:00") else f"{m.group(1)} {m.group(2)}"
        return s
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, _dt.datetime):
        if v.tzinfo is not None:
            v = v.astimezone(_dt.timezone.utc).replace(tzinfo=None)
        return v.strftime("%Y-%m-%d") if v.time() == _dt.time(0) else v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, _dt.date):
        return v.isoformat()
    if isinstance(v, _dt.time):
        return v.strftime("%H:%M:%S")
    if hasattr(v, "__float__"):
        f = round(float(v), 6)
        # Inteiro e texto numérico são a mesma coisa aqui: o material vem
        # como 200004 da planilha e está gravado como '200004' (coluna texto).
        return str(int(f)) if f.is_integer() else repr(f)
    return str(v)


def _so_alteradas(colunas, registros, chaves, existentes):
    """Separa o que gravar. `registros`: listas na ordem de `colunas`;
    `existentes`: {chave: (id, {coluna: valor gravado})}. Mesma chave repetida
    no arquivo: vale a ÚLTIMA (era o que o REPLACE fazia).
    Devolve (novos, alterados [(id, registro)], quantos_iguais)."""
    ultimo = {}
    for k, r in zip(chaves, registros):
        ultimo[k] = r
    novos, alterados, iguais = [], [], 0
    for k, r in ultimo.items():
        e = existentes.get(k)
        if e is None:
            novos.append(r)
        elif any(_canon(v) != _canon(e[1].get(c)) for c, v in zip(colunas, r)):
            alterados.append((e[0], r))
        else:
            iguais += 1
    return novos, alterados, iguais


def _gravar_alteradas(tabela, colunas, novos, alterados, progresso):
    """INSERT dos novos e UPDATE (no próprio id) dos alterados, uma transação
    por lote de 500: cada uma segura o arquivo do banco por segundos, não pela
    importação inteira (outra máquina, a suíte, consegue gravar entre elas —
    ver core/services/operacoes.py). Cair no meio é seguro: a importação só
    grava o que difere do gravado, então rodar de novo completa o resto."""
    ins = (f"INSERT INTO {tabela} (importado_em, {', '.join(colunas)}) "
           f"VALUES (datetime('now'), {', '.join(['%s'] * len(colunas))})")
    upd = (f"UPDATE {tabela} SET importado_em = datetime('now'), "
           f"{', '.join(f'{c} = %s' for c in colunas)} WHERE id = %s")
    progresso.update({"fase": "gravando", "total": len(novos) + len(alterados), "done": 0})
    alias = alias_escrita()
    for i in range(0, len(novos), 500):
        with transaction.atomic(using=alias), connections[alias].cursor() as cur:
            cur.executemany(ins, novos[i:i + 500])
        progresso["done"] = min(i + 500, len(novos))
    for i in range(0, len(alterados), 500):
        with transaction.atomic(using=alias), connections[alias].cursor() as cur:
            cur.executemany(upd, [r + [pk] for pk, r in alterados[i:i + 500]])
        progresso["done"] = len(novos) + min(i + 500, len(alterados))


def _existentes_por_romaneio(tabela, colunas, romaneios, chave):
    """{chave: (id, {coluna: valor})} das linhas gravadas desses romaneios."""
    existentes = {}
    for i in range(0, len(romaneios), 500):
        lote = romaneios[i:i + 500]
        phs = ",".join(["%s"] * len(lote))
        with connections[alias_escrita()].cursor() as cur:
            cur.execute(f"SELECT id, {', '.join(colunas)} FROM {tabela} WHERE nr_romaneio IN ({phs})", lote)
            for r in cur.fetchall():
                d = dict(zip(colunas, r[1:]))
                existentes[chave(d)] = (r[0], d)
    return existentes


def _registro(row):
    return [None if (hasattr(v, "__float__") and pd.isna(v)) else v for v in row]


def _upsert_zcp015(df):
    """
    ZCP015: chave composta (nr_romaneio, nr_nota_fiscal, volume_m3), mesmo
    padrão de _upsert_zsd033n — um mesmo romaneio pode ter múltiplas linhas
    (caminhão com carga dividida entre compartimentos, cada um com sua
    própria Nota Fiscal/Guia Florestal). Antes disso, nr_romaneio sozinho
    era a chave (unique=True no model) e a segunda linha de um romaneio
    dividido sobrescrevia a primeira silenciosamente, perdendo volume real
    — ver core/models.py::ZCP015Lancamento.

    Grava só o que mudou (ver _so_alteradas). Devolve (inseridas,
    atualizadas, sem_alteracao).
    """
    global _zcp015_progress
    if df.empty: return 0, 0, 0

    _zcp015_progress.update({"fase": "verificando", "total": len(df), "done": 0})

    # Existentes em lote por nr_romaneio — a chave composta é checada em
    # memória, evitando 1 SELECT por linha. Nota só de valor (romaneio "0")
    # tem o pedido na chave — ver core/models.py::ZCP015Lancamento.
    def _chave(romaneio, nf, volume, pedido):
        romaneio = str(romaneio)
        return (romaneio, str(nf), float(volume or 0), str(pedido) if romaneio == "0" else None)

    colunas = list(df.columns)
    existentes = _existentes_por_romaneio(
        "core_zcp015lancamento", colunas, list(dict.fromkeys(df["nr_romaneio"].astype(str))),
        lambda d: _chave(d["nr_romaneio"], d.get("nr_nota_fiscal", ""), d.get("volume_m3", 0),
                         d.get("contrato_compra", "")))
    chaves, registros = [], []
    for row in df.itertuples(index=False):
        chaves.append(_chave(row.nr_romaneio, getattr(row, "nr_nota_fiscal", ""),
                             getattr(row, "volume_m3", 0), getattr(row, "contrato_compra", "")))
        registros.append(_registro(row))

    novos, alterados, iguais = _so_alteradas(colunas, registros, chaves, existentes)
    _gravar_alteradas("core_zcp015lancamento", colunas, novos, alterados, _zcp015_progress)
    _zcp015_progress["fase"] = "concluido"
    return len(novos), len(alterados), iguais


def _upsert_zsd033n(df):
    """
    ZSD033N: chave composta (nr_romaneio, nr_documento, volume_m3).
    Mesmo romaneio pode ter múltiplas linhas (split 30%/70%). Grava só o que
    mudou (ver _so_alteradas). Devolve (inseridas, atualizadas, sem_alteracao).
    """
    global _zsd033n_progress
    if df.empty: return 0, 0, 0

    _zsd033n_progress.update({"fase": "verificando", "total": len(df), "done": 0})

    # Existentes em lote por nr_romaneio — a chave composta é checada em
    # memória, evitando 1 SELECT por linha.
    def _chave(romaneio, documento, volume):
        return (str(romaneio), str(documento), float(volume or 0))

    colunas = list(df.columns)
    existentes = _existentes_por_romaneio(
        "core_zsd033nlancamento", colunas, list(dict.fromkeys(df["nr_romaneio"].astype(str))),
        lambda d: _chave(d["nr_romaneio"], d.get("nr_documento", ""), d.get("volume_m3", 0)))
    chaves, registros = [], []
    for row in df.itertuples(index=False):
        chaves.append(_chave(row.nr_romaneio, getattr(row, "nr_documento", ""),
                             getattr(row, "volume_m3", 0)))
        registros.append(_registro(row))

    novos, alterados, iguais = _so_alteradas(colunas, registros, chaves, existentes)
    _gravar_alteradas("core_zsd033nlancamento", colunas, novos, alterados, _zsd033n_progress)
    _zsd033n_progress["fase"] = "concluido"
    return len(novos), len(alterados), iguais


# ── Endpoints ─────────────────────────────────────────────────────────────────

@api_view(["GET"])
def zcp015_progresso(request):
    total = _zcp015_progress["total"]
    done  = _zcp015_progress["done"]
    pct   = round(done / total * 100, 1) if total > 0 else 0
    return Response({**_zcp015_progress, "pct": pct})


class ErroImportacao(ValueError):
    """Erro de importação com a mensagem para o usuário (status HTTP junto)."""
    def __init__(self, mensagem, status=400, trace=""):
        super().__init__(mensagem)
        self.status = status
        self.trace = trace


def importar_zcp015(fonte, origem):
    """Importa um export da ZCP015 (`fonte`: caminho ou arquivo aberto). Usada
    pela tela (upload ou caminho) e pela suíte de atualização das bases
    (core/services/suite_bases.py). Levanta ErroImportacao."""
    global _zcp015_progress
    _zcp015_progress = {"fase": "lendo", "total": 0, "done": 0}
    t0 = time.time()
    try:
        df_raw = pd.read_excel(fonte)
    except PermissionError:
        _zcp015_progress["fase"] = "erro"
        raise ErroImportacao("Arquivo em uso — feche-o no Excel e tente de novo.")
    except Exception as e:
        _zcp015_progress["fase"] = "erro"
        raise ErroImportacao(f"Erro ao ler arquivo: {e}")
    if df_raw.empty:
        _zcp015_progress["fase"] = "erro"
        raise ErroImportacao("Arquivo vazio")

    _zcp015_progress["fase"] = "normalizando"
    df = _normalizar_zcp015(df_raw)
    if "nr_romaneio" not in df.columns:
        _zcp015_progress["fase"] = "erro"
        encontradas = ", ".join(str(c) for c in df_raw.columns[:15])
        raise ErroImportacao(f"Coluna 'Romaneio' não encontrada. Colunas no arquivo: {encontradas}")

    try:
        inseridos, atualizados, iguais = _upsert_zcp015(df)
    except Exception as e:
        import traceback
        _zcp015_progress["fase"] = "erro"
        raise ErroImportacao(f"Erro ao gravar: {e}", status=500, trace=traceback.format_exc())

    duracao = round(time.time() - t0, 2)
    ZCP015ImportLog.objects.create(
        nome_arquivo=origem[:200], total_lidas=len(df_raw),
        inseridas=inseridos, atualizadas=atualizados,
        ignoradas=len(df_raw)-len(df), duracao_segundos=duracao,
    )
    # ver comentário em core/views/kob1.py::importar — mesma janela de staleness
    # (esta importação alimenta entregue_por_contrato_id/zcp015_entregue_por_pedido_mes).
    cache.clear()
    # Nota de bônus que acabou de chegar: sugere o vínculo nos fechamentos de
    # bonificação aguardando NF (ver core/services/fechamento_bonificacao.py).
    # Falhar aqui não pode derrubar a importação, que já foi gravada.
    try:
        from core.services.fechamento_bonificacao import sugerir_notas
        sugerir_notas()
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Falha ao sugerir notas de bonificação")
    # Entrega nova diminui o saldo do contrato: corta a projeção que passou
    # dele, para o Saldo á Projetar não ficar negativo (02/12/2026, pedido do
    # usuário; de 19/11 a 02/12 não rodava aqui). Contrato com a projeção em
    # revisão fica de fora. Falhar aqui não derruba a importação, já gravada.
    avisos = []
    try:
        from core.services.saldo_projecao import ajustar_excesso_projecao
        ajustes = ajustar_excesso_projecao()
        if ajustes:
            cache.clear()
            n = len({a["contrato_id"] for a in ajustes})
            m3 = sum(a["volume_anterior"] - a["volume_m3"] for a in ajustes)
            avisos.append(f"Projeção cortada em {n} contrato(s) ({m3:,.0f} m³) para o Saldo á Projetar "
                          f"não ficar negativo.".replace(",", "."))
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Falha ao cortar o excesso de projeção")
    return {"total_lidas": len(df_raw), "inseridas": inseridos,
            "atualizadas": atualizados, "sem_alteracao": iguais,
            "ignoradas": len(df_raw)-len(df),
            "duracao_segundos": duracao, "avisos": avisos}


def _resposta_erro(e):
    corpo = {"detail": str(e)}
    if e.trace:
        corpo["trace"] = e.trace
    return Response(corpo, status=e.status)


@api_view(["POST"])
@parser_classes([MultiPartParser])
@em_segundo_plano("ZCP015", "importar")
@trava_operacao("import_zcp015")
def zcp015_importar(request):
    arq     = request.FILES.get("arquivo")
    caminho = (request.data.get("caminho") or "").strip().strip('"')
    if not arq and not caminho:
        return Response({"detail": "Arquivo não enviado"}, status=400)

    # Dois caminhos de entrada pro mesmo import: o upload (arrastar/selecionar)
    # e um caminho no disco. O segundo só funciona porque o backend roda na
    # mesma máquina do usuário (app empacotado) — evita copiar ~150 mil linhas
    # pelo multipart quando o arquivo sempre sai do SAP pro mesmo lugar.
    if arq:
        origem, fonte = arq.name, io.BytesIO(arq.read())
    else:
        if not caminho.lower().endswith(".xlsx"):
            return Response({"detail": "O caminho deve apontar para um arquivo .xlsx"}, status=400)
        if not os.path.isfile(caminho):
            return Response({"detail": f"Arquivo não encontrado em {caminho}"}, status=400)
        origem, fonte = caminho, caminho
    try:
        return Response(importar_zcp015(fonte, origem))
    except ErroImportacao as e:
        return _resposta_erro(e)


@api_view(["GET"])
def zcp015_historico(request):
    from django.db.models import Count, Max, Min
    stats = ZCP015Lancamento.objects.aggregate(
        total=Count("id"), ultimo=Max("importado_em"),
        ex_min=Min("exercicio"), ex_max=Max("exercicio"))
    logs = ZCP015ImportLog.objects.all()[:10]
    return Response({
        # A última IMPORTAÇÃO (o log): a linha que não mudou não ganha
        # importado_em novo (ver _so_alteradas).
        "total_registros": stats["total"] or 0,
        "ultimo_import": logs[0].importado_em if logs else stats["ultimo"],
        "exercicio_min": stats["ex_min"], "exercicio_max": stats["ex_max"],
        "imports_recentes": [{"id":l.id,"nome_arquivo":l.nome_arquivo,"total_lidas":l.total_lidas,
            "inseridas":l.inseridas,"atualizadas":l.atualizadas,"ignoradas":l.ignoradas,
            "duracao_segundos":l.duracao_segundos,
            "importado_em":l.importado_em.isoformat() if l.importado_em else None} for l in logs],
    })


def meses_de_texto(bruto):
    """
    Meses de um `periodo=` cru, como lista de int.

    Aceita UM mês (`"8"`, como sempre foi) ou VÁRIOS separados por vírgula
    (`"7,8,9"`) — a tela de Gestão de Contratos passou a permitir seleção
    múltipla (pedido do usuário, 01/10/2026). Um valor só continua funcionando
    em todos os outros consumidores sem mudança nenhuma.

    Mês inválido (fora de 1-12, vazio ou não numérico) é descartado em silêncio
    em vez de derrubar a requisição: o parâmetro vem da URL e um lixo ali não
    pode virar erro 500 numa tela de leitura.

    Função de TEXTO, e não só de request, porque o mesmo valor também vira
    RÓTULO (core/services/relatorio_render.py::_rotulo_periodo) — foi
    justamente por ter tratado só o lado do filtro que "6,7" derrubou o bloco
    da tela com `int('6,7')`.
    """
    meses = []
    for parte in str(bruto or "").split(","):
        parte = parte.strip()
        if not parte:
            continue
        try:
            m = int(parte)
        except (TypeError, ValueError):
            continue
        if 1 <= m <= 12 and m not in meses:
            meses.append(m)
    return meses


def meses_do_request(request):
    """Meses de `?periodo=` — ver `meses_de_texto`."""
    return meses_de_texto(request.GET.get("periodo"))


def _zcp015_pedidos_do_request(request):
    """Pedidos de `?pedidos=` (separados por vírgula, ponto e vírgula, espaço ou
    quebra de linha — aceita colar uma coluna do Excel), normalizados como o
    import grava `contrato_compra` (string inteira: "4700025607.0" → "4700025607").

    None quando o parâmetro não veio; lista (possivelmente VAZIA) quando veio.
    A diferença importa: `pedidos=` vazio ou só com lixo NÃO pode virar "sem
    filtro" — na rota de limpar isso apagaria a base inteira."""
    if "pedidos" not in request.GET:
        return None
    pedidos = []
    for parte in re.split(r"[\s,;]+", request.GET.get("pedidos") or ""):
        parte = parte.strip()
        if not parte:
            continue
        try:
            norm = str(int(float(parte)))
        except (TypeError, ValueError):
            continue
        if norm not in pedidos:
            pedidos.append(norm)
    return pedidos


def _zcp015_filtrar(qs, request):
    """Filtros opcionais pela Dt. Pesagem Inicial (data_pesagem): por mês/ano
    (?exercicio=YYYY&periodo=MM, ou vários meses em ?periodo=7,8,9) ou por
    período (?data_inicio=YYYY-MM-DD&data_fim=YYYY-MM-DD) — pode combinar os
    dois grupos de filtro. E por pedido (?pedidos=4700025607,4700027315, ver
    `_zcp015_pedidos_do_request`), combinável com os demais."""
    exercicio   = request.GET.get("exercicio")
    data_inicio = request.GET.get("data_inicio")
    data_fim    = request.GET.get("data_fim")
    meses       = meses_do_request(request)
    pedidos     = _zcp015_pedidos_do_request(request)
    if exercicio:   qs = qs.filter(data_pesagem__year=int(exercicio))
    # `__in` cobre os dois casos: um mês só é uma lista de um elemento, e o SQL
    # resultante é o mesmo plano de execução.
    if meses:       qs = qs.filter(data_pesagem__month__in=meses)
    if data_inicio: qs = qs.filter(data_pesagem__gte=data_inicio)
    if data_fim:    qs = qs.filter(data_pesagem__lte=data_fim)
    if pedidos is not None:
        qs = qs.filter(contrato_compra__in=pedidos)   # lista vazia → nada
    return qs


@api_view(["GET"])
def zcp015_contagem_mes(request):
    """Conta lançamentos ZCP015 filtrando pela Dt. Pesagem Inicial (data_pesagem) —
    por mês/ano ou por período — e/ou por pedido (ver `_zcp015_filtrar`).
    Com `pedidos`, devolve também a contagem de cada um e os não encontrados,
    para a confirmação mostrar o que vai sair."""
    from django.db.models import Count, Max, Sum
    qs = _zcp015_filtrar(ZCP015Lancamento.objects.all(), request)
    pedidos = _zcp015_pedidos_do_request(request)
    if pedidos is None:
        return Response({"total": qs.count()})
    por_pedido = {
        r["contrato_compra"]: {"pedido": r["contrato_compra"], "linhas": r["n"],
                               "volume": round(r["vol"] or 0, 3),
                               "fornecedor": r["forn"] or ""}
        for r in qs.values("contrato_compra").annotate(
            n=Count("id"), vol=Sum("volume_m3"), forn=Max("nome_fornecedor"))
    }
    return Response({
        "total":          sum(p["linhas"] for p in por_pedido.values()),
        "por_pedido":     [por_pedido[p] for p in pedidos if p in por_pedido],
        "nao_encontrados": [p for p in pedidos if p not in por_pedido],
    })


@api_view(["DELETE"])
@em_segundo_plano("ZCP015", "remover")
@trava_operacao("import_zcp015")   # mesma trava da importação: não corre junto com a suíte
def zcp015_limpar(request):
    """Remove lançamentos ZCP015 do banco, filtrando pela Dt. Pesagem Inicial
    (data_pesagem). Filtros opcionais: ?exercicio=YYYY&periodo=MM, ou
    ?data_inicio=YYYY-MM-DD&data_fim=YYYY-MM-DD (ver `_zcp015_filtrar`)."""
    exercicio   = request.GET.get("exercicio")
    periodo     = request.GET.get("periodo")
    data_inicio = request.GET.get("data_inicio")
    data_fim    = request.GET.get("data_fim")

    # `periodo` passou a aceitar vários meses em _zcp015_filtrar, mas aqui NÃO:
    # esta rota APAGA. Ganhar alcance de varredura sem ninguém pedir é como um
    # "limpar agosto" vira "limpar o semestre" por um parâmetro malformado.
    # Quem precisar apagar vários meses chama a rota uma vez por mês.
    if len(meses_do_request(request)) > 1:
        return Response(
            {"detail": "Informe um mês por vez para limpar (periodo=MM)."},
            status=400)

    # `pedidos=` presente mas sem nenhum número válido: recusa em vez de seguir
    # sem esse filtro (o que, sem os outros, apagaria a base inteira).
    pedidos = _zcp015_pedidos_do_request(request)
    if pedidos is not None and not pedidos:
        return Response({"detail": "Nenhum número de pedido válido informado."}, status=400)

    qs = _zcp015_filtrar(ZCP015Lancamento.objects.all(), request)
    total, _ = apagar_em_lotes(qs)
    cache.clear()  # ver comentário em core/views/kob1.py::importar
    return Response({
        "removidos": total,
        "exercicio": exercicio or "todos",
        "periodo":   periodo or "todos",
        "data_inicio": data_inicio or None,
        "data_fim":    data_fim or None,
        "pedidos":     pedidos,
    })


@api_view(["GET"])
def zsd033n_progresso(request):
    total = _zsd033n_progress["total"]
    done  = _zsd033n_progress["done"]
    pct   = round(done / total * 100, 1) if total > 0 else 0
    return Response({**_zsd033n_progress, "pct": pct})


def importar_zsd033n(fonte, origem):
    """Importa um export da ZSD033N (`fonte`: caminho ou arquivo aberto). Usada
    pela tela e pela suíte de atualização das bases. Levanta ErroImportacao."""
    global _zsd033n_progress
    _zsd033n_progress = {"fase": "lendo", "total": 0, "done": 0}
    t0 = time.time()
    try:
        df_raw = pd.read_excel(fonte)
    except PermissionError:
        _zsd033n_progress["fase"] = "erro"
        raise ErroImportacao("Arquivo em uso — feche-o no Excel e tente de novo.")
    except Exception as e:
        _zsd033n_progress["fase"] = "erro"
        raise ErroImportacao(f"Erro ao ler arquivo: {e}")
    if df_raw.empty:
        _zsd033n_progress["fase"] = "erro"
        raise ErroImportacao("Arquivo vazio")

    _zsd033n_progress["fase"] = "normalizando"
    df = _normalizar_zsd033n(df_raw)
    avisos = _avisos_chave_zsd033n(df)
    if "nr_romaneio" not in df.columns:
        _zsd033n_progress["fase"] = "erro"
        encontradas = ", ".join(str(c) for c in df_raw.columns[:15])
        raise ErroImportacao(f"Coluna 'Romaneio' não encontrada. Colunas no arquivo: {encontradas}")

    try:
        inseridos, atualizados, iguais = _upsert_zsd033n(df)
    except Exception as e:
        import traceback
        _zsd033n_progress["fase"] = "erro"
        raise ErroImportacao(f"Erro ao gravar: {e}", status=500, trace=traceback.format_exc())

    duracao = round(time.time() - t0, 2)
    ZSD033NImportLog.objects.create(
        nome_arquivo=origem[:200], total_lidas=len(df_raw),
        inseridas=inseridos, atualizadas=atualizados,
        ignoradas=len(df_raw)-len(df), duracao_segundos=duracao,
    )
    cache.clear()  # ver comentário em core/views/kob1.py::importar
    return {"total_lidas": len(df_raw), "inseridas": inseridos,
            "atualizadas": atualizados, "sem_alteracao": iguais,
            "ignoradas": len(df_raw)-len(df),
            "duracao_segundos": duracao, "avisos": avisos}


@api_view(["POST"])
@parser_classes([MultiPartParser])
@em_segundo_plano("ZSD033N", "importar")
@trava_operacao("import_zsd033n")
def zsd033n_importar(request):
    arq = request.FILES.get("arquivo")
    if not arq:
        return Response({"detail": "Arquivo não enviado"}, status=400)
    try:
        return Response(importar_zsd033n(io.BytesIO(arq.read()), arq.name))
    except ErroImportacao as e:
        return _resposta_erro(e)


@api_view(["GET"])
def zsd033n_historico(request):
    from django.db.models import Count, Max, Min
    stats = ZSD033NLancamento.objects.aggregate(
        total=Count("id"), ultimo=Max("importado_em"),
        ex_min=Min("exercicio"), ex_max=Max("exercicio"))
    logs = ZSD033NImportLog.objects.all()[:10]
    return Response({
        # A última IMPORTAÇÃO (o log): a linha que não mudou não ganha
        # importado_em novo (ver _so_alteradas).
        "total_registros": stats["total"] or 0,
        "ultimo_import": logs[0].importado_em if logs else stats["ultimo"],
        "exercicio_min": stats["ex_min"], "exercicio_max": stats["ex_max"],
        "imports_recentes": [{"id":l.id,"nome_arquivo":l.nome_arquivo,"total_lidas":l.total_lidas,
            "inseridas":l.inseridas,"atualizadas":l.atualizadas,"ignoradas":l.ignoradas,
            "duracao_segundos":l.duracao_segundos,
            "importado_em":l.importado_em.isoformat() if l.importado_em else None} for l in logs],
    })


def _zsd033n_filtrar(qs, request):
    """Filtros opcionais pela Data documento (data_documento): por mês/ano
    (?exercicio=YYYY&periodo=MM) ou por período (?data_inicio=YYYY-MM-DD&
    data_fim=YYYY-MM-DD) — pode combinar os dois grupos de filtro.

    Usa data_documento direto, não os campos exercicio/periodo (cache
    denormalizado preenchido na importação), pelo mesmo motivo de
    `_zcp015_filtrar`: não depender de eles estarem sincronizados."""
    exercicio   = request.GET.get("exercicio")
    periodo     = request.GET.get("periodo")
    data_inicio = request.GET.get("data_inicio")
    data_fim    = request.GET.get("data_fim")
    if exercicio:   qs = qs.filter(data_documento__year=int(exercicio))
    if periodo:     qs = qs.filter(data_documento__month=int(periodo))
    if data_inicio: qs = qs.filter(data_documento__gte=data_inicio)
    if data_fim:    qs = qs.filter(data_documento__lte=data_fim)
    return qs


@api_view(["GET"])
def zsd033n_contagem_mes(request):
    """Conta lançamentos ZSD033N filtrando pela Data documento (data_documento)
    — por mês/ano ou por período (ver `_zsd033n_filtrar`)."""
    qs = _zsd033n_filtrar(ZSD033NLancamento.objects.all(), request)
    return Response({"total": qs.count()})


@api_view(["DELETE"])
@em_segundo_plano("ZSD033N", "remover")
@trava_operacao("import_zsd033n")  # mesma trava da importação: não corre junto com a suíte
def zsd033n_limpar(request):
    """Remove lançamentos ZSD033N do banco, filtrando pela Data documento
    (data_documento). Filtros opcionais: ?exercicio=YYYY&periodo=MM, ou
    ?data_inicio=YYYY-MM-DD&data_fim=YYYY-MM-DD (ver `_zsd033n_filtrar`).
    Sem nenhum filtro, esvazia a tabela inteira."""
    exercicio   = request.GET.get("exercicio")
    periodo     = request.GET.get("periodo")
    data_inicio = request.GET.get("data_inicio")
    data_fim    = request.GET.get("data_fim")
    qs = _zsd033n_filtrar(ZSD033NLancamento.objects.all(), request)
    total, _ = apagar_em_lotes(qs)
    cache.clear()  # ver comentário em core/views/kob1.py::importar
    return Response({
        "removidos": total,
        "exercicio": exercicio or "todos",
        "periodo":   periodo or "todos",
        "data_inicio": data_inicio or None,
        "data_fim":    data_fim or None,
    })


@api_view(["GET"])
def zcp015_volumes_por_pedido(request):
    """
    Agrega ZCP015Lancamento por pedido (contrato_compra == PedidoFilho.numero_pedido):
    volume entregue (coluna SAP "Quantidade"), volume faturado (coluna SAP
    "Peso na Nota Fiscal", mapeada como peso_nota_fiscal — apesar do nome, na
    mesma escala de m³/Quantidade, não de peso em kg; não confundir com
    peso_liquido, usado em cálculos de tarifa de frete por kg) e valor
    faturado em R$ (coluna SAP "Valor total", mapeada como valor_total).

    Aceita os mesmos filtros de período de `_zcp015_filtrar` (por
    Dt. Pesagem Inicial): ?exercicio=YYYY&periodo=MM ou
    ?data_inicio=YYYY-MM-DD&data_fim=YYYY-MM-DD.

    Cacheada (chave inclui os filtros — Projeção de Compra chama sem
    nenhum, Gestão de Custos de Compra chama com exercicio/periodo, os dois
    precisam de entradas de cache separadas).
    """
    from django.db.models import Sum

    key = _cache_key(
        "zcp015_vol_pedido",
        request.GET.get("exercicio") or "",
        request.GET.get("periodo") or "",
        request.GET.get("data_inicio") or "",
        request.GET.get("data_fim") or "",
    )
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)

    rows = (_zcp015_filtrar(ZCP015Lancamento.objects.all(), request)
            .values("contrato_compra")
            .annotate(volume_entregue=Sum("volume_m3"), peso_faturado=Sum("peso_nota_fiscal"),
                      valor_faturado=Sum("valor_total")))
    resultado = [
        {
            "numero_pedido":  r["contrato_compra"],
            "volume_entregue": r["volume_entregue"] or 0,
            "peso_faturado":   r["peso_faturado"] or 0,
            "valor_faturado":  r["valor_faturado"] or 0,
        }
        for r in rows
    ]
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return Response(resultado)


@api_view(["GET"])
def zcp015_volumes_por_pedido_mes(request):
    """
    Como zcp015_volumes_por_pedido, mas quebrado também por mês/ano da Dt.
    Pesagem Inicial (data_pesagem) — usado pela quebra por mês da aba
    Bonificação de Gestão de Contratos, pra montar o subtotal de cada mês
    (por filial/pedido) dentro do histórico ou do mês filtrado. Aceita os
    mesmos filtros de período de `_zcp015_filtrar`.

    Cacheada (mesmo padrão/motivo de zcp015_volumes_por_pedido — chave
    inclui os filtros).
    """
    from django.db.models import Sum
    from django.db.models.functions import ExtractMonth, ExtractYear

    key = _cache_key(
        "zcp015_vol_pedido_mes_v2",  # v2: sem linhas sem Dt. Pesagem
        request.GET.get("exercicio") or "",
        request.GET.get("periodo") or "",
        request.GET.get("data_inicio") or "",
        request.GET.get("data_fim") or "",
    )
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)

    # Sem Dt. Pesagem não há mês (ver entregue_por_contrato_filial_e_mes_filtrado).
    rows = (_zcp015_filtrar(ZCP015Lancamento.objects.filter(data_pesagem__isnull=False), request)
            .annotate(mes=ExtractMonth("data_pesagem"), ano=ExtractYear("data_pesagem"))
            .values("contrato_compra", "mes", "ano")
            .annotate(volume_entregue=Sum("volume_m3"), peso_faturado=Sum("peso_nota_fiscal"),
                      valor_faturado=Sum("valor_total")))
    resultado = [
        {
            "numero_pedido":   r["contrato_compra"],
            "mes": r["mes"], "ano": r["ano"],
            "volume_entregue": r["volume_entregue"] or 0,
            "peso_faturado":   r["peso_faturado"] or 0,
            "valor_faturado":  r["valor_faturado"] or 0,
        }
        for r in rows
    ]
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return Response(resultado)


@api_view(["GET"])
def zcp015_recebimento_diario(request):
    """
    Agrega ZCP015Lancamento por filial/material/fornecedor/fazenda/dia da Dt.
    Pesagem Inicial (data_pesagem) — usado pela aba "Recebimento Diário" de
    Gestão de Contratos (pivot Filial > Material > Fornecedor, com uma coluna
    por dia do mês). Exige um mês/ano específico (?exercicio=YYYY&periodo=MM,
    ver `_zcp015_filtrar`) — sem isso as colunas de dia não fazem sentido;
    quem chama é responsável por garantir isso (a tela não deixa "Todos os
    meses"/"Todos os anos" nesta aba). Aceita também ?material=<codigo>,
    ?grupo=<grupo de MaterialConversao> e ?filial=<código do centro>.

    Fazenda e Fornecedor vêm de contrato_compra (= PedidoFilho.numero_pedido)
    → Contrato.fazenda / Contrato.fornecedor.nome (cadastro), não do
    nome_fornecedor bruto importado no romaneio SAP — mesmo join de
    core/views/analises.py::analise_zcp015 (JUR) — por isso a agregação no
    banco é feita por pedido (contrato_compra) e só depois reagrupada em
    Python por fazenda/fornecedor, já que um mesmo fornecedor pode ter
    pedidos de fazendas diferentes num mesmo dia. Preferir o nome cadastrado
    também evita variações do nome do fornecedor entre importações do SAP
    (espaço/maiúscula diferente etc.) virarem linhas separadas na tela.

    Sem PedidoFilho cadastrado pro pedido (ver "sem_cadastro" abaixo), cai
    pro nome_fornecedor/bp_fornecedor brutos do romaneio — é a única fonte
    disponível nesse caso.

    Cada linha do resultado também traz "sem_cadastro": true quando o
    contrato_compra do romaneio (ou a ausência dele) não bate com nenhum
    PedidoFilho cadastrado em Contratos — chegada física registrada no SAP
    sem contrato correspondente no sistema, sinalizada na tela "Recebimento
    Diário" pra o usuário ir cadastrar o pedido/contrato faltante.

    Devolve `{"linhas": [...], "projecao": [...]}`:

      * `linhas` — o entregue, uma entrada por filial/material/fornecedor/
        fazenda/DIA (+ "sem_cadastro"), como descrito acima;
      * `projecao` — o volume PROJETADO do mês (`Projecao.volume_m3`) somado na
        mesma chave de linha, MENOS o dia: {filial, material, fornecedor,
        fazenda, volume}. Alimenta as colunas "PLANO Und. Bruta"/"PLANO Eq.
        Eucalipto" da aba. Fornecedor com plano e nenhuma entrega aparece
        só aqui — a tela cria a linha com os dias vazios, que é justamente o
        caso invisível antes desta coluna existir.

    Cacheada (mesmo padrão de zcp015_volumes_por_pedido) — chave inclui
    todos os filtros aceitos (período + material/grupo/filial), já que
    trocar qualquer um deles muda o resultado.
    """
    from django.db.models import Sum
    from django.db.models.functions import ExtractDay
    from core.models import MaterialConversao, PedidoFilho, Projecao, ProjecaoFechamento

    material  = request.GET.get("material")
    grupo     = request.GET.get("grupo")
    filial    = request.GET.get("filial")
    exercicio = request.GET.get("exercicio")
    periodo   = request.GET.get("periodo")

    # _v5: `projecao` ganhou "fechamento" (a projeção de fechamento digitada,
    # 04/12/2026) — sem o bump o cache em disco devolveria a lista sem ela.
    #
    # _v4: linhas só de faturado (volume 0) deixaram de sair em `linhas` — sem
    # o bump o cache em disco continuaria devolvendo essas linhas vazias.
    #
    # _v3: bump proposital do prefixo, pelo mesmo motivo do _v2 (abaixo) — mas
    # agora o que mudou é a FORMA do payload: era uma lista de linhas, virou
    # {"linhas": [...], "projecao": [...]}. Sem o bump, quem já abriu a aba
    # receberia a lista antiga gravada em disco e o front leria `.linhas` de um
    # array (undefined) — tela branca.
    #
    # _v2: antes daquela versão a chave cacheava o fornecedor bruto do ZCP015
    # (nome_fornecedor/bp_fornecedor); mudar só a lógica não invalidaria
    # entradas já gravadas em disco (TTL=None, ver topo do arquivo), então quem
    # já tivesse aberto "Recebimento Diário" continuaria vendo o nome antigo
    # até algum cache.clear() alheio (import/edição de Contrato/Pedido) — o
    # bump força recálculo imediato.
    key = _cache_key(
        "zcp015_recebimento_diario_v5",
        exercicio or "",
        periodo or "",
        request.GET.get("data_inicio") or "",
        request.GET.get("data_fim") or "",
        material or "", grupo or "", filial or "",
    )
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)

    # Códigos do grupo resolvidos uma vez: servem ao lado entregue (abaixo) e
    # ao lado projetado (mais adiante), que têm de recortar igual.
    codigos = (list(MaterialConversao.objects.filter(grupo=grupo)
                    .values_list("codigo", flat=True)) if grupo else None)

    qs = _zcp015_filtrar(ZCP015Lancamento.objects.all(), request)
    if material:
        qs = qs.filter(material_codigo=material)
    if codigos is not None:
        qs = qs.filter(material_codigo__in=codigos)
    if filial:
        qs = qs.filter(filial_destino=filial)

    rows = list(qs
        .annotate(dia=ExtractDay("data_pesagem"))
        .values("filial_destino", "material_codigo", "bp_fornecedor", "nome_fornecedor",
                "contrato_compra", "dia")
        .annotate(volume=Sum("volume_m3")))

    pedidos = {r["contrato_compra"] for r in rows if r["contrato_compra"]}
    cadastro_map = {}  # numero_pedido -> (fazenda, fornecedor_nome_cadastrado)
    if pedidos:
        for pf in PedidoFilho.objects.filter(numero_pedido__in=pedidos).select_related("contrato__fornecedor"):
            cadastro_map[pf.numero_pedido] = (pf.contrato.fazenda or "", pf.contrato.fornecedor.nome)
    cadastrados = set(cadastro_map.keys())

    agregados = {}
    for r in rows:
        pedido_num = r["contrato_compra"]
        # Romaneio referencia um pedido (contrato_compra) sem PedidoFilho
        # cadastrado em Contratos — inclui também contrato_compra vazio
        # (nunca está em `cadastrados`, que só tem pedidos não-vazios). Entra
        # na chave de agregação (não só como campo do resultado) pra não
        # misturar, na mesma linha, volume de pedidos cadastrados (fazenda/
        # fornecedor do cadastro) com volume de pedidos sem cadastro nenhum.
        sem_cadastro = pedido_num not in cadastrados
        fazenda_, fornecedor_cadastro = cadastro_map.get(pedido_num, ("", None))
        fornecedor_nome = fornecedor_cadastro or r["nome_fornecedor"] or r["bp_fornecedor"] or "—"
        chave = (
            r["filial_destino"] or "",
            r["material_codigo"] or "",
            fornecedor_nome,
            fazenda_,
            r["dia"],
            sem_cadastro,
        )
        agregados[chave] = agregados.get(chave, 0.0) + (r["volume"] or 0.0)

    # Só chave com volume RECEBIDO de fato. O ZCP015 traz faturamento sem
    # entrada física (nota de complemento etc., Quantidade zerada — ver
    # zcp015_transportadoras_por_pedido); cada uma viraria uma linha de
    # fornecedor com os dias todos vazios. A aba mostra quem tem realizado e/ou
    # plano — só faturado não entra. Filtra DEPOIS de somar, como a projeção
    # abaixo, para não perder estorno que anula entrada do mesmo dia.
    resultado = [
        {
            "filial": filial_, "material": material_, "fornecedor": fornecedor_,
            "fazenda": fazenda_, "dia": dia_, "volume": volume,
            "sem_cadastro": sem_cadastro_,
        }
        for (filial_, material_, fornecedor_, fazenda_, dia_, sem_cadastro_), volume in agregados.items()
        if volume
    ]

    # ── Projeção do mês, na MESMA chave de linha do entregue ─────────────────
    # Projeção é mensal (Projecao é por pedido_filho/ano/mes — sem dia), então
    # não vira coluna de dia: soma no total do mês, ao lado dos dois totais de
    # entregue. Sem mês/ano definido não faz sentido nenhum (a aba nunca manda
    # "todos", ver docstring), e aí sai vazia.
    #
    # Três pontos não óbvios:
    #
    # * `volume_m3` CRU, sem a regra de _volEfetivo: é o mesmo campo que a
    #   fonte canônica lê (core/views/projecoes.py::_custo_mes_pedido,
    #   `vol = proj_map.get((p.id, mes, ano), 0.0)`), então isto é consumo da
    #   fonte única, não uma segunda implementação. Em mês FECHADO a coluna
    #   NÃO troca para o realizado — o objetivo aqui é comparar projetado ×
    #   recebido, e trocar apagaria a comparação justo no mês fechado.
    # * A filial da projeção é `PedidoFilho.filial`; a do entregue é
    #   `ZCP015Lancamento.filial_destino`, e esta view nunca validou uma contra
    #   a outra (o join acima não filtra filial). Romaneio recebido num centro
    #   diferente do da projeção dele cai em DUAS linhas — é dado, não bug de
    #   tela.
    # * `Projecao` direto, sem passar por `ProjecaoGrade`: projeção gravada é
    #   volume projetado, esteja o pedido marcado na grade ou não — mesmo
    #   universo dos `proj_map` de projecoes.py/analises.py.
    projecao = []
    if periodo and exercicio:
        proj_qs = (Projecao.objects
                   .filter(mes=int(periodo), ano=int(exercicio))
                   .select_related("pedido_filho__contrato__fornecedor"))
        if material:
            proj_qs = proj_qs.filter(pedido_filho__contrato__material_codigo=material)
        if codigos is not None:
            proj_qs = proj_qs.filter(pedido_filho__contrato__material_codigo__in=codigos)
        if filial:
            proj_qs = proj_qs.filter(pedido_filho__filial=filial)

        agg_proj = {}
        for p in proj_qs:
            c = p.pedido_filho.contrato
            chave = (
                p.pedido_filho.filial or "",
                c.material_codigo or "",
                c.fornecedor.nome,
                c.fazenda or "",
            )
            agg_proj[chave] = agg_proj.get(chave, 0.0) + (p.volume_m3 or 0.0)
        # Só chave com volume de fato. Projeção gravada com 0 é o normal, não a
        # exceção: em 08/2026 são 95 das 159 linhas de `Projecao` (mês tocado
        # pela grade e depois zerado, ou pedido criado e nunca projetado). Cada
        # uma viraria uma linha vazia na tela — dias em branco e projeção "—" —
        # porque a tela cria linha para quem só tem projeção. Somar antes de
        # filtrar também cobre o caso de duas projeções que se anulam.
        # "Projeção de fechamento" digitada na Projeção de Compra
        # (ProjecaoFechamento), na mesma chave e com os mesmos filtros. None =
        # ninguém digitou: a tela usa a conta de sempre para essa linha.
        fech_qs = (ProjecaoFechamento.objects
                   .filter(mes=int(periodo), ano=int(exercicio))
                   .select_related("pedido_filho__contrato__fornecedor"))
        if material:
            fech_qs = fech_qs.filter(pedido_filho__contrato__material_codigo=material)
        if codigos is not None:
            fech_qs = fech_qs.filter(pedido_filho__contrato__material_codigo__in=codigos)
        if filial:
            fech_qs = fech_qs.filter(pedido_filho__filial=filial)
        agg_fech = {}
        for pf in fech_qs:
            c = pf.pedido_filho.contrato
            chave = (pf.pedido_filho.filial or "", c.material_codigo or "", c.fornecedor.nome, c.fazenda or "")
            agg_fech[chave] = agg_fech.get(chave, 0.0) + (pf.volume_m3 or 0.0)

        projecao = [
            {"filial": f, "material": m, "fornecedor": forn, "fazenda": faz,
             "volume": agg_proj.get((f, m, forn, faz), 0.0), "fechamento": agg_fech.get((f, m, forn, faz))}
            for (f, m, forn, faz) in sorted(set(agg_proj) | set(agg_fech))
            if agg_proj.get((f, m, forn, faz)) or (f, m, forn, faz) in agg_fech
        ]

    payload = {"linhas": resultado, "projecao": projecao}
    cache.set(key, payload, CACHE_TTL_SEGUNDOS)
    return Response(payload)


@api_view(["GET"])
def zcp015_transportadoras_por_pedido(request):
    """
    Agrega ZCP015Lancamento por pedido + transportadora (contrato_compra,
    bp_transportador, nome_transportador): volume entregue (Quantidade),
    volume faturado (Peso na Nota Fiscal) e valor de frete faturado —
    diferente de zcp015_volumes_por_pedido, aqui o valor vem da coluna SAP
    "Valor do Frete Bruto" (valor_frete_bruto), não de "Valor total": é o
    valor pago à transportadora pelo frete, não o valor do material.

    NÃO descarta linhas sem bp_transportador (o ZCP015 tem faturamento sem
    romaneio de entrada — nota de complemento etc., que vem com romaneio "0",
    Quantidade zerada e transportadora em branco). Elas saem num grupo de bp
    vazio, rotulado "(sem transportadora)" pelo relatório. Descartá-las fazia
    a soma das transportadoras de um pedido não fechar com o total do próprio
    pedido, que vem de zcp015_volumes_por_pedido e nunca filtrou nada.

    Aceita os mesmos filtros de período de `_zcp015_filtrar` (ver
    zcp015_volumes_por_pedido).

    Cacheada — junto com zcp015_notas_fiscais_por_pedido, é a consulta mais
    pesada da aba Faturamento (ver comentário em
    frontend/src/screens/gestao_contratos.js::_gcCarregarZcp015Periodo),
    disparada a cada troca de filtro de período.
    """
    from django.db.models import Count, Sum

    key = _cache_key(
        "zcp015_transp_pedido",
        request.GET.get("exercicio") or "",
        request.GET.get("periodo") or "",
        request.GET.get("data_inicio") or "",
        request.GET.get("data_fim") or "",
    )
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)

    rows = (_zcp015_filtrar(ZCP015Lancamento.objects.all(), request)
            .values("contrato_compra", "bp_transportador", "nome_transportador")
            .annotate(volume_entregue=Sum("volume_m3"), peso_faturado=Sum("peso_nota_fiscal"),
                      valor_frete_faturado=Sum("valor_frete_bruto"), linhas=Count("id")))

    # Consolida por (pedido, BP) — o nome NÃO entra na chave. O mesmo BP chega
    # do SAP com mais de uma grafia ("AMARAL PRESTADORA DE SERVICOS E" e
    # "... E TRA"), e agrupar por nome rachava a transportadora em duas linhas
    # enquanto zcp015_notas_fiscais_por_pedido, que agrupa só por BP, devolvia
    # um bloco único: o relatório pendurava TODAS as notas do BP embaixo de
    # CADA uma das linhas, duplicando-as e deixando cada subtotal menor que as
    # notas listadas abaixo dele. Chaves iguais dos dois lados, um bloco só.
    # None e "" também colapsam na mesma chave (ver comentário do rótulo
    # "(sem transportadora)" em relatorio_faturamento::TransportadoraNo).
    grupos = {}
    for r in rows:
        chave = (r["contrato_compra"], r["bp_transportador"] or "")
        g = grupos.get(chave)
        if g is None:
            g = grupos[chave] = {
                "numero_pedido":      r["contrato_compra"],
                "bp_transportador":   chave[1],
                "nome_transportador": "",
                "volume_entregue":    0,
                "peso_faturado":      0,
                "valor_frete_faturado": 0,
                "_linhas_do_nome":    0,
            }
        g["volume_entregue"]      += r["volume_entregue"] or 0
        g["peso_faturado"]        += r["peso_faturado"] or 0
        g["valor_frete_faturado"] += r["valor_frete_faturado"] or 0
        # Grafia vencedora: a que aparece em mais lançamentos (desempate pelo
        # próprio nome, pra resposta não variar entre execuções).
        nome = r["nome_transportador"] or ""
        if nome and (r["linhas"], nome) > (g["_linhas_do_nome"], g["nome_transportador"]):
            g["nome_transportador"] = nome
            g["_linhas_do_nome"]    = r["linhas"]

    resultado = []
    for g in grupos.values():
        g.pop("_linhas_do_nome")
        resultado.append(g)
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return Response(resultado)


@api_view(["GET"])
def zcp015_notas_fiscais_por_pedido(request):
    """
    Agrega ZCP015Lancamento por pedido + transportadora + nota fiscal
    (contrato_compra, bp_transportador, nr_nota_fiscal): volume entregue
    (Quantidade), volume faturado (Peso na Nota Fiscal) e a data de pesagem
    (col SAP "Dt. Pesagem Inicial", campo data_pesagem) — nível mais fino de
    detalhe, dentro do breakdown por transportadora (ver
    zcp015_transportadoras_por_pedido). Usa Min(data_pesagem) pro caso raro
    de duas linhas com a mesma nota fiscal terem datas de pesagem diferentes.

    Como em zcp015_transportadoras_por_pedido, não descarta linha por
    bp_transportador nem por nr_nota_fiscal em branco: o subtotal de cada
    transportadora tem que fechar com as notas listadas abaixo dele.

    Aceita os mesmos filtros de período de `_zcp015_filtrar` (ver
    zcp015_volumes_por_pedido).

    Cacheada — a mais fina granularidade das 3 consultas da aba Faturamento
    (ver comentário em zcp015_transportadoras_por_pedido).
    """
    from django.db.models import Sum, Min

    key = _cache_key(
        "zcp015_notas_pedido",
        request.GET.get("exercicio") or "",
        request.GET.get("periodo") or "",
        request.GET.get("data_inicio") or "",
        request.GET.get("data_fim") or "",
    )
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)

    rows = (_zcp015_filtrar(ZCP015Lancamento.objects.all(), request)
            .values("contrato_compra", "bp_transportador", "nr_nota_fiscal")
            .annotate(volume_entregue=Sum("volume_m3"), peso_faturado=Sum("peso_nota_fiscal"),
                      data_pesagem=Min("data_pesagem")))
    resultado = [
        {
            "numero_pedido":    r["contrato_compra"],
            "bp_transportador": r["bp_transportador"],
            "nr_nota_fiscal":   r["nr_nota_fiscal"],
            "volume_entregue":  r["volume_entregue"] or 0,
            "peso_faturado":    r["peso_faturado"] or 0,
            "data_pesagem":     r["data_pesagem"].isoformat() if r["data_pesagem"] else None,
        }
        for r in rows
    ]
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return Response(resultado)


def entregue_por_contrato_e_filial_id():
    """
    Como entregue_por_contrato_id, mas aberto por filial:
    dict[contrato_id][filial] = volume entregue (ZCP015, histórico completo).

    Existe para o vínculo de filiais da bonificação
    (Contrato.filiais_bonificacao): FIM_CONTRATO e VOLUME_ACUMULADO precisam
    somar só as filiais vinculadas, e o mapa por contrato já tinha colapsado
    essa dimensão.

    Somar as filiais de um contrato devolve EXATAMENTE
    entregue_por_contrato_id — as duas partem do mesmo dict
    numero_pedido -> pedido, que colapsa números repetidos do mesmo jeito; só
    muda o nível de agregação. Daí a de contrato ser DERIVADA desta em vez de
    fazer a própria query: duas queries independentes divergiriam no primeiro
    ajuste e ninguém notaria.
    """
    from django.db.models import Sum
    from core.models import PedidoFilho

    key = "entregue_por_contrato_e_filial_id"
    cached = cache.get(key)
    if cached is not None:
        return cached

    ped_to_alvo = {
        numero: (cid, filial)
        for numero, cid, filial in PedidoFilho.objects
        .exclude(numero_pedido__isnull=True).exclude(numero_pedido="")
        .values_list("numero_pedido", "contrato_id", "filial")
    }
    volumes = (ZCP015Lancamento.objects
               .values("contrato_compra")
               .annotate(v=Sum("volume_m3")))
    resultado = {}
    for row in volumes:
        alvo = ped_to_alvo.get(row["contrato_compra"])
        if not alvo:
            continue
        cid, filial = alvo
        por_filial = resultado.setdefault(cid, {})
        por_filial[filial or ""] = por_filial.get(filial or "", 0) + (row["v"] or 0)

    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


def entregue_por_contrato_id():
    """
    Soma volume_m3 do ZCP015 por Contrato.id (via PedidoFilho.numero_pedido ==
    ZCP015Lancamento.contrato_compra), somando os pedidos filhos de TODAS as
    filiais — para que o Saldo do contrato não varie com filtro de Filial.

    Sem argumentos (agrega a tabela toda, ~170 mil linhas) — chamada uma vez
    por contrato com bônus Fim de Contrato/Volume Acumulado (ver
    bonus_engine.py), então cacheada com chave fixa.

    Derivada de entregue_por_contrato_e_filial_id (ver o porquê lá).
    """
    key = "entregue_por_contrato_id"
    cached = cache.get(key)
    if cached is not None:
        return cached

    resultado = {cid: sum(por_filial.values())
                 for cid, por_filial in entregue_por_contrato_e_filial_id().items()}

    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


def entregue_por_contrato():
    """Como entregue_por_contrato_id, mas chaveado por Contrato.numero_contrato (para a API)."""
    from core.models import Contrato

    por_id = entregue_por_contrato_id()
    cid_to_numero = dict(Contrato.objects.values_list("id", "numero_contrato"))
    resultado = {}
    for cid, v in por_id.items():
        numero_contrato = cid_to_numero.get(cid)
        if not numero_contrato:
            continue
        resultado[numero_contrato] = resultado.get(numero_contrato, 0) + v
    return resultado


@api_view(["GET"])
def zcp015_volumes_por_contrato(request):
    return Response(entregue_por_contrato())


def entregue_por_contrato_filial_e_mes_filtrado(request):
    """
    Como entregue_por_contrato_e_mes_filtrado, mas com a filial na chave:
    dict[(contrato_id, filial, mes, ano)] = volume.

    Base do vínculo de filiais da bonificação (Contrato.filiais_bonificacao):
    colapsar esta chave somando só as filiais vinculadas é o que restringe o
    bônus "calculado" sem que nenhum consumidor de bonus_calculado precise
    saber que o vínculo existe (ver bonus_engine.py::entregue_mensal_do_contrato).

    Somar TODAS as filiais reproduz exatamente o mapa da função por contrato,
    que é derivada desta — mesmo motivo de entregue_por_contrato_e_filial_id.
    """
    from django.db.models import Sum
    from django.db.models.functions import ExtractMonth, ExtractYear
    from core.models import PedidoFilho

    key = _cache_key(
        "entregue_por_contrato_filial_e_mes_v2",  # v2: sem linhas sem Dt. Pesagem
        request.GET.get("exercicio") or "",
        request.GET.get("periodo") or "",
        request.GET.get("data_inicio") or "",
        request.GET.get("data_fim") or "",
    )
    cached = cache.get(key)
    if cached is not None:
        return cached

    ped_to_alvo = {
        numero: (cid, filial)
        for numero, cid, filial in PedidoFilho.objects
        .exclude(numero_pedido__isnull=True).exclude(numero_pedido="")
        .values_list("numero_pedido", "contrato_id", "filial")
    }
    # Sem Dt. Pesagem não há mês: a chave sairia (…, None, None) e quebraria a
    # ordenação cronológica do bônus (bonus_engine._meses_do_contrato). São
    # as notas só de valor (romaneio "0") e romaneios ainda sem pesagem.
    rows = (_zcp015_filtrar(ZCP015Lancamento.objects.filter(data_pesagem__isnull=False), request)
            .annotate(mes=ExtractMonth("data_pesagem"), ano=ExtractYear("data_pesagem"))
            .values("contrato_compra", "mes", "ano")
            .annotate(v=Sum("volume_m3")))
    resultado = {}
    for row in rows:
        alvo = ped_to_alvo.get(row["contrato_compra"])
        if not alvo:
            continue
        cid, filial = alvo
        chave = (cid, filial or "", row["mes"], row["ano"])
        resultado[chave] = resultado.get(chave, 0) + (row["v"] or 0)

    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


def entregue_por_contrato_e_mes_filtrado(request):
    """
    Como entregue_por_contrato_id, mas agrupado também por mês/ano da Dt.
    Pesagem Inicial (data_pesagem), e respeitando os mesmos filtros de
    período de `_zcp015_filtrar` (?exercicio=YYYY&periodo=MM ou
    ?data_inicio=&data_fim=) — sem filtro nenhum, agrega o histórico
    completo (mesmo resultado de antes).

    Usado por bonus_engine.py::calcular_bonus_calculado: MENSAL e
    VOLUME_ACUMULADO precisam do volume entregue mês a mês (não só o total)
    pra saber em que mês(es) a condição foi atingida; FIM_CONTRATO deriva o
    total somando os valores deste mapa. O filtro de período faz o "Bônus
    Calculado" da aba Bonificação acompanhar o mesmo Mês/Ano (Pesagem)
    selecionado no resto da tela, em vez de sempre olhar o histórico todo.

    Cacheada com chave incluindo os filtros (mesmo padrão de
    zcp015_volumes_por_pedido) — sem filtro, a chave fica igual à de antes.

    Derivada de entregue_por_contrato_filial_e_mes_filtrado (ver o porquê lá).
    """
    key = _cache_key(
        "entregue_por_contrato_e_mes",
        request.GET.get("exercicio") or "",
        request.GET.get("periodo") or "",
        request.GET.get("data_inicio") or "",
        request.GET.get("data_fim") or "",
    )
    cached = cache.get(key)
    if cached is not None:
        return cached

    resultado = {}
    for (cid, _filial, mes, ano), vol in entregue_por_contrato_filial_e_mes_filtrado(request).items():
        chave = (cid, mes, ano)
        resultado[chave] = resultado.get(chave, 0) + vol

    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


def zcp015_entregue_por_pedido_mes(pids, meses_list):
    """
    Soma volume_m3 do ZCP015 por (pedido_filho_id, mes, ano) da Dt. Pesagem
    Inicial (data_pesagem) — para a linha "Entregue (ZCP015)" da Projeção de
    Compra, por destino/mês (contrato_compra == PedidoFilho.numero_pedido).
    Usa data_pesagem direto (não periodo/exercicio, que são só um cache
    denormalizado preenchido na importação) para não depender desses campos
    estarem sincronizados.

    Cacheada por (pids, meses_list) — mesma tabela ZCP015 (~170 mil linhas),
    recalculada hoje em toda requisição de Projeção de Compra/análises/bônus.
    """
    from django.db.models import Sum
    from django.db.models.functions import ExtractMonth, ExtractYear
    from core.models import PedidoFilho

    if not pids:
        return {}

    cache_key = _cache_key("zcp015_ped_mes", pids, meses_list)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    anos  = list({a for _, a in meses_list})
    meses = list({m for m, _ in meses_list})

    pids_por_numero = {}
    for pid, numero in (PedidoFilho.objects.filter(id__in=pids)
                        .exclude(numero_pedido__isnull=True).exclude(numero_pedido="")
                        .values_list("id", "numero_pedido")):
        pids_por_numero.setdefault(numero, []).append(pid)
    if not pids_por_numero:
        return {}

    rows = (ZCP015Lancamento.objects
            .filter(contrato_compra__in=pids_por_numero.keys(),
                    data_pesagem__isnull=False)
            .annotate(mes=ExtractMonth("data_pesagem"), ano=ExtractYear("data_pesagem"))
            .filter(mes__in=meses, ano__in=anos)
            .values("contrato_compra", "mes", "ano")
            .annotate(v=Sum("volume_m3")))
    resultado = {}
    for r in rows:
        for pid in pids_por_numero.get(r["contrato_compra"], []):
            k = (pid, r["mes"], r["ano"])
            resultado[k] = resultado.get(k, 0) + (r["v"] or 0)

    cache.set(cache_key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado
