"""Importação que grava só a DIFERENÇA — para KOB1, FBL1N e Medição Clientes.

Essas três não têm chave natural por linha: a KOB1 emite lançamentos de
rateio idênticos em todas as colunas (todos valem), a FBL1N repete o nº do
documento em várias partidas e a Medição Clientes pode ter a mesma nota duas
vezes. Por isso a importação TROCAVA o grupo inteiro (KOB1: mês + ordem;
FBL1N: mês; Medição: a tabela), apagando e regravando tudo — e cada
importação, mesmo de um arquivo igual, fazia todas as máquinas copiarem o
banco inteiro (225 MB) de novo (core/sync_linhas.py: TABELAS_GRANDES).

Aqui a troca vira uma diferença de MULTICONJUNTO dentro dos grupos tocados:
cada linha do arquivo "casa" com uma linha gravada idêntica (todas as colunas
comparadas, ver _canon); linha do arquivo sem par é inserida, linha gravada
sem par é apagada. O resultado é exatamente o da troca — mesmas linhas, na
mesma quantidade, inclusive as duplicadas —, mas só o que mudou é gravado.
Arquivo reimportado igual = zero gravações. (21/11/2026)
"""
from collections import defaultdict

from django.db import connections

from core.views.romaneios import _DATA_ISO, _canon

_LOTE = 500


def _chave(v):
    """O mesmo que romaneios._canon, rápido nos tipos comuns (texto, inteiro,
    decimal): a KOB1 tem 64 mil linhas × 16 colunas, e o _canon genérico
    levava 10 s de 17. Data e outros tipos caem no _canon."""
    tipo = type(v)
    if v is None:
        return None
    if tipo is str:
        s = v.strip()
        if not s:
            return None
        if len(s) >= 10 and s[4] == "-" and s[:4].isdigit():
            m = _DATA_ISO.match(s)
            if m:
                return m.group(1) if m.group(2) in (None, "00:00:00") else f"{m.group(1)} {m.group(2)}"
        return s
    if tipo is int:
        f = round(float(v), 6)
        return str(int(f)) if f.is_integer() else repr(f)
    if tipo is float:
        if v != v:   # NaN
            return None
        f = round(v, 6)
        return str(int(f)) if f.is_integer() else repr(f)
    return _canon(v)


def ler_existentes(alias, tabela, colunas, onde, params):
    """[(id, [valores na ordem de `colunas`])] das linhas gravadas que
    satisfazem `onde` (SQL com %s)."""
    sql = f"SELECT id, {', '.join(colunas)} FROM {tabela} WHERE {onde}"
    with connections[alias].cursor() as cur:
        cur.execute(sql, params)
        return [(linha[0], list(linha[1:])) for linha in cur.fetchall()]


def diferenca(existentes, registros, itens=None):
    """`existentes`: [(id, valores)] dos grupos tocados; `registros`: valores
    do arquivo (mesma ordem de colunas). Devolve (ids_apagar, novos, iguais);
    `novos` são os registros sem par — ou, com `itens` (mesma ordem dos
    registros, ex.: objetos do modelo), os itens correspondentes."""
    livres = defaultdict(list)
    for pk, valores in existentes:
        livres[tuple(map(_chave, valores))].append(pk)
    novos, iguais = [], 0
    for i, r in enumerate(registros):
        par = livres.get(tuple(map(_chave, r)))
        if par:
            par.pop()
            iguais += 1
        else:
            novos.append(itens[i] if itens is not None else r)
    apagar = sorted(pk for ids in livres.values() for pk in ids)
    return apagar, novos, iguais


def apagar_ids(alias, tabela, ids):
    with connections[alias].cursor() as cur:
        for i in range(0, len(ids), _LOTE):
            lote = ids[i:i + _LOTE]
            cur.execute(f"DELETE FROM {tabela} WHERE id IN ({', '.join(['%s'] * len(lote))})", lote)
