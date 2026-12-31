from rest_framework.decorators import api_view
from rest_framework.response import Response
from core.utils_lock import trava_operacao
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from django.db.models import Q, Sum, Prefetch

import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date

from django.db import transaction
from django.utils import timezone

from core.db_router import alias_escrita
from core.models import (
    ContratoJUR, ContratoVenda, Fornecedor, Cliente,
    ZCP015Lancamento, ZSD033NLancamento, PedidoFilho, ContratoVendaIndu,
    FatorConversaoFlorestal, InventarioTalhao, SgfRomaneio, MaterialVenda, Filial,
    ApontamentoCampo,
)


class InventarioInvalido(Exception):
    pass


def _ler_inventario(linhas):
    """Valida as linhas do inventário vindas da tela. Talhão em maiúsculas,
    sem espaços nas pontas (o SGF usa "042B")."""
    if not isinstance(linhas, list):
        raise InventarioInvalido("Inventário inválido.")
    vistos, saida = set(), []
    for i, l in enumerate(linhas, start=1):
        talhao = str((l or {}).get("talhao") or "").strip().upper()
        if not talhao:
            raise InventarioInvalido(f"Inventário, linha {i}: informe o talhão.")
        if len(talhao) > 30:
            raise InventarioInvalido(f"Talhão {talhao}: no máximo 30 caracteres.")
        if talhao in vistos:
            raise InventarioInvalido(f"Talhão {talhao} repetido no inventário.")
        vistos.add(talhao)
        try:
            area = float(l.get("area_ha"))
            vol_ha = float(l.get("volume_m3_ha"))
        except (TypeError, ValueError):
            raise InventarioInvalido(f"Talhão {talhao}: informe área (ha) e volume (m³/ha).")
        if area <= 0:
            raise InventarioInvalido(f"Talhão {talhao}: a área deve ser maior que zero.")
        if vol_ha < 0:
            raise InventarioInvalido(f"Talhão {talhao}: o volume por hectare não pode ser negativo.")
        opcionais = {}
        for campo, rotulo in (("colhido_m3", "colhido"), ("arrastado_m3", "arrastado"),
                              ("estoque_m3", "em estoque")):
            v = l.get(campo)
            if v in (None, ""):
                opcionais[campo] = None
                continue
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise InventarioInvalido(f"Talhão {talhao}: volume {rotulo} inválido.")
            if v < 0:
                raise InventarioInvalido(f"Talhão {talhao}: o volume {rotulo} não pode ser negativo.")
            opcionais[campo] = round(v, 3)
        # O status do talhão NÃO vem da tela: desde 29/11/2026 só muda no
        # Portal de Campo (chega pela ponte). Talhão novo nasce "Em pé" e o
        # que já existia mantém o atual (_gravar_inventario).
        opcionais["limite_transporte_pct"] = _ler_pct(l.get("limite_transporte_pct"),
                                                      f"Talhão {talhao}: limite de transporte")
        saida.append({"talhao": talhao, "area_ha": round(area, 4), "volume_m3_ha": round(vol_ha, 4),
                      **opcionais})
    return saida


def _ler_limites_jur(dados):
    """Limites PADRÃO do JUR presentes no corpo da requisição (só os que
    vieram, para o PATCH não apagar o que não foi mandado)."""
    saida = {}
    if "limite_transporte_pct" in dados:
        saida["limite_transporte_pct"] = _ler_pct(dados.get("limite_transporte_pct"),
                                                  "Bloqueio de transporte padrão")
    return saida


def _ler_pct(v, contexto):
    """Percentual de tolerância: vazio = sem valor; senão entre 1 e 300."""
    if v in (None, ""):
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise InventarioInvalido(f"{contexto} inválido.")
    if not 1 <= v <= 300:
        raise InventarioInvalido(f"{contexto}: informe um percentual entre 1 e 300.")
    return round(v, 2)




# ── Transportado por talhão (SGF → ZSD033N → ZCP015) ──────────────────────────

def _nome_normalizado(s):
    sem_acento = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.upper().split())


# Volumes de um talhão ao longo do caminho da carga (tudo em m³; o que é
# vendido em tonelada é convertido pelo FatorConversaoFlorestal).
#   faturado_fs_recebido_m3:      faturado das notas FS que JÁ têm entrada na ZCP015;
#   entregue_zcp015_m3:           medido no chipmeter da FS Indústria;
#   faturado_externo_medido_m3:   faturado das notas externas que JÁ têm medição;
#   medido_cliente_m3:            medido pelo cliente externo (Medição Clientes);
#   diferenca_medicao_m3:         VOL. A FATURAR = medido − faturado das notas
#                                 medidas (FS e clientes) — não é trânsito;
#   em_transito_m3 / notas_em_transito: notas emitidas ainda SEM entrada na
#                                 ZCP015 (FS) ou SEM medição do cliente (externo);
#   notas_sem_fator:              notas em tonelada sem fator de conversão
#                                 (ficam fora de todos os volumes).
#   complementar_m3 / notas_complementares: notas de cliente que estão na base
#                                 de Medição Clientes SEM quantidade — notas
#                                 complementares de m³, contam como entregues;
#   faturado_entregue_m3 / entregue_m3: só as notas entregues (FS com entrada
#                                 na ZCP015, cliente medido, complementares).
_VOLUMES = ("sgf_m3", "faturado_m3", "faturado_fs_m3", "faturado_externo_m3",
            "faturado_fs_recebido_m3", "entregue_zcp015_m3",
            "faturado_externo_medido_m3", "medido_cliente_m3", "complementar_m3",
            "faturado_entregue_m3", "entregue_m3", "diferenca_medicao_m3",
            "em_transito_m3", "em_transito_fs_m3", "em_transito_cliente_m3",
            "notas_em_transito", "notas_em_transito_fs", "notas_em_transito_cliente",
            "notas_complementares", "notas_sem_fator", "transportado_m3")
_CONTAGENS = {"notas_em_transito", "notas_em_transito_fs", "notas_em_transito_cliente",
              "notas_complementares", "notas_sem_fator"}
_SEM_VOLUME = {k: 0.0 for k in _VOLUMES}


def _nota(n):
    return str(n or "").strip().lstrip("0")


def _conversor_toneladas():
    """fator(material, jur_id, data) -> m³ por tonelada, ou None. Usa o fator
    do mês da nota; sem ele, o do mês mais próximo do MESMO material e JUR
    (densidade é da fazenda — não se empresta fator de outra)."""
    fatores = defaultdict(list)
    for mat, jur, ano, mes, f in FatorConversaoFlorestal.objects.values_list(
            "material_venda_id", "contrato_jur_id", "ano", "mes", "fator_conversao"):
        fatores[(mat, jur)].append((ano * 12 + mes, f))

    def fator(material, jur_id, data):
        lista = fatores.get((material, jur_id))
        if not lista or not data:
            return None
        alvo = data.year * 12 + data.month
        return min(lista, key=lambda x: (abs(x[0] - alvo), -x[0]))[1]
    return fator


def _medicoes_externas(notas):
    """(medidas, complementares) das medições de clientes casadas com a
    ZSD033N (sem duplicadas) — ver core/services/medicao_clientes.py:
    - medidas: {(bp, nota, data da nota, centro): (quantidade, data da
      pesagem no cliente)} das linhas COM quantidade. A quantidade está na
      unidade do MATERIAL DE VENDA da nota (ZSD033N), não na coluna de
      unidade da planilha, que não vale (decisão de 18/11/2026);
    - complementares: {(bp, nota, data da nota, centro): data da pesagem} das
      linhas SEM quantidade — são notas complementares de m³ (não têm carga
      para medir) e contam como entregues com o próprio volume faturado.

    O centro (vendedor, na ZSD033N) é o da nota que o cruzamento escolheu: a
    planilha não traz o emissor, e o mesmo BP + nº existe em centros
    diferentes (4.514 casos em 18/11/2026; com a data, nenhum — o centro na
    chave é a garantia de que nunca uma medição vale para duas notas)."""
    from core.models import MedicaoCliente
    from core.services.medicao_clientes import cruzar, normalizar_bp
    if not notas:
        return {}, {}
    linhas = []
    lista = sorted(notas)
    for i in range(0, len(lista), 500):
        linhas += list(MedicaoCliente.objects.filter(nota_fiscal__in=lista[i:i + 500]).values())
    medidas, complementares = {}, {}
    for l in cruzar(linhas):
        if l["situacao"] != "casada" or l["duplicada"]:
            continue
        chave = (normalizar_bp(l["bp_cliente"]), _nota(l["nota_fiscal"]), l["data_nota"],
                 l["centro"] or "")
        if l["quantidade"]:
            medidas[chave] = (l["quantidade"], l["data_pesagem"])
        else:
            complementares[chave] = l["data_pesagem"]
    for chave in medidas:
        complementares.pop(chave, None)
    return medidas, complementares


def _tickets_descarga():
    """Tickets de descarga lançados pela transportadora no Portal de Campo
    (TicketDescarga), em duas chaves:
    - ("rom", romaneio SAP, nota): a CARGA em que foi lançado (id_sgf →
      romaneio SAP do SGF) — exata, não depende de BP nem de emissor;
    - (bp, nota, data da nota): só para ticket sem carga conhecida.
    Com dois tickets para a mesma chave, vale o último."""
    from core.models import TicketDescarga
    ticks = list(TicketDescarga.objects.order_by("seq_online")
                 .values("id_sgf", "bp_cliente", "nota", "data_nf", "numero_ticket",
                         "descarregado_em", "peso_liquido_t", "volume_m3",
                         "transportadora", "lancado_por"))
    rom_do_sgf = dict(SgfRomaneio.objects.filter(id_sgf__in={t["id_sgf"] for t in ticks if t["id_sgf"]})
                      .exclude(romaneio_sap="").values_list("id_sgf", "romaneio_sap"))
    out = {}
    for t in ticks:
        rom = rom_do_sgf.get(t["id_sgf"])
        if rom:
            out[("rom", rom, _nota(t["nota"]))] = t
        else:
            out[(_nota(t["bp_cliente"]), _nota(t["nota"]), t["data_nf"])] = t
    return out


def _complementos_portal():
    """{romaneio SAP: (notas, data do carimbo)} das cargas carimbadas no
    Portal de Campo como nota de complemento (ComplementoPortal ativo).
    `notas` vazio = todas as notas do romaneio."""
    from core.models import ComplementoPortal
    comps = list(ComplementoPortal.objects.filter(ativo=True).values("id_sgf", "notas", "marcado_em"))
    if not comps:
        return {}
    rom_do_sgf = dict(SgfRomaneio.objects.filter(id_sgf__in={c["id_sgf"] for c in comps})
                      .exclude(romaneio_sap="").values_list("id_sgf", "romaneio_sap"))
    out = {}
    for c in comps:
        rom = rom_do_sgf.get(c["id_sgf"])
        if rom:
            quando = timezone.localtime(c["marcado_em"]).date() if c["marcado_em"] else None
            out[rom] = ({_nota(n) for n in c["notas"] or []}, quando)
    return out


def _emissor_por_centro():
    """
    Centro vendedor (ZSD033N) → BP da filial da FS Florestal que emite a nota
    (o fornecedor dela na ZCP015). A numeração de NF é da filial emissora, e
    duas filiais podem emitir o mesmo nº no mesmo dia: em 18/11/2026, 72
    pares nota + data da ZSD033N saem de dois centros (ex. a 2329 de
    28/08/2025 no 407C e no 416A), e 64 notas da ZCP015 vêm de dois
    emissores. Sem o emissor na chave, a entrada de uma ia para as duas.

    A ZSD033N não traz o BP emissor e a ZCP015 não traz o centro: o par é
    aprendido das notas sem ambiguidade (nota + data com um centro só de um
    lado e um emissor só do outro). Medido: cada centro deu sempre um BP só
    (415A/B/C/D → 110435, 404A/B/C/E/G → 110338, 407B/C/D → 110063,
    416A → 110434, ...). Cacheado; as importações limpam o cache.
    """
    chave_cache = "florestal_emissor_por_centro_v1"
    mapa = cache.get(chave_cache)
    if mapa is not None:
        return mapa
    centros = defaultdict(set)
    for nota, data, centro in (ZSD033NLancamento.objects.exclude(centro_vendedor="")
                               .values_list("nr_nota_fiscal", "data_documento", "centro_vendedor")
                               .distinct()):
        centros[(_nota(nota), data)].add(centro)
    emissores = defaultdict(set)
    for nota, data, bp in (ZCP015Lancamento.objects.filter(nome_fornecedor__istartswith="FS FLORESTAL")
                           .values_list("nr_nota_fiscal", "data_nota_fiscal", "bp_fornecedor")
                           .distinct()):
        if bp:
            emissores[(_nota(nota), data)].add(_nota(bp))
    votos = defaultdict(Counter)
    for k, cs in centros.items():
        bps = emissores.get(k)
        if len(cs) == 1 and bps and len(bps) == 1:
            votos[next(iter(cs))][next(iter(bps))] += 1
    mapa = {c: v.most_common(1)[0][0] for c, v in votos.items()}
    cache.set(chave_cache, mapa, 24 * 3600)
    return mapa


def _chave_talhao(talhao):
    """Talhão sem os zeros à esquerda: o SGF exportado em 18/11/2026 trouxe o
    talhão como NÚMERO no Excel ("49", "20"), e o inventário do JUR o tem como
    texto ("049", "020") — 115 mil m³ da AUTOMETAL III ficaram fora dos
    talhões. "011A" e "11A" também são o mesmo."""
    return re.sub(r"^0+(?=\d)", "", (talhao or "").strip().upper())


def mapa_talhoes_inventario():
    """{jur_id: {chave do talhão: código no inventário}} — ver _chave_talhao."""
    mapa = defaultdict(dict)
    for jur_id, talhao in InventarioTalhao.objects.values_list("contrato_jur_id", "talhao"):
        mapa[jur_id][_chave_talhao(talhao)] = (talhao or "").strip().upper()
    return mapa


def talhao_do_inventario(mapa, jur_id, talhao):
    """O código do talhão como está no inventário da fazenda; sem par lá, o
    do SGF como veio."""
    t = (talhao or "").strip().upper()
    return mapa.get(jur_id, {}).get(_chave_talhao(t), t)


def _codigo_sem_sgf(j):
    """Projeto da fazenda que só tem notas fora do SGF (sem projeto no SGF)."""
    return f"JUR:{j.id}"


def _linhas_fora_do_sgf(linhas_sgf):
    """
    Venda da FS Florestal feita FORA do SGF (ex.: NF 14349, romaneio
    1000876339, Cavaco Forte — 6.227 das 6.891 linhas da ZSD033N desde
    09/2026 não têm romaneio no SGF): o operador lê a chave do DANFE no Portal
    de Campo, escolhe a fazenda e o talhão do inventário (ApontamentoCampo
    avulsa). Aqui a nota vira uma "carga" desse talhão, no mesmo formato das
    linhas do SGF (projeto, nome, talhão, romaneio SAP, volume do SGF = 0).

    - só CONFIRMADO/APROVADO (pendente/reprovado não conta);
    - nota ainda sem ZSD033N (a chave não casa) espera a importação;
    - romaneio que também está no SGF fica com o SGF (não conta duas vezes).
    """
    aps = list(ApontamentoCampo.objects.filter(avulsa=True, situacao__in=("CONFIRMADO", "APROVADO"))
               .exclude(chave_nfe="").exclude(jur_id=None)
               .values_list("chave_nfe", "jur_id", "talhao_apontado"))
    if not aps:
        return []
    rom_da_chave = dict(ZSD033NLancamento.objects.filter(chave_nfe__in={a[0] for a in aps})
                        .values_list("chave_nfe", "nr_romaneio"))
    no_sgf = {r for *_x, r, _v in linhas_sgf if r}
    nomes = {(c or "").upper(): {"nome": n} for c, n, *_ in linhas_sgf}
    jurs = {j.id: j for j in ContratoJUR.objects.filter(id__in={a[1] for a in aps})}
    linhas, vistos = [], set()
    for chave, jur_id, talhao in aps:
        rom, j = rom_da_chave.get(chave), jurs.get(jur_id)
        if not rom or rom in no_sgf or rom in vistos or j is None:
            continue
        vistos.add(rom)
        codigo = _projeto_sgf_do_jur(j, nomes)[0] or _codigo_sem_sgf(j)
        # Nome próprio (não o da fazenda): outro JUR com o mesmo nome de
        # fazenda não pode "achar" este projeto em _projeto_sgf_do_jur.
        linhas.append((codigo, f"{j.fazenda or j.numero_jur} · fora do SGF", (talhao or "").upper(), rom, 0.0))
    return linhas


def _sgf_por_projeto(com_notas=False):
    """
    {código do projeto no SGF: {"nome", "talhoes": {talhão: volumes}}} — o
    caminho de cada carga, a partir do talhão que só o SGF tem:

    - SGF: o romaneio de carregamento (volume carregado no talhão);
    - ZSD033N: o faturamento, pelo nº do romaneio SAP ("Extra 01" do SGF);
    - ZCP015: a ENTRADA na FS Indústria, pela nota + data da nota + filial
      EMISSORA da FS Florestal. Só o número não basta: cada filial tem a sua
      numeração (a nota 12551 existe na 110435 em agosto e na 110338 em
      novembro), e nem nota + data: duas filiais emitem o mesmo nº no mesmo
      dia (ver _emissor_por_centro, que liga o centro da ZSD033N ao BP
      emissor na ZCP015).

    - Medição Clientes: o volume MEDIDO pelo cliente externo, por BP + nº da
      nota + data + centro emissor (core/services/medicao_clientes.py).
    - Ticket de descarga: pela carga do SGF em que foi lançado.
    - Nota FS: o ELO entre a venda (contrato de venda da ZSD033N) e a entrada
      (pedido de compra da FS Indústria na ZCP015, e o contrato de compra de
      origem florestal dele). Nota ainda sem entrada: o pedido do cadastro
      (ContratoVenda.pedido_compra_industria) ou, sem ele, o que as outras
      notas do mesmo contrato de venda já mostraram — "previsto".

    Só NOTAS ENTREGUES entram na conta (faturado, entregue, a faturar,
    transportado):
    - FS: nota com entrada na ZCP015 (volume do chipmeter);
    - cliente: nota medida na Medição Clientes (volume medido);
    - cliente: nota que está na Medição Clientes SEM quantidade — é nota
      complementar de m³ (não tem carga), conta como entregue com o próprio
      volume faturado (não gera a faturar);
    - cliente: nota da carga carimbada no Portal de Campo como nota de
      complemento (ComplementoPortal, 12/12/2026) — o mesmo, sem esperar a
      planilha; nota FS carimbada continua esperando a ZCP015;
    - cliente: nota que ainda NÃO está na Medição Clientes, mas tem o ticket
      de descarga lançado pela transportadora no Portal de Campo (status
      TICKET) — conta como entregue com o volume do ticket (o m³; só com o
      peso, a tonelada vira m³ pelo fator do JUR). Quando a planilha chega,
      vale ela; o ticket fica ao lado para conferência (aba Descarga
      Clientes).

    EM TRÂNSITO (fica fora da conta, só é mostrado): nota FS sem entrada na
    ZCP015 e nota de cliente que ainda não está na Medição Clientes (na
    AUTOMETAL III, 26 das 43 sem medição, quase todas de novembro; as outras
    17 são as complementares).

    Transportado = entregue. Vol. a faturar = entregue − faturado das notas
    entregues.

    Tonelada vira m³ pelo fator do JUR da fazenda (o projeto do SGF → JUR);
    a nota em tonelada sem fator nenhum fica fora e é contada em
    notas_sem_fator.

    com_notas: cada projeto ganha também "notas" = {talhão: [nota a nota,
    com datas, medições e status]} (a abertura do talhão no relatório).
    """
    # Talhão corrigido na fazenda (aplicação online): a carga com apontamento
    # APROVADO pelo supervisor conta no talhão apontado, não no do SGF.
    talhao_aprovado = dict(ApontamentoCampo.objects.filter(situacao="APROVADO")
                           .values_list("id_sgf", "talhao_apontado"))
    linhas_sgf = [(cod, proj, talhao_aprovado.get(id_sgf, tal), rom, vol)
                  for id_sgf, cod, proj, tal, rom, vol in SgfRomaneio.objects.order_by("id").values_list(
                      "id_sgf", "projeto_codigo", "projeto", "talhao", "romaneio_sap", "volume")]
    linhas_sgf += _linhas_fora_do_sgf(linhas_sgf)
    romaneios = sorted({r for _p, _n, _t, r, _v in linhas_sgf if r})

    # romaneio SAP -> [(nota, data, volume, material, bp, cliente, centro emissor,
    #                  contrato de venda, chave de acesso da NF-e)]
    zsd = defaultdict(list)
    for i in range(0, len(romaneios), 500):
        for nr, nota, data, vol, mat, bp, nome, centro, cv, chave in (
                ZSD033NLancamento.objects
                .filter(nr_romaneio__in=romaneios[i:i + 500])
                .values_list("nr_romaneio", "nr_nota_fiscal", "data_documento", "volume_m3",
                             "material_codigo", "bp_cliente", "nome_cliente", "centro_vendedor",
                             "contrato_venda", "chave_nfe")):
            zsd[nr].append((_nota(nota), data, vol or 0.0, mat, _nota(bp), nome or "", centro or "",
                            (cv or "").strip(), chave or ""))

    # romaneio SAP -> nº do romaneio no SGF (CEM), para os relatórios trazerem
    # os três romaneios da carga (SGF, ZSD033N e ZCP015) sem cruzar bases.
    cem_do_romaneio = defaultdict(set)
    for i in range(0, len(romaneios), 500):
        for nr, cem in (SgfRomaneio.objects.filter(romaneio_sap__in=romaneios[i:i + 500])
                        .exclude(num_cem=None).values_list("romaneio_sap", "num_cem")):
            cem_do_romaneio[nr].add(cem)

    # JUR de cada projeto do SGF (para o fator de conversão da fazenda).
    nomes = {(c or "").upper(): {"nome": n} for c, n, *_ in linhas_sgf}
    jur_do_projeto = {}
    for j in ContratoJUR.objects.all():
        codigo, _origem = _projeto_sgf_do_jur(j, nomes)
        if codigo:
            jur_do_projeto.setdefault(codigo, j.id)
    fator = _conversor_toneladas()
    unidade_mat = dict(MaterialVenda.objects.values_list("codigo", "unidade_medida"))

    notas = sorted({(n or "").strip() for ls in zsd.values() for n, *_ in ls if n})
    medidas, complementares = _medicoes_externas(set(notas))
    tickets = _tickets_descarga()
    carimbos = _complementos_portal()
    # Chave das notas FS: (nota, data da nota, BP da filial emissora).
    entregue = defaultdict(float)   # chave -> volume recebido
    recebido_em = {}                # chave -> data da pesagem na FS
    filial_nota = {}                # chave -> centro de entrada na FS
    romaneio_entrada = defaultdict(list)   # chave -> romaneios da ZCP015
    pedidos_entrada = defaultdict(set)     # chave -> pedidos de compra da FS Indústria
    emissores = defaultdict(set)    # (nota, data da nota) -> BPs emissores vistos na ZCP015
    # chave -> o que a pesagem na FS diz da carga (12/12/2026, relatórios):
    # hora, transportadora, placa do caminhão e peso líquido (soma, em t).
    pesagem_fs = {}
    for i in range(0, len(notas), 500):
        for (nota, data_nf, vol, pesagem, centro, rom, emissor, pedido,
             hora, transp, placa, peso_kg) in (
                ZCP015Lancamento.objects
                .filter(nr_nota_fiscal__in=notas[i:i + 500],
                        nome_fornecedor__istartswith="FS FLORESTAL")
                .values_list("nr_nota_fiscal", "data_nota_fiscal", "volume_m3",
                             "data_pesagem", "filial_destino", "nr_romaneio", "bp_fornecedor",
                             "contrato_compra", "hora_pesagem", "nome_transportador",
                             "placa_caminhao", "peso_liquido")):
            chave = (_nota(nota), data_nf, _nota(emissor))
            info = pesagem_fs.setdefault(chave, {"_quando": None, "hora_pesagem": None,
                                                 "transportadora_zcp015": None, "placa_zcp015": None,
                                                 "peso_liquido_t": None})
            if peso_kg:
                info["peso_liquido_t"] = round((info["peso_liquido_t"] or 0) + peso_kg / 1000, 3)
            # "00:00:00" = a planilha só tinha a data (tratamento_bases).
            hora = (hora or "")[:5] if (hora or "")[:8] not in ("", "00:00:00") else None
            if info["_quando"] is None or (pesagem, hora or "") >= info["_quando"]:
                info.update(_quando=(pesagem, hora or ""), hora_pesagem=hora,
                            transportadora_zcp015=(transp or "").strip() or None,
                            placa_zcp015=(placa or "").strip().upper() or None)
            emissores[chave[:2]].add(chave[2])
            if (pedido or "").strip():
                pedidos_entrada[chave].add(pedido.strip())
            entregue[chave] += vol or 0.0
            if rom and rom not in romaneio_entrada[chave]:
                romaneio_entrada[chave].append(rom)
            if pesagem and (chave not in recebido_em or pesagem > recebido_em[chave]):
                recebido_em[chave] = pesagem
            if centro:
                filial_nota[chave] = centro
    emissor_de = _emissor_por_centro() if zsd else {}

    def chave_fs(nota, data, centro):
        """Chave da nota FS na ZCP015; centro ainda sem par conhecido: só se
        a nota + data tiver um emissor só na ZCP015."""
        e = emissor_de.get(centro)
        if e:
            return (nota, data, e)
        vistos = emissores.get((nota, data), ())
        return (nota, data, next(iter(vistos))) if len(vistos) == 1 else None

    # Filial FS da nota ainda sem entrada: a que mais recebe as notas desse BP
    # (na base, cada BP da FS cai quase sempre numa filial só: 106895 → SRS,
    # 106899 → PDL, 100441 → LRV) — mostrada como "prevista".
    por_bp = defaultdict(lambda: defaultdict(int))
    for ls in zsd.values():
        for nota, data, _v, _m, bp, _n, centro, _cv, _ch in ls:
            k = chave_fs(nota, data, centro)
            if k in filial_nota:
                por_bp[bp][filial_nota[k]] += 1
    filial_do_bp = {bp: max(c, key=c.get) for bp, c in por_bp.items()}

    # Elo venda → entrada das notas FS: contrato de venda (ZSD033N) → pedido de
    # compra da FS Indústria (ZCP015). O do cadastro manda; sem ele, o pedido
    # mais visto nas notas do mesmo contrato de venda que já entraram.
    elo_dados = defaultdict(Counter)
    for ls in zsd.values():
        for nota, data, _v, _m, _bp, _n, centro, cv, _ch in ls:
            for ped in pedidos_entrada.get(chave_fs(nota, data, centro), ()):
                elo_dados[cv][ped] += 1
    elo_cadastro = {}
    contrato_do_pedido = {}
    if com_notas:
        elo_cadastro = {cv.strip(): p.strip() for cv, p in ContratoVenda.objects
                        .exclude(pedido_compra_industria=None)
                        .values_list("numero_contrato", "pedido_compra_industria__numero_pedido")
                        if cv and p}
        contrato_do_pedido = {p.strip(): nc for p, nc in PedidoFilho.objects.exclude(numero_pedido=None)
                              .values_list("numero_pedido", "contrato__numero_contrato") if p}

    def compra_prevista(cv):
        if cv in elo_cadastro:
            return elo_cadastro[cv]
        c = elo_dados.get(cv)
        return c.most_common(1)[0][0] if c else None
    siglas = dict(Filial.objects.values_list("codigo", "sigla")) if com_notas else {}
    # Nome do cliente: o do cadastro de Clientes (pelo BP); sem cadastro, o
    # nome que veio na ZSD033N.
    nome_cadastro = ({_nota(b): n for b, n in Cliente.objects.values_list("bp", "nome") if n}
                     if com_notas else {})
    # O que o ticket de descarga do cliente traz (m³ ou peso), quando o
    # cadastro diz; sem isso, a unidade do material da nota.
    ticket_cadastro = ({_nota(b): u for b, u in Cliente.objects.values_list("bp", "ticket_unidade") if u}
                       if com_notas else {})

    def filial(codigo):
        return f"{codigo} – {siglas[codigo]}" if codigo in siglas else codigo

    intercompany = {c for c, t in MaterialVenda.objects.values_list("codigo", "tipo")
                    if t == "INTERCOMPANY"}

    def em_m3(qtd, unidade, material, jur_id, data):
        """m³ de uma quantidade; None se é tonelada e não há fator."""
        if (unidade or "").upper() != "TO":
            return qtd
        f = fator(material, jur_id, data)
        return qtd * f if f else None

    def caminho(romaneio, jur_id, lista_notas=None):
        """Volumes do romaneio SAP; com `lista_notas`, acrescenta nela cada
        nota (abertura do talhão)."""
        v = dict(_SEM_VOLUME)
        por_nota = defaultdict(list)
        for nota, data, vol, mat, bp, nome, centro, cv, ch in zsd.get(romaneio, []):
            por_nota[(nota, data, centro)].append((vol, mat, bp, nome, cv, ch))
        for (nota, data, centro), ls in por_nota.items():
            kfs = chave_fs(nota, data, centro)
            cv = ls[0][4]
            chave_nfe = next((x[5] for x in ls if x[5]), "")
            mat, bp, nome = ls[0][1], ls[0][2], ls[0][3]
            un = (unidade_mat.get(mat) or "M3").upper()
            qtd = sum(vol for vol, *_ in ls)
            fat = em_m3(qtd, un, mat, jur_id, data)
            reg = {"romaneio": romaneio, "romaneio_zcp015": None, "nota": nota, "data_nf": data, "bp": bp,
                   "romaneio_sgf": ", ".join(str(x) for x in sorted(cem_do_romaneio.get(romaneio, ()))) or None,
                   "cliente": nome_cadastro.get(bp) or nome, "material": mat,
                   "quantidade_nf": round(qtd, 3),
                   "unidade_nf": un, "unidade_ticket": ticket_cadastro.get(bp) or un,
                   "tipo": "CLIENTE", "data_recebimento": None,
                   "filial_fs": None, "filial_fs_prevista": False,
                   "medicao_nf_m3": round(fat, 3) if fat is not None else None,
                   "medicao_final_m3": None, "a_faturar_m3": None,
                   # elo venda → entrada (só nota FS)
                   "contrato_venda": cv, "pedido_compra": None, "contrato_compra": None,
                   "compra_prevista": False,
                   # chave de acesso (layout novo da ZSD033N; "" nas antigas)
                   "chave": chave_nfe,
                   # pesagem na FS (ZCP015), só nota FS entregue
                   "hora_pesagem": None, "transportadora_zcp015": None, "placa_zcp015": None,
                   "peso_liquido_t": None}
            if fat is None:
                v["notas_sem_fator"] += 1
                reg["status"] = "SEM_FATOR"
                if lista_notas is not None:
                    lista_notas.append(reg)
                continue
            v["faturado_m3"] += fat
            if kfs in entregue:                              # FS, nota com entrada
                v["faturado_fs_m3"] += fat
                v["faturado_fs_recebido_m3"] += fat
                v["entregue_zcp015_m3"] += entregue[kfs]
                peds = sorted(pedidos_entrada.get(kfs, ()))
                reg.update({k: x for k, x in pesagem_fs.get(kfs, {}).items() if k != "_quando"})
                reg.update(tipo="FS", status="ENTREGUE", medicao_final_m3=entregue[kfs],
                           data_recebimento=recebido_em.get(kfs),
                           filial_fs=filial(filial_nota.get(kfs)),
                           romaneio_zcp015=", ".join(romaneio_entrada.get(kfs, [])) or None,
                           pedido_compra=", ".join(peds) or None,
                           contrato_compra=", ".join(sorted({contrato_do_pedido[p] for p in peds
                                                             if contrato_do_pedido.get(p)})) or None)
            elif any(m in intercompany for _v, m, *_ in ls):   # FS, nota sem entrada
                v["faturado_fs_m3"] += fat
                v["em_transito_m3"] += fat
                v["em_transito_fs_m3"] += fat
                v["notas_em_transito"] += 1
                v["notas_em_transito_fs"] += 1
                ped = compra_prevista(cv)
                reg.update(tipo="FS", status="EM_ABERTO", filial_fs=filial(filial_do_bp.get(bp)),
                           filial_fs_prevista=bp in filial_do_bp,
                           pedido_compra=ped, contrato_compra=contrato_do_pedido.get(ped) if ped else None,
                           compra_prevista=bool(ped))
            else:                                              # cliente externo
                v["faturado_externo_m3"] += fat
                med = medidas.get((bp, nota, data, centro))
                # Mesma unidade da nota: a do material de venda da ZSD033N
                # (pelo romaneio). Em tonelada, vira m³ pelo fator — e aí a
                # nota também precisou dele (sem fator ela já saiu SEM_FATOR).
                med_m3 = em_m3(med[0], un, mat, jur_id, data) if med else None
                tk = tickets.get(("rom", romaneio, nota)) or tickets.get((bp, nota, data))
                tk_m3 = None
                if tk is not None:
                    tk_m3 = (tk["volume_m3"] if tk["volume_m3"]
                             else em_m3(tk["peso_liquido_t"], "TO", mat, jur_id, data)
                             if tk["peso_liquido_t"] else None)
                    reg["ticket"] = {
                        "numero": tk["numero_ticket"], "descarregado_em": tk["descarregado_em"],
                        "peso_liquido_t": tk["peso_liquido_t"], "volume_m3": tk["volume_m3"],
                        "m3": round(tk_m3, 3) if tk_m3 is not None else None,
                        "transportadora": tk["transportadora"], "lancado_por": tk["lancado_por"]}
                if med_m3 is not None:                         # medida pelo cliente
                    v["faturado_externo_medido_m3"] += fat
                    v["medido_cliente_m3"] += med_m3
                    reg.update(status="ENTREGUE", medicao_final_m3=med_m3, data_recebimento=med[1],
                               medicao_cliente_m3=round(med_m3, 3))
                elif (bp, nota, data, centro) in complementares:   # complementar de m³
                    v["complementar_m3"] += fat
                    v["notas_complementares"] += 1
                    reg.update(status="COMPLEMENTAR", medicao_final_m3=fat,
                               data_recebimento=complementares[(bp, nota, data, centro)])
                elif romaneio in carimbos and (not carimbos[romaneio][0]
                                               or _nota(nota) in carimbos[romaneio][0]):
                    # carimbada no Portal como nota de complemento (12/12/2026)
                    v["complementar_m3"] += fat
                    v["notas_complementares"] += 1
                    reg.update(status="COMPLEMENTAR", medicao_final_m3=fat,
                               data_recebimento=carimbos[romaneio][1], complemento_portal=True)
                elif tk_m3 is not None:                        # ticket, até a planilha chegar
                    v["faturado_externo_medido_m3"] += fat
                    v["medido_cliente_m3"] += tk_m3
                    quando = tk["descarregado_em"]
                    reg.update(status="TICKET", medicao_final_m3=tk_m3,
                               data_recebimento=timezone.localtime(quando).date() if quando else None)
                else:                                          # fora da base: em trânsito
                    v["em_transito_m3"] += fat
                    v["em_transito_cliente_m3"] += fat
                    v["notas_em_transito"] += 1
                    v["notas_em_transito_cliente"] += 1
                    reg["status"] = "EM_ABERTO"
            if reg["medicao_final_m3"] is not None:
                reg["medicao_final_m3"] = round(reg["medicao_final_m3"], 3)
                reg["a_faturar_m3"] = round(reg["medicao_final_m3"] - fat, 3)
            if lista_notas is not None:
                lista_notas.append(reg)
        # Só notas ENTREGUES entram na conta; as em trânsito ficam de fora.
        v["faturado_entregue_m3"] = (v["faturado_fs_recebido_m3"] + v["faturado_externo_medido_m3"]
                                     + v["complementar_m3"])
        v["entregue_m3"] = v["entregue_zcp015_m3"] + v["medido_cliente_m3"] + v["complementar_m3"]
        v["diferenca_medicao_m3"] = v["entregue_m3"] - v["faturado_entregue_m3"]
        v["transportado_m3"] = v["entregue_m3"]
        return v

    def carregado_m3(vol, romaneio, jur_id):
        """Volume do romaneio de carregamento em m³. O SGF lança a carga na
        unidade do material: tonelada (material TO da nota) vira m³ pelo fator
        do JUR, como o faturamento — sem fator, fica fora (a nota já aparece
        em notas_sem_fator). Sem nota não dá para saber a unidade: como veio."""
        ls = zsd.get(romaneio) if romaneio else None
        if not vol or not ls or any((unidade_mat.get(x[3]) or "M3").upper() != "TO" for x in ls):
            return vol or 0.0
        return em_m3(vol, "TO", ls[0][3], jur_id, ls[0][1]) or 0.0

    projetos, vistos = {}, set()
    inventario = mapa_talhoes_inventario()
    for codigo, nome, talhao, romaneio, vol in linhas_sgf:
        codigo = (codigo or "").upper()
        p = projetos.setdefault(codigo, {"nome": nome, "talhoes": {}})
        if com_notas:
            p.setdefault("notas", {})
        # O código do inventário ("049"), mesmo que o SGF traga "49".
        talhao = talhao_do_inventario(inventario, jur_do_projeto.get(codigo), talhao)
        t = p["talhoes"].setdefault(talhao, dict(_SEM_VOLUME))
        t["sgf_m3"] += carregado_m3(vol, romaneio, jur_do_projeto.get(codigo))
        # Mesmo nº SAP em dois romaneios do SGF (ver a análise do SGF): o
        # faturamento entra uma vez só, no primeiro.
        if romaneio and romaneio not in vistos:
            vistos.add(romaneio)
            lista = p["notas"].setdefault(talhao, []) if com_notas else None
            for k, x in caminho(romaneio, jur_do_projeto.get(codigo), lista).items():
                t[k] += x
    for p in projetos.values():
        for t in p["talhoes"].values():
            for k in t:
                t[k] = int(t[k]) if k in _CONTAGENS else round(t[k], 3)
    return projetos


def _projeto_sgf_do_jur(j, sgf):
    """(código, origem): o projeto informado no JUR ou, sem ele, o do SGF com
    o mesmo nome da fazenda ("AUTOMETAL III" = "Autometal III")."""
    if (j.projeto_sgf or "").strip():
        return j.projeto_sgf.strip().upper(), "cadastro"
    alvo = _nome_normalizado(j.fazenda)
    if alvo:
        for codigo, p in sgf.items():
            if _nome_normalizado(p["nome"]) == alvo:
                return codigo, "nome da fazenda"
    # Fazenda sem projeto no SGF, só com notas fora do SGF apontadas no Portal.
    if _codigo_sem_sgf(j) in sgf:
        return _codigo_sem_sgf(j), "notas fora do SGF"
    return None, None


def _tolerancias(t, j, vol_inv, transportado):
    """Limites efetivos do talhão (o dele ou, vazio, o padrão do JUR) e o que
    eles dão em volume. Bloqueado = transportado já chegou ao limite de
    transporte — o talhão não aceita mais apontamento."""
    lim_tra = t.limite_transporte_pct if t.limite_transporte_pct is not None else j.limite_transporte_pct
    vol_tra = round(vol_inv * lim_tra / 100, 3) if lim_tra is not None else None
    return {
        "limite_transporte_pct": t.limite_transporte_pct,
        "limite_transporte_efetivo": lim_tra,
        "volume_limite_transporte_m3": vol_tra,
        # Quanto ainda pode sair antes de bloquear (negativo: já passou).
        "saldo_ate_bloqueio_m3": round(vol_tra - transportado, 3) if vol_tra is not None else None,
        "bloqueado": vol_tra is not None and transportado >= vol_tra,
    }


def _linha_inventario(t, volumes=None, j=None):
    """Colunas do inventário. Colhido, arrastado e estoque são informados;
    `volumes` é o caminho das cargas do talhão (ver _sgf_por_projeto).
    Conversão = volume do inventário ÷ transportado."""
    volumes = volumes or _SEM_VOLUME
    transportado = volumes["transportado_m3"]
    vol_inv = t.volume_m3
    tolerancias = _tolerancias(t, j or t.contrato_jur, vol_inv, transportado)
    return {
        **tolerancias,
        **volumes,
        "id": t.id, "talhao": t.talhao, "area_ha": t.area_ha,
        "volume_m3_ha": t.volume_m3_ha, "volume_m3": vol_inv,
        "colhido_m3": t.colhido_m3, "arrastado_m3": t.arrastado_m3,
        "estoque_m3": t.estoque_m3,
        "transportado_m3": transportado,
        "transportado_m3_ha": round(transportado / t.area_ha, 3) if t.area_ha else None,
        "conversao": round(vol_inv / transportado, 4) if transportado > 0 else None,
        "status": t.status,
    }


def _gravar_inventario(j, linhas):
    """Substitui o inventário do JUR. Com talhões, a área e o volume estimado
    do JUR passam a ser os totais do inventário; sem nenhum, ficam os valores
    informados à mão (como era antes do inventário existir).

    Colhido, arrastado, estoque, o status e (desde 10/12/2026) o bloqueio de
    transporte são do Portal de Campo: num talhão que já existia, ficam os
    valores atuais (e a sequência da ponte), não os que vieram da tela; só
    talhão novo recebe o valor inicial (status: Em pé)."""
    online = {t.talhao: {"colhido_m3": t.colhido_m3, "arrastado_m3": t.arrastado_m3,
                         "estoque_m3": t.estoque_m3, "status": t.status,
                         "limite_transporte_pct": t.limite_transporte_pct,
                         "seq_operacao_online": t.seq_operacao_online}
              for t in InventarioTalhao.objects.filter(contrato_jur=j)}
    InventarioTalhao.objects.filter(contrato_jur=j).delete()
    if not linhas:
        return
    InventarioTalhao.objects.bulk_create(
        [InventarioTalhao(contrato_jur=j, **{**l, **online.get(l["talhao"], {})}) for l in linhas])
    j.area_hectares = round(sum(l["area_ha"] for l in linhas), 4)
    j.volume_estimado_m3 = round(sum(l["area_ha"] * l["volume_m3_ha"] for l in linhas), 3)
    j.save(update_fields=["area_hectares", "volume_estimado_m3", "atualizado_em"])

# _ser_venda acessa cv.contrato_jur e cv.pedido_compra_industria — sem prefetch
# desses dois lados, cada ContratoVenda serializado dispara 1-2 queries extras
# (N+1). contrato_jur é redundante com o pai (j) mas o prefetch de string só
# cobre "cliente"; select_related aqui garante 1 query total pros 3 FKs.
_CONTRATOS_VENDA_PREFETCH = Prefetch(
    "contratos_venda",
    queryset=ContratoVenda.objects.select_related("cliente", "contrato_jur", "pedido_compra_industria"),
)


# ── ContratoJUR ───────────────────────────────────────────────────────────────

@api_view(["GET", "POST"])
def jur_lista(request):
    if request.method == "GET":
        qs = ContratoJUR.objects.select_related("fornecedor").prefetch_related(
            _CONTRATOS_VENDA_PREFETCH, "inventario")
        if request.GET.get("numero_jur"):
            qs = qs.filter(numero_jur__iexact=request.GET["numero_jur"].strip())
        elif request.GET.get("busca"):
            b = request.GET["busca"]
            qs = qs.filter(Q(numero_jur__icontains=b)|Q(fazenda__icontains=b)|Q(fornecedor__nome__icontains=b))
        sgf = _sgf_por_projeto()
        return Response([_ser_jur(j, sgf) for j in qs])

    def _s(v): return (v or "").strip() or None
    try:
        inventario = _ler_inventario(request.data.get("inventario") or [])
        limites = _ler_limites_jur(request.data)
    except InventarioInvalido as e:
        return Response({"detail": str(e)}, status=400)
    with transaction.atomic(using=alias_escrita()):
        j = ContratoJUR.objects.create(
            **limites,
            numero_jur=(request.data.get("numero_jur") or "").strip().upper(),
            nome_fomentado=_s(request.data.get("nome_fomentado")),
            fazenda=_s(request.data.get("fazenda")),
            area_hectares=request.data.get("area_hectares") or None,
            volume_estimado_m3=request.data.get("volume_estimado_m3") or None,
            fornecedor_id=request.data.get("fornecedor_id") or None,
            data_inicio=request.data.get("data_inicio") or None,
            data_fim=request.data.get("data_fim") or None,
            observacoes=_s(request.data.get("observacoes")),
            projeto_sgf=(request.data.get("projeto_sgf") or "").strip().upper(),
        )
        _gravar_inventario(j, inventario)
    cache.clear()  # ver core/views/projecoes.py::_jur_fazenda_cache
    return Response(_ser_jur(j), status=201)


@api_view(["GET", "PATCH", "DELETE"])
def jur_detalhe(request, pk):
    j = get_object_or_404(ContratoJUR.objects.select_related("fornecedor").prefetch_related(
        _CONTRATOS_VENDA_PREFETCH, "inventario"), pk=pk)
    if request.method == "GET":
        return Response(_ser_jur(j))
    if request.method == "PATCH":
        try:
            inventario = (_ler_inventario(request.data["inventario"])
                          if "inventario" in request.data else None)
        except InventarioInvalido as e:
            return Response({"detail": str(e)}, status=400)
        _s = lambda v: (v or "").strip() or None
        str_fields = {"numero_jur", "nome_fomentado", "fazenda", "observacoes"}
        with transaction.atomic(using=alias_escrita()):
            for f in ["numero_jur","nome_fomentado","fazenda","area_hectares","volume_estimado_m3",
                      "data_inicio","data_fim","observacoes"]:
                if f in request.data:
                    setattr(j, f, _s(request.data[f]) if f in str_fields else (request.data[f] or None))
            if "fornecedor_id" in request.data:
                j.fornecedor_id = request.data["fornecedor_id"] or None
            if "projeto_sgf" in request.data:
                j.projeto_sgf = (request.data["projeto_sgf"] or "").strip().upper()
            # O bloqueio padrão de JUR que já existe é do Portal de Campo desde
            # 10/12/2026 (chega pela ponte): a tela não o altera. O valor
            # inicial vale só na criação (jur_lista).
            if "ativo" in request.data:
                j.ativo = bool(request.data["ativo"])
            j.save()
            # Só mexe no inventário quando a tela manda a lista (o PATCH de
            # "ativo" da tela de contratos de venda não manda).
            if inventario is not None:
                _gravar_inventario(j, inventario)
        cache.clear()  # ver core/views/projecoes.py::_jur_fazenda_cache
        j = ContratoJUR.objects.select_related("fornecedor").prefetch_related(
            _CONTRATOS_VENDA_PREFETCH, "inventario").get(pk=j.pk)
        return Response(_ser_jur(j))
    j.delete()
    cache.clear()  # ver core/views/projecoes.py::_jur_fazenda_cache
    return Response(status=204)


_ORDEM_STATUS = {"EM_ABERTO": 0, "SEM_FATOR": 1, "TICKET": 2, "ENTREGUE": 3, "COMPLEMENTAR": 4}


def _mapa_logbio(idx, sgf):
    """Fazenda do LogBio → JUR, aprendido das notas de todos os JURs com
    inventário (core/services/viagens.py::mapa_fazendas, 13/12/2026)."""
    from core.services import viagens
    notas, jurs = [], []
    for jj in ContratoJUR.objects.filter(inventario__isnull=False).distinct():
        jurs.append((jj.id, jj.fazenda))
        cod, _o = _projeto_sgf_do_jur(jj, sgf)
        for lista in (sgf.get(cod, {}).get("notas", {}).values() if cod else []):
            notas += [(jj.id, n["nota"], n["data_nf"]) for n in lista]
    return viagens.mapa_fazendas(idx, notas, jurs)


def _colheita_notas(request, sgf):
    """Abertura do talhão nota a nota: data da NF, data de recebimento (pesagem
    na FS — ZCP015 — ou no cliente — Medição Clientes), medição da NF
    (faturado, em m³), medição final (chipmeter ou cliente), status e vol. a
    faturar (final − NF). Parâmetros: jur (id) e talhao."""
    try:
        j = ContratoJUR.objects.get(pk=int(request.GET.get("jur") or 0))
    except (ValueError, ContratoJUR.DoesNotExist):
        return Response({"detail": "Informe o JUR."}, status=400)
    talhao = (request.GET.get("talhao") or "").strip().upper()
    codigo, _origem = _projeto_sgf_do_jur(j, sgf)
    notas = list(sgf.get(codigo, {}).get("notas", {}).get(talhao, [])) if codigo else []
    notas.sort(key=lambda n: (_ORDEM_STATUS.get(n["status"], 9), n["data_nf"] or date.min, n["nota"]))
    if request.GET.get("formato") == "xlsx":
        status = request.GET.get("status") or ""
        return _notas_xlsx(j, talhao, [n for n in notas if not status or n["status"] == status])
    # Viagem do LogBio de cada nota (12/12/2026): só para mostrar o status e
    # os horários. Cópia da nota: a lista vem do cálculo em cache.
    from core.services import viagens
    idx = viagens.indice()
    mapa, veiculos = _mapa_logbio(idx, sgf), viagens.cadastro_veiculos()
    notas = [{**n, "viagem": viagens.resumo(viagens.viagem_da_nota(idx, n["nota"], n["data_nf"], j.id, mapa),
                                            veiculos)}
             for n in notas]
    return Response({"jur_id": j.id, "fazenda": j.fazenda, "numero_jur": j.numero_jur,
                     "projeto_sgf": codigo, "talhao": talhao, "notas": notas})


_ROTULO_STATUS_NF = {"ENTREGUE": "Entregue", "COMPLEMENTAR": "Complementar",
                     "TICKET": "Entregue (ticket)", "EM_ABERTO": "Em aberto", "SEM_FATOR": "Sem fator"}


# Colunas das notas em Excel: (título, largura). Usadas pela abertura do
# talhão (_notas_xlsx) e pela aba Notas do relatório completo da fazenda
# (core/services/relatorio_fazenda.py) — um lugar só para as duas.
CAB_NOTAS = [("NF", 10), ("Romaneio SGF (CEM)", 12), ("Romaneio ZSD033N", 15), ("Romaneio ZCP015", 15), ("Tipo", 8),
             ("BP", 10), ("Destino", 34), ("Filial FS", 14), ("Data NF", 11),
             ("Data recebimento", 15), ("Dias", 7), ("Quantidade NF", 13), ("Unidade NF", 10),
             ("Medição NF (m³)", 15), ("Medição final (m³)", 16), ("Status", 13),
             ("Vol. a faturar (m³)", 17), ("Contrato venda (ZSD033N)", 16),
             ("Pedido compra FS (ZCP015)", 18), ("Contrato compra FS", 17),
             # Pesagem na FS (ZCP015), 12/12/2026
             ("Hora pesagem", 10), ("Transportadora (ZCP015)", 30), ("Placa (ZCP015)", 11),
             ("Peso líquido (t)", 13)]
# Índices (base 0) em CAB_NOTAS: datas, números e as colunas somadas no total.
NOTAS_DATAS = (8, 9)
NOTAS_NUMEROS = (11, 13, 14, 16, 23)
NOTAS_SOMAS = (13, 14, 16)


def valores_nota(n, hoje):
    """Uma nota como linha de Excel, na ordem de CAB_NOTAS."""
    fim = n["data_recebimento"] or (hoje if n["status"] == "EM_ABERTO" else None)
    filial_fs = n["filial_fs"]
    if filial_fs and n["filial_fs_prevista"]:
        filial_fs += " (prevista)"
    return [int(n["nota"]) if (n["nota"] or "").isdigit() else n["nota"],
            n.get("romaneio_sgf"), n["romaneio"], n["romaneio_zcp015"], "FS" if n["tipo"] == "FS" else "Cliente",
            n["bp"], n["cliente"], filial_fs, n["data_nf"], n["data_recebimento"],
            (fim - n["data_nf"]).days if fim and n["data_nf"] else None,
            n["quantidade_nf"], n["unidade_nf"], n["medicao_nf_m3"], n["medicao_final_m3"],
            _ROTULO_STATUS_NF.get(n["status"], n["status"]), n["a_faturar_m3"],
            n.get("contrato_venda") or None,
            (n.get("pedido_compra") or "") + (" (previsto)" if n.get("compra_prevista") else "") or None,
            n.get("contrato_compra"), n.get("hora_pesagem"), n.get("transportadora_zcp015"),
            n.get("placa_zcp015"), n.get("peso_liquido_t")]


def _notas_xlsx(j, talhao, notas):
    """As notas do talhão em Excel (mesmas colunas do modal)."""
    import io
    import re
    from django.http import HttpResponse
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = f"Talhão {talhao}"[:31]
    cab = CAB_NOTAS
    ws.append([c for c, _w in cab])
    hoje = date.today()
    for n in notas:
        ws.append(valores_nota(n, hoje))
    ultima = ws.max_row
    total = [None] * len(cab)
    total[0] = f"Total · {len(notas)} nota(s)"
    for i in NOTAS_SOMAS:
        total[i] = f"=SUM({get_column_letter(i + 1)}2:{get_column_letter(i + 1)}{ultima})"
    ws.append(total)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E78")
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for row in ws.iter_rows(min_row=2):
        for i in NOTAS_DATAS:
            row[i].number_format = "DD/MM/YYYY"
        for i in NOTAS_NUMEROS:
            row[i].number_format = "#,##0.00"
    for i, (_c, w) in enumerate(cab, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cab))}{ultima}"
    buf = io.BytesIO()
    wb.save(buf)
    nome = unicodedata.normalize("NFKD", f"notas {j.fazenda or j.numero_jur} talhao {talhao}")
    nome = re.sub(r"[^A-Za-z0-9\- ]", "", nome.encode("ascii", "ignore").decode()).strip()
    resp = HttpResponse(buf.getvalue(), content_type=(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
    resp["Content-Disposition"] = f'attachment; filename="{nome}.xlsx"'
    return resp


def dados_colheita(jur_id=None, sgf=None):
    """
    Relatório "Operação de Colheita": o inventário por talhão de cada JUR
    (área, volume, colhido, arrastado, estoque, status) com o caminho das
    cargas — SGF, faturado (ZSD033N), entregue (ZCP015) e o transportado (ver
    _sgf_por_projeto).

    Saldo a transportar = volume do inventário − transportado; negativo quer
    dizer que já saiu mais do que o inventário previa.

    Usado pela tela (colheita) e pela ponte com a aplicação online
    (core/services/ponte_online.py), que publica o mesmo resultado.
    """
    if sgf is None:
        sgf = _sgf_por_projeto()
    qs = (ContratoJUR.objects.filter(inventario__isnull=False).distinct()
          .prefetch_related("inventario").order_by("fazenda", "numero_jur"))
    if jur_id is not None:
        qs = qs.filter(pk=jur_id)

    def somar(linhas):
        t = {k: 0.0 for k in ("area_ha", "volume_m3", "colhido_m3", "arrastado_m3",
                              "estoque_m3", *_VOLUMES)}
        for l in linhas:
            for k in t:
                t[k] += l[k] or 0.0
        t = {k: int(v) if k in _CONTAGENS else round(v, 3) for k, v in t.items()}
        # Vol. a faturar em % do faturado das notas entregues.
        base = t["faturado_entregue_m3"]
        t["diferenca_medicao_pct"] = round(100 * t["diferenca_medicao_m3"] / base, 2) if base else None
        t["saldo_m3"] = round(t["volume_m3"] - t["transportado_m3"], 3)
        t["pct_transportado"] = (round(100 * t["transportado_m3"] / t["volume_m3"], 2)
                                 if t["volume_m3"] else None)
        com_transp = [l for l in linhas if l["transportado_m3"]]
        vol_com = sum(l["volume_m3"] for l in com_transp)
        transp_com = sum(l["transportado_m3"] for l in com_transp)
        t["conversao"] = round(vol_com / transp_com, 4) if transp_com else None
        t["talhoes"] = len(linhas)
        t["bloqueados"] = sum(1 for l in linhas if l["bloqueado"])
        return t

    fazendas, todas = [], []
    for j in qs:
        codigo, origem = _projeto_sgf_do_jur(j, sgf)
        transp = sgf.get(codigo, {}).get("talhoes", {}) if codigo else {}
        linhas = []
        for t in j.inventario.all():
            l = _linha_inventario(t, transp.get(t.talhao.upper()), j)
            l["saldo_m3"] = round(l["volume_m3"] - l["transportado_m3"], 3)
            l["pct_transportado"] = (round(100 * l["transportado_m3"] / l["volume_m3"], 2)
                                     if l["volume_m3"] else None)
            linhas.append(l)
        todas += linhas
        fazendas.append({
            "jur_id": j.id, "numero_jur": j.numero_jur, "fazenda": j.fazenda,
            "limite_transporte_pct": j.limite_transporte_pct,
            "projeto_sgf": codigo, "projeto_sgf_origem": origem,
            "totais": somar(linhas), "talhoes": linhas,
        })

    por_status = {k: {"status": k, "rotulo": r, "talhoes": 0, "area_ha": 0.0}
                  for k, r in InventarioTalhao.STATUS}
    for l in todas:
        s = por_status[l["status"]]
        s["talhoes"] += 1
        s["area_ha"] = round(s["area_ha"] + (l["area_ha"] or 0.0), 2)

    return {
        "resumo": somar(todas),
        "por_status": list(por_status.values()),
        "fazendas": fazendas,
        "jurs": [{"id": j.id, "numero_jur": j.numero_jur, "fazenda": j.fazenda}
                 for j in ContratoJUR.objects.filter(inventario__isnull=False).distinct()
                 .order_by("fazenda", "numero_jur")],
    }


@api_view(["GET"])
def colheita(request):
    """Tela "Operação de Colheita" (dados_colheita). Parâmetro: jur (id,
    opcional). Com jur + talhao: a abertura do talhão nota a nota
    (_colheita_notas)."""
    if request.GET.get("talhao") is not None:
        return _colheita_notas(request, _sgf_por_projeto(com_notas=True))
    jur = request.GET.get("jur") or ""
    return Response(dados_colheita(int(jur) if jur.isdigit() else None))


@api_view(["GET"])
def colheita_relatorio(request):
    """Botão "↓ Relatório da fazenda" da Operação de Colheita: o Excel
    completo de UM projeto florestal (core/services/relatorio_fazenda.py).
    Parâmetro: jur (id)."""
    from django.http import HttpResponse
    from core.services.relatorio_fazenda import montar
    try:
        j = ContratoJUR.objects.select_related("fornecedor").get(pk=int(request.GET.get("jur") or 0))
    except (ValueError, ContratoJUR.DoesNotExist):
        return Response({"detail": "Escolha a fazenda."}, status=400)
    dados, nome = montar(j)
    resp = HttpResponse(dados, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{nome}"'
    return resp


@api_view(["GET"])
def jur_saldo(request, pk):
    """
    Saldo completo do JUR via ContratoVendaIndu:
    - volume saído por contrato SAP (ZSD033N)
    - volume recebido pela FS Indústria (ZCP015) para contratos IC
    - breakdown por destino (cliente)
    """
    j = get_object_or_404(ContratoJUR, pk=pk)

    # ── Filtros de período ──────────────────────────────────────────────────
    def _int(v): return int(v) if v and str(v).strip().isdigit() else None
    de_ano  = _int(request.GET.get("de_ano"))
    de_mes  = _int(request.GET.get("de_mes"))
    ate_ano = _int(request.GET.get("ate_ano"))
    ate_mes = _int(request.GET.get("ate_mes"))

    def _periodo_filter(qs):
        if de_ano:
            if de_mes:
                qs = qs.filter(Q(exercicio__gt=de_ano) | Q(exercicio=de_ano, periodo__gte=de_mes))
            else:
                qs = qs.filter(exercicio__gte=de_ano)
        if ate_ano:
            if ate_mes:
                qs = qs.filter(Q(exercicio__lt=ate_ano) | Q(exercicio=ate_ano, periodo__lte=ate_mes))
            else:
                qs = qs.filter(exercicio__lte=ate_ano)
        return qs

    contratos_venda = list(
        ContratoVendaIndu.objects
        .filter(contrato_jur=j)
        .select_related("cliente", "material_venda", "contrato_compra")
    )
    numeros_sap = [cv.numero_contrato_sap for cv in contratos_venda]

    # Cache de fatores de conversão TON→m³ para este JUR: {(material, mes, ano): fator}
    fatores_jur = {
        (f.material_venda_id, f.mes, f.ano): f.fator_conversao
        for f in FatorConversaoFlorestal.objects.filter(contrato_jur=j)
    }

    # unidade real de cada contrato vem do material (SAP sempre grava M3 no ZSD033N)
    unidade_por_contrato = {
        cv.numero_contrato_sap: cv.material_venda.unidade_medida
        for cv in contratos_venda
    }

    # saida_por_contrato: cv_num → {bruto, m3, unidade_bruta}
    # bruto = volume raw do ZSD033N; m3 = convertido se unidade_real=TO e fator existir
    saida_por_contrato = {}
    tem_conversao = False
    if numeros_sap:
        zsd_qs = _periodo_filter(
            ZSD033NLancamento.objects.filter(contrato_venda__in=numeros_sap)
        )
        rows = (zsd_qs
                .values("contrato_venda", "material_codigo", "periodo", "exercicio")
                .annotate(total=Sum("volume_m3")))
        for r in rows:
            vol_bruto     = float(r["total"] or 0)
            vol_m3        = vol_bruto
            unidade_real  = unidade_por_contrato.get(r["contrato_venda"], "M3")
            if unidade_real == "TO":
                fator = fatores_jur.get((r["material_codigo"], r["periodo"], r["exercicio"]))
                if fator:
                    vol_m3 = vol_bruto * fator
                    tem_conversao = True
            cv = r["contrato_venda"]
            if cv not in saida_por_contrato:
                saida_por_contrato[cv] = {"bruto": 0.0, "m3": 0.0, "unidade": unidade_real}
            saida_por_contrato[cv]["bruto"] += vol_bruto
            saida_por_contrato[cv]["m3"]    += vol_m3

    total_saido = sum(v["m3"] for v in saida_por_contrato.values())

    # Entrada via ZCP015: buscar pedidos dos contratos de compra IC vinculados
    ic_contrato_ids = [cv.contrato_compra_id for cv in contratos_venda if cv.contrato_compra_id]
    total_recebido = 0.0
    entrada_por_filial = []
    if ic_contrato_ids:
        pedidos_ic = list(
            PedidoFilho.objects
            .filter(contrato_id__in=ic_contrato_ids)
            .values_list("numero_pedido", flat=True)
        )
        pedidos_ic = [p for p in pedidos_ic if p]
        if pedidos_ic:
            zcp_qs = _periodo_filter(
                ZCP015Lancamento.objects.filter(contrato_compra__in=pedidos_ic)
            )
            total_recebido = float(
                zcp_qs.aggregate(t=Sum("volume_m3"))["t"] or 0
            )
            rows = (zcp_qs
                    .values("filial_destino")
                    .annotate(vol=Sum("volume_m3")))
            entrada_por_filial = [{"filial": r["filial_destino"], "volume": float(r["vol"])} for r in rows]

    # Destinos detalhados
    destinos = []
    for cv in contratos_venda:
        saida = saida_por_contrato.get(cv.numero_contrato_sap, {"bruto": 0.0, "m3": 0.0, "unidade": cv.material_venda.unidade_medida})
        tipo  = cv.tipo_cliente or "EXTERNO"
        destinos.append({
            "contrato_venda":    cv.numero_contrato_sap,
            "tipo":              tipo,
            "bp_cliente":        cv.cliente.bp,
            "nome_cliente":      cv.cliente.nome,
            "unidade":           "M3",
            "volume_saido":      round(saida["m3"], 3),
            "volume_saido_bruto":round(saida["bruto"], 3),
            "unidade_bruta":     saida["unidade"],
            "tem_conversao":     saida["unidade"] == "TO" and round(saida["bruto"], 3) != round(saida["m3"], 3),
            "volume_contratado": None,
            "pedido_industria":  None,
        })

    vol_est = j.volume_estimado_m3 or 0
    pct = round(total_saido / vol_est * 100, 1) if vol_est else 0

    return Response({
        "id":                j.id,
        "numero_jur":        j.numero_jur,
        "fazenda":           j.fazenda,
        "fornecedor_nome":   j.fornecedor.nome if j.fornecedor_id else (j.nome_fomentado or ""),
        "area_hectares":     j.area_hectares,
        "volume_estimado_m3":vol_est,
        "data_inicio":       j.data_inicio,
        "data_fim":          j.data_fim,
        "total_saido":       round(total_saido, 3),
        "total_recebido":    round(total_recebido, 3),
        "saldo":             round(vol_est - total_saido, 3),
        "divergencia_ic":    round(total_saido - total_recebido, 3),
        "pct_realizado":     pct,
        "volume_convertido_ton": tem_conversao,
        "destinos":          destinos,
        "entrada_por_filial":entrada_por_filial,
    })


# ── ContratoVenda ─────────────────────────────────────────────────────────────

@api_view(["GET", "POST"])
def venda_lista(request):
    if request.method == "GET":
        qs = ContratoVenda.objects.select_related("contrato_jur","cliente","pedido_compra_industria")
        if request.GET.get("jur_id"):
            qs = qs.filter(contrato_jur_id=request.GET["jur_id"])
        return Response([_ser_venda(cv) for cv in qs])

    cv = ContratoVenda.objects.create(
        contrato_jur_id=request.data.get("contrato_jur_id"),
        numero_contrato=(request.data.get("numero_contrato") or "").strip(),
        tipo=request.data.get("tipo","EXTERNO"),
        bp_cliente=(request.data.get("bp_cliente") or "").strip(),
        nome_cliente=(request.data.get("nome_cliente") or "").strip() or None,
        unidade_venda=request.data.get("unidade_venda","M3"),
        pedido_compra_industria_id=request.data.get("pedido_compra_industria_id") or None,
        centro_vendedor=request.data.get("centro_vendedor","").strip() or None,
        volume_contratado=request.data.get("volume_contratado") or None,
        observacoes=request.data.get("observacoes","").strip() or None,
    )
    # Vincular cliente se existir
    from core.models import Cliente
    cli = Cliente.objects.filter(bp=cv.bp_cliente).first()
    if cli:
        cv.cliente = cli
        cv.save()
    return Response(_ser_venda(cv), status=201)


@api_view(["GET", "PATCH", "DELETE"])
def venda_detalhe(request, pk):
    cv = get_object_or_404(ContratoVenda, pk=pk)
    if request.method == "GET":
        return Response(_ser_venda(cv))
    if request.method == "PATCH":
        for f in ["numero_contrato","tipo","bp_cliente","nome_cliente","unidade_venda",
                  "centro_vendedor","volume_contratado","observacoes"]:
            if f in request.data:
                setattr(cv, f, request.data[f] or None)
        if "contrato_jur_id" in request.data:
            cv.contrato_jur_id = request.data["contrato_jur_id"]
        if "pedido_compra_industria_id" in request.data:
            cv.pedido_compra_industria_id = request.data["pedido_compra_industria_id"] or None
        if "ativo" in request.data:
            cv.ativo = bool(request.data["ativo"])
        cv.save()
        return Response(_ser_venda(cv))
    cv.delete()
    return Response(status=204)


# ── Serializers helpers ───────────────────────────────────────────────────────

def _ser_jur(j, sgf=None):
    if sgf is None:
        sgf = _sgf_por_projeto()
    codigo, origem = _projeto_sgf_do_jur(j, sgf)
    transp = sgf.get(codigo, {}).get("talhoes", {}) if codigo else {}
    inventario = [_linha_inventario(t, transp.get(t.talhao.upper()), j) for t in j.inventario.all()]
    return {
        "id":                j.id,
        "numero_jur":        j.numero_jur,
        "nome_fomentado":    j.nome_fomentado,
        "fazenda":           j.fazenda,
        "fornecedor_id":     j.fornecedor_id,
        "fornecedor_nome":   j.fornecedor.nome if j.fornecedor_id else None,
        "area_hectares":     j.area_hectares,
        "volume_estimado_m3":j.volume_estimado_m3,
        "data_inicio":       j.data_inicio,
        "data_fim":          j.data_fim,
        "ativo":             j.ativo,
        "observacoes":       j.observacoes,
        "contratos_venda":   [_ser_venda(cv) for cv in j.contratos_venda.all()],
        # Inventário por talhão: com ele, área e volume estimado acima são
        # os totais (ver _gravar_inventario). Transportado: _sgf_por_projeto.
        "inventario": inventario,
        "projeto_sgf":          j.projeto_sgf,
        "limite_transporte_pct": j.limite_transporte_pct,
        "projeto_sgf_efetivo":  codigo,
        "projeto_sgf_nome":     sgf.get(codigo, {}).get("nome") if codigo else None,
        "projeto_sgf_origem":   origem,
        # Por talhão, inclusive os que ainda não estão no inventário: a tela
        # preenche o transportado de uma linha nova assim que o talhão é digitado.
        "transportado_por_talhao": {tal: v["transportado_m3"] for tal, v in transp.items()},
        "projetos_sgf":         sorted([{"codigo": c, "nome": p["nome"]} for c, p in sgf.items() if c],
                                       key=lambda p: p["codigo"]),
    }

def _ser_venda(cv):
    return {
        "id":                          cv.id,
        "contrato_jur_id":             cv.contrato_jur_id,
        "numero_jur":                  cv.contrato_jur.numero_jur if hasattr(cv, 'contrato_jur') else None,
        "numero_contrato":             cv.numero_contrato,
        "tipo":                        cv.tipo,
        "bp_cliente":                  cv.bp_cliente,
        "nome_cliente":                cv.nome_cliente,
        "unidade_venda":               cv.unidade_venda,
        "pedido_compra_industria_id":  cv.pedido_compra_industria_id,
        "pedido_compra_numero":        cv.pedido_compra_industria.numero_pedido if cv.pedido_compra_industria_id else None,
        "centro_vendedor":             cv.centro_vendedor,
        "volume_contratado":           cv.volume_contratado,
        "ativo":                       cv.ativo,
        "observacoes":                 cv.observacoes,
    }


# ── Carregamento (notas apontadas na aplicação online) ───────────────────────

@api_view(["GET"])
def carregamento(request):
    """Relatório de carregamento diário/mensal (core/services/carregamento.py).
    Parâmetros: jur, mes (AAAA-MM), dia (AAAA-MM-DD)."""
    from core.services.carregamento import dados_carregamento
    jur = request.GET.get("jur") or ""
    return Response(dados_carregamento(int(jur) if jur.isdigit() else None,
                                       request.GET.get("mes"), request.GET.get("dia")))


# ── Descarga Clientes (tickets de descarga do Portal de Campo) ──────────────

# Situação da nota de cliente na aba Descarga Clientes.
SITUACOES_DESCARGA = {
    "SEM_TICKET":   "Aguardando ticket",          # sem planilha e sem ticket: em aberto
    "TICKET":       "Entregue pelo ticket",       # vale o ticket até a planilha
    "TICKET_SEM_M3": "Ticket sem fator",          # ticket só com peso e o JUR sem fator t → m³
    "CONFERIDO":    "Planilha + ticket",          # a planilha chegou; mostra a diferença
    "PLANILHA":     "Só planilha",                # medida sem ticket (o de sempre até o Portal)
    "COMPLEMENTAR": "Complementar",
    "SEM_FATOR":    "Sem fator",
}


def _situacao_descarga(n):
    tk = n.get("ticket")
    st = n["status"]
    if st == "TICKET":
        return "TICKET"
    if st == "ENTREGUE":
        return "CONFERIDO" if tk else "PLANILHA"
    if st in ("COMPLEMENTAR", "SEM_FATOR"):
        return st
    return "TICKET_SEM_M3" if tk else "SEM_TICKET"


def dados_descarga_clientes(jur_id=None, hoje=None):
    """As notas de CLIENTE externo das fazendas com inventário (mesma conta
    da Operação de Colheita — _sgf_por_projeto), com o ticket de descarga
    lançado pela transportadora no Portal e a medição da planilha Medição
    Clientes, lado a lado. Transportadora e placa vêm do SGF."""
    hoje = hoje or date.today()
    sgf = _sgf_por_projeto(com_notas=True)
    jurs = list(ContratoJUR.objects.filter(inventario__isnull=False).distinct().order_by("fazenda", "numero_jur"))
    do_sgf = {}
    for rom, transp, placa, emissao, cem in (SgfRomaneio.objects.exclude(romaneio_sap="").order_by("id")
                                             .values_list("romaneio_sap", "transportadora",
                                                          "cavalo_mecanico", "data_emissao", "num_cem")):
        do_sgf.setdefault(rom, (transp or "", placa or "", emissao, cem))
    notas = []
    for j in jurs:
        if jur_id is not None and j.id != jur_id:
            continue
        codigo, _origem = _projeto_sgf_do_jur(j, sgf)
        if not codigo:
            continue
        for talhao, lista in sgf.get(codigo, {}).get("notas", {}).items():
            for n in lista:
                if n["tipo"] != "CLIENTE":
                    continue
                no_sgf = n["romaneio"] in do_sgf
                transp, placa, emissao, cem = do_sgf.get(n["romaneio"], ("", "", None, None))
                tk = n.get("ticket")
                med = n.get("medicao_cliente_m3")
                sit = _situacao_descarga(n)
                notas.append({
                    "jur_id": j.id, "fazenda": j.fazenda, "numero_jur": j.numero_jur, "talhao": talhao,
                    "nota": n["nota"], "data_nf": n["data_nf"], "cliente": n["cliente"], "bp": n["bp"],
                    # romaneio = o da ZSD033N (saída da FS Florestal);
                    # romaneio_sgf = o do SGF, coluna "Extra 01" (é por ele que a
                    # carga liga com a ZSD033N, então é o mesmo nº); cem = o nº
                    # CEM do SGF.
                    "romaneio": n["romaneio"], "romaneio_sgf": n["romaneio"] if no_sgf else "",
                    "cem": str(cem) if cem else "",
                    "transportadora": transp, "placa": placa,
                    "carregado_em": emissao, "medicao_nf_m3": n["medicao_nf_m3"],
                    "unidade_nf": n["unidade_nf"], "quantidade_nf": n["quantidade_nf"],
                    "ticket": tk, "medicao_cliente_m3": med,
                    "data_recebimento": n["data_recebimento"],
                    "medicao_final_m3": n["medicao_final_m3"], "a_faturar_m3": n["a_faturar_m3"],
                    # Planilha − ticket: o quanto o ticket errou o que o cliente mediu.
                    "diferenca_ticket_m3": (round(med - tk["m3"], 3)
                                            if med is not None and tk and tk.get("m3") is not None else None),
                    "dias": ((hoje - n["data_nf"]).days
                             if sit in ("SEM_TICKET", "TICKET_SEM_M3") and n["data_nf"] else None),
                    "status": n["status"], "situacao": sit,
                })
    notas.sort(key=lambda n: (n["data_nf"] or date.min, n["nota"]), reverse=True)
    resumo = {k: {"rotulo": r, "notas": 0, "m3": 0.0} for k, r in SITUACOES_DESCARGA.items()}
    for n in notas:
        resumo[n["situacao"]]["notas"] += 1
        resumo[n["situacao"]]["m3"] = round(resumo[n["situacao"]]["m3"] + (n["medicao_nf_m3"] or 0), 3)
    return {"notas": notas, "resumo": resumo,
            "jurs": [{"id": j.id, "fazenda": j.fazenda, "numero_jur": j.numero_jur} for j in jurs]}


@api_view(["GET"])
def descarga_clientes(request):
    """Aba "Descarga Clientes" da Operação de Colheita
    (dados_descarga_clientes). Parâmetro: jur (id, opcional)."""
    jur = request.GET.get("jur") or ""
    return Response(dados_descarga_clientes(int(jur) if jur.isdigit() else None))


@api_view(["GET"])
def endereco_online(request):
    """Endereço do Portal de Campo (sem a chave da ponte)."""
    from core.middleware import em_modo_offline
    from core.services.ponte_online import url_online
    return Response({"url": url_online(sem_rede=em_modo_offline())})


@api_view(["POST"])
def abrir_portal(request):
    """Botão "↗ Portal de Campo": abre o Portal no NAVEGADOR PADRÃO do
    Windows. O backend roda na própria máquina do usuário, então quem abre é
    o sistema dele (como um duplo clique num link) — sem precisar de plugin
    do Tauri. Só abre o endereço configurado (ponte_online.json); a tela não
    escolhe a URL."""
    import webbrowser
    from core.middleware import em_modo_offline
    from core.services.ponte_online import url_online
    # Sem o F: (sem VPN ou sem permissão na pasta) também abre: o Portal é um
    # site, não depende do banco (ver url_online).
    url = url_online(sem_rede=em_modo_offline())
    try:
        aberto = bool(webbrowser.open(url, new=2))
    except Exception:
        aberto = False
    return Response({"url": url, "aberto": aberto})


@api_view(["POST"])
@trava_operacao("ponte_online")
def ponte_sincronizar(request):
    """Botão "Sincronizar com a aplicação online": busca (GET) os
    apontamentos e as edições do campo e publica (POST) o retrato. Uma
    máquina por vez (trava)."""
    from core.services import ponte_online
    try:
        r = ponte_online.sincronizar()
    except ponte_online.PonteDesligada as e:
        return Response({"detail": f"{e} Configure o ponte_online.json na pasta da base."}, status=400)
    except ponte_online.FalhaPonte as e:
        return Response({"detail": str(e)}, status=502)
    return Response(r)
