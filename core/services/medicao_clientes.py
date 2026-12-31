"""
Cruzamento da Medição Clientes com a ZSD033N (core/models.py::MedicaoCliente).

Chave: BP do cliente + nº da nota da FS Florestal (os dois sem zeros à
esquerda). O nº sozinho não serve: cada filial da FS Florestal tem a sua
numeração, e o mesmo nº aparece para outro cliente (as notas de jan–mar/2025
da planilha existem na ZSD033N só para outro BP, em 2026). Com o BP, medido
em 14/11/2026 sobre 3.288 linhas: 2.674 casam com uma nota só e 27 têm duas
candidatas (o mesmo cliente comprou de filiais diferentes, com o mesmo nº)
— aí vale a de data mais próxima da pesagem. A pesagem pode vir ANTES da
data da nota na planilha (visto em 800159/4243), então não dá para exigir
"nota ≤ pesagem".

Situação de cada linha:
- casada:         uma nota da ZSD033N (ou a de data mais próxima);
- ambigua:        duas candidatas à mesma distância da pesagem;
- fora_periodo:   sem nota, e a pesagem é anterior à ZSD033N importada;
- nao_encontrada: sem nota dentro do período da ZSD033N.

UNIDADE: a quantidade medida está na unidade do MATERIAL DE VENDA da nota
(MaterialVenda.unidade_medida do material da ZSD033N; 1300020 é TO). A coluna
de unidade da planilha não vale (decisão de 18/11/2026: vinha "TO" em nota de
m³ e será removida da planilha).

Alertas (independentes da situação):
- sem_medicao:       quantidade vazia ou zero (191 linhas no 1º arquivo);
- divergente:        |medido − faturado| > 30% do faturado.

DUPLICADAS (removidas da lista e dos totais; a planilha não muda): linhas que
caem na MESMA nota da ZSD033N. Nem toda repetição de BP + nº é duplicata —
o cliente pode ter duas notas reais com o mesmo nº, de filiais diferentes
(800159/4243: notas de 17/12 e 30/01, medidas em 23/12 e 30/01). Por isso,
quando há mais de uma nota candidata, as linhas são distribuídas uma para
cada nota pela data mais próxima, e só o que sobra na mesma nota é
duplicata. Sem nota na ZSD033N, duplicata é a linha igual (mesma data e
quantidade). Fica a linha com quantidade e, empatando, a de pesagem mais
próxima da data da nota. No 1º arquivo: 90 notas repetidas, 37 com linhas
idênticas.
"""
from collections import Counter, defaultdict

from django.db.models import Min

from core.models import MaterialVenda, ZSD033NLancamento

LIMITE_DIVERGENCIA_PCT = 30.0


def normalizar_nota(v):
    """Nº de nota sem zeros à esquerda; aceita número do Excel (24.0 → "24")."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip().lstrip("0")


def normalizar_bp(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip().lstrip("0")


def _candidatas(notas):
    """{(bp, nota): [nota da ZSD033N agrupada]} — as linhas de uma mesma nota
    (mesma data e centro) são somadas."""
    unidade_mat = dict(MaterialVenda.objects.values_list("codigo", "unidade_medida"))
    grupos = {}
    lista = sorted(notas)
    for i in range(0, len(lista), 500):
        for (bp, nota, data, centro, vol, un, mat, rom, contrato,
             cliente) in (ZSD033NLancamento.objects
                          .filter(nr_nota_fiscal__in=lista[i:i + 500])
                          .values_list("bp_cliente", "nr_nota_fiscal", "data_documento",
                                       "centro_vendedor", "volume_m3", "unidade",
                                       "material_codigo", "nr_romaneio", "contrato_venda",
                                       "nome_cliente")):
            k = (normalizar_bp(bp), normalizar_nota(nota), data, centro)
            g = grupos.setdefault(k, {
                "data_nota": data, "centro": centro, "faturado": 0.0,
                "unidade_faturada": unidade_mat.get(mat) or (un or ""),
                "material": mat, "romaneios": set(), "contratos": set(), "cliente_sap": cliente,
            })
            g["faturado"] += vol or 0.0
            if rom:
                g["romaneios"].add(rom)
            if contrato:
                g["contratos"].add(contrato)
    por_chave = defaultdict(list)
    for (bp, nota, _d, _c), g in grupos.items():
        g["romaneios"] = ", ".join(sorted(g["romaneios"]))
        g["contratos"] = ", ".join(sorted(g["contratos"]))
        g["faturado"] = round(g["faturado"], 3)
        por_chave[(bp, nota)].append(g)
    return por_chave


def _distancia(m, c):
    pes = m["data_pesagem"]
    return abs((c["data_nota"] - pes).days) if pes and c["data_nota"] else 10 ** 6


def _distribuir(linhas, cands):
    """Uma linha da planilha por nota candidata, pela data mais próxima
    (pares de menor distância primeiro). Devolve {índice da linha: índice da
    nota ou "ambigua"}; linha que sobra vai para a nota mais próxima (e lá
    vira duplicata)."""
    destino = {}
    if len(linhas) == 1:
        dist = sorted((_distancia(linhas[0][1], c), j) for j, c in enumerate(cands))
        empate = len(dist) > 1 and dist[0][0] == dist[1][0]
        destino[linhas[0][0]] = "ambigua" if empate else dist[0][1]
        return destino
    pares = sorted((_distancia(m, c), i, j) for i, m in linhas for j, c in enumerate(cands))
    usadas = set()
    for _d, i, j in pares:
        if i not in destino and j not in usadas:
            destino[i] = j
            usadas.add(j)
    for i, m in linhas:
        if i not in destino:
            destino[i] = min(range(len(cands)), key=lambda j: _distancia(m, cands[j]))
    return destino


def _melhor(m, c):
    """Ordem para escolher qual linha fica entre duplicadas (menor = melhor):
    com quantidade, depois a pesagem mais próxima da nota, depois a mais
    recente na planilha."""
    return (0 if m["quantidade"] else 1,
            _distancia(m, c) if c else 0,
            -(m.get("linha_planilha") or 0))


def cruzar(medicoes):
    """`medicoes`: lista de dicts (values() do MedicaoCliente). Devolve as
    mesmas linhas com o resultado do cruzamento; as duplicadas vêm com
    `duplicada=True` (quem chama decide se mostra)."""
    chaves = [(normalizar_bp(m["bp_cliente"]), normalizar_nota(m["nota_fiscal"])) for m in medicoes]
    por_chave = _candidatas({n for _bp, n in chaves if n})
    inicio_zsd = ZSD033NLancamento.objects.aggregate(m=Min("data_documento"))["m"]

    grupos = defaultdict(list)
    for i, (m, chave) in enumerate(zip(medicoes, chaves)):
        grupos[chave].append((i, m))

    destino, duplicadas = {}, set()
    for chave, linhas in grupos.items():
        cands = por_chave.get(chave, [])
        if cands:
            d = _distribuir(linhas, cands)
            destino.update(d)
            por_nota = defaultdict(list)
            for i, m in linhas:
                if d[i] != "ambigua":
                    por_nota[d[i]].append((i, m))
            for j, ls in por_nota.items():
                ls.sort(key=lambda x: _melhor(x[1], cands[j]))
                duplicadas.update(i for i, _m in ls[1:])
        else:
            iguais = defaultdict(list)
            for i, m in linhas:
                iguais[(m["data_pesagem"], m["quantidade"])].append((i, m))
            for ls in iguais.values():
                ls.sort(key=lambda x: _melhor(x[1], None))
                duplicadas.update(i for i, _m in ls[1:])

    saida = []
    for i, (m, chave) in enumerate(zip(medicoes, chaves)):
        cands = por_chave.get(chave, [])
        escolha, situacao = None, None
        if not cands:
            situacao = ("fora_periodo" if inicio_zsd and m["data_pesagem"]
                        and m["data_pesagem"] < inicio_zsd else "nao_encontrada")
        elif destino[i] == "ambigua":
            situacao = "ambigua"
        else:
            escolha, situacao = cands[destino[i]], "casada"

        qtd = m["quantidade"]
        r = {**m, "situacao": situacao, "candidatas": len(cands),
             "sem_medicao": not qtd, "duplicada": i in duplicadas,
             "data_nota": None, "centro": "", "faturado": None, "unidade_faturada": "",
             "romaneios": "", "contratos": "", "material": "",
             "diferenca": None, "diferenca_pct": None, "divergente": False}
        if escolha:
            r.update({k: escolha[k] for k in ("data_nota", "centro", "faturado", "unidade_faturada",
                                              "romaneios", "contratos", "material")})
            if qtd and escolha["faturado"]:
                r["diferenca"] = round(qtd - escolha["faturado"], 3)
                r["diferenca_pct"] = round(100 * r["diferenca"] / escolha["faturado"], 2)
                r["divergente"] = abs(r["diferenca_pct"]) > LIMITE_DIVERGENCIA_PCT
        saida.append(r)
    return saida


def resumo(linhas):
    """Contagens e volumes do cruzamento (por unidade, para não somar TO com m³).
    As duplicadas só entram na contagem delas."""
    removidas = sum(1 for l in linhas if l["duplicada"])
    linhas = [l for l in linhas if not l["duplicada"]]
    sit = Counter(l["situacao"] for l in linhas)
    por_unidade = defaultdict(lambda: {"medido": 0.0, "faturado": 0.0, "linhas": 0})
    for l in linhas:
        if l["situacao"] == "casada" and l["quantidade"]:
            u = por_unidade[(l["unidade_faturada"] or "?").upper()]
            u["medido"] += l["quantidade"]
            u["faturado"] += l["faturado"] or 0.0
            u["linhas"] += 1
    unidades = []
    for un, u in sorted(por_unidade.items()):
        dif = u["medido"] - u["faturado"]
        unidades.append({"unidade": un, "linhas": u["linhas"], "medido": round(u["medido"], 3),
                         "faturado": round(u["faturado"], 3), "diferenca": round(dif, 3),
                         "diferenca_pct": round(100 * dif / u["faturado"], 2) if u["faturado"] else None})
    return {
        "total": len(linhas),
        "casada": sit["casada"], "ambigua": sit["ambigua"],
        "fora_periodo": sit["fora_periodo"], "nao_encontrada": sit["nao_encontrada"],
        "sem_medicao": sum(1 for l in linhas if l["sem_medicao"]),
        "duplicadas_removidas": removidas,
        "divergente": sum(1 for l in linhas if l["divergente"]),
        "por_unidade": unidades,
    }
