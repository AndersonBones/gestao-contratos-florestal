"""
Pista de por que uma nota continua em aberto (13/12/2026) — vai em cada nota
do retrato (campo "pista") para a tela Notas pendentes do Portal de Campo,
que é só do Administrador. O Portal não tem a ZCP015 nem a Medição Clientes:
o diagnóstico sai daqui, e lá ele só agrupa e dá as ações (carimbar
complemento, exportar para cobrar).

Motivos (`motivo`), com um texto curto para a tela (`texto`):

- ENTRADA_SEM_VOLUME (nota FS): a ZCP015 tem a nota do MESMO emissor com
  volume 0 (romaneio "0") — a entrada só fiscal da nota de complemento,
  lançada semanas depois e com a data do lançamento no lugar da data da NF,
  por isso nunca casa. Medido em 13/12/2026 (notas FS de jan–out/2026): das
  284 notas com volume quebrado, 261 tinham essa entrada e 23 nenhuma;
  NENHUMA entrou com volume de caminhão.
- ENTRADA_OUTRA_DATA (nota FS): entrada com volume do mesmo emissor e mesmo
  número, mas com outra data da NF (digitação na entrada).
- SEM_ENTRADA (nota FS): nenhuma entrada do emissor com esse número; o
  texto traz a filial de destino prevista (ex.: as 9 da NUB de junho/2026).
- MEDICAO_NAO_CASOU (cliente): a Medição Clientes tem linha com o número e
  o BP, mas ela não casou com esta nota (ambígua, duplicada ou casada com
  outra nota de mesmo número).
- SEM_MEDICAO (cliente): nenhuma linha na Medição Clientes.
- SEM_FATOR: nota em tonelada sem fator de conversão do mês.

Nota de cliente com 0 m³ na Medição é a nota complementar registrada (ver
core.views.florestal._medicoes_externas) — não é pista de erro.
"""
from collections import defaultdict
from datetime import timedelta

# Janela da busca da entrada pelo número (a mesma filial não repete o nº
# dentro dela): um pouco antes da NF (data trocada) até meio ano depois.
ANTES = timedelta(days=3)
DEPOIS = timedelta(days=180)


def _fmt(d):
    return d.strftime("%d/%m/%Y") if d else "?"


def _filial_curta(filial):
    """"1004 – NBU" → "NBU"."""
    return (filial or "").split("–")[-1].strip()


def pistas(notas):
    """`notas`: as notas em aberto do retrato, dicts com romaneio, nota,
    data_nf, tipo, bp, status e filial_fs. Devolve {(romaneio, nota): pista}."""
    from core.models import Filial, MedicaoCliente, ZCP015Lancamento, ZSD033NLancamento
    from core.services.medicao_clientes import cruzar, normalizar_bp
    from core.views.florestal import _emissor_por_centro, _nota

    if not notas:
        return {}
    out = {}
    fs = [n for n in notas if n.get("status") == "EM_ABERTO" and n.get("tipo") == "FS"]
    cli = [n for n in notas if n.get("status") == "EM_ABERTO" and n.get("tipo") == "CLIENTE"]
    for n in notas:
        if n.get("status") == "SEM_FATOR":
            out[(n["romaneio"], n["nota"])] = {"motivo": "SEM_FATOR",
                                               "texto": "Nota em tonelada sem fator de conversão do mês"}

    if fs:
        sigla = dict(Filial.objects.values_list("codigo", "sigla"))
        emissor_de = _emissor_por_centro()
        centro = {(r, _nota(nf)): c for r, nf, c in ZSD033NLancamento.objects.filter(
            nr_romaneio__in={n["romaneio"] for n in fs}).values_list("nr_romaneio", "nr_nota_fiscal", "centro_vendedor")}
        entradas = defaultdict(list)
        numeros = sorted({str(n["nota"]).strip() for n in fs})
        for i in range(0, len(numeros), 500):
            for nf, dnf, pes, bp, vol, rom, filial in (
                    ZCP015Lancamento.objects.filter(nr_nota_fiscal__in=numeros[i:i + 500],
                                                    nome_fornecedor__istartswith="FS FLORESTAL")
                    .values_list("nr_nota_fiscal", "data_nota_fiscal", "data_pesagem", "bp_fornecedor",
                                 "volume_m3", "nr_romaneio", "filial_destino")):
                entradas[(_nota(nf), _nota(bp))].append((dnf, pes, vol or 0.0, rom, sigla.get(filial) or filial))
        for n in fs:
            emissor = emissor_de.get(centro.get((n["romaneio"], _nota(n["nota"]))))
            data = n.get("data_nf")
            ents = [e for e in entradas.get((_nota(n["nota"]), emissor), [])
                    if not data or not (e[1] or e[0]) or data - ANTES <= (e[1] or e[0]) <= data + DEPOIS]
            zeradas = [e for e in ents if not e[2]]
            com_volume = [e for e in ents if e[2]]
            if zeradas:
                e = min(zeradas, key=lambda x: x[1] or x[0])
                pista = {"motivo": "ENTRADA_SEM_VOLUME",
                         "texto": f"Entrada só fiscal (volume 0) na filial {e[4]} em {_fmt(e[1] or e[0])}"
                                  " — nota de complemento"}
            elif com_volume:
                e = com_volume[0]
                pista = {"motivo": "ENTRADA_OUTRA_DATA",
                         "texto": f"Entrada de {e[2]:.2f} m³ na filial {e[4]} em {_fmt(e[1])} com a data da NF "
                                  f"{_fmt(e[0])} (a nota é de {_fmt(data)})"}
            else:
                destino = _filial_curta(n.get("filial_fs"))
                pista = {"motivo": "SEM_ENTRADA",
                         "texto": "Sem entrada na ZCP015" + (f" (destino previsto: {destino})" if destino else ""),
                         "filial": destino}
            out[(n["romaneio"], n["nota"])] = pista

    if cli:
        numeros = sorted({str(n["nota"]).strip() for n in cli})
        linhas = []
        for i in range(0, len(numeros), 500):
            linhas += list(MedicaoCliente.objects.filter(nota_fiscal__in=numeros[i:i + 500]).values())
        por_nota = defaultdict(list)
        for l in cruzar(linhas) if linhas else []:
            por_nota[(normalizar_bp(l["bp_cliente"]), _nota(l["nota_fiscal"]))].append(l)
        rotulo = {"ambigua": "ambígua", "nao_encontrada": "sem nota na ZSD033N", "fora_periodo": "fora do período"}
        for n in cli:
            ls = por_nota.get((normalizar_bp(n.get("bp")), _nota(n["nota"])), [])
            if ls:
                l = ls[0]
                if l["situacao"] == "casada":
                    porque = (f"casou com a NF de {_fmt(l['data_nota'])}" if l["data_nota"] != n.get("data_nf")
                              else "duplicada")
                else:
                    porque = rotulo.get(l["situacao"], l["situacao"] or "")
                pista = {"motivo": "MEDICAO_NAO_CASOU",
                         "texto": f"Na Medição Clientes em {_fmt(l['data_pesagem'])}, mas {porque}"}
            else:
                pista = {"motivo": "SEM_MEDICAO", "texto": "Sem linha na Medição Clientes"}
            out[(n["romaneio"], n["nota"])] = pista
    return out
