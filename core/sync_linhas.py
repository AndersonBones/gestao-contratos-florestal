"""
Sincronização POR LINHA da cópia local — em vez de copiar o banco de rede
inteiro (168 MB) a cada gravação, traz só as linhas que mudaram.

Como funciona:
- Na REDE, triggers anotam em `_mudanca` (seq, tabela, chave) cada linha
  inserida, alterada ou apagada. Ficam no próprio banco, então pegam tudo:
  ORM, SQL cru, management command e máquina com versão antiga do app. São
  (re)instalados depois de todo migrate (core/apps.py).
- Na cópia LOCAL, `_sync_local` guarda até que `seq` ela já tem. Sincronizar
  é: ler na rede as anotações depois desse seq e as linhas atuais dessas
  chaves (tudo numa transação de leitura só, então é uma foto consistente) e
  aplicar na cópia local (apaga as chaves e insere o que existe na rede) numa
  transação só. Como o SQLite tem um escritor por vez, os seq saem em ordem e
  sem buraco.

As tabelas do SAP com importação GRANDE (TABELAS_GRANDES) ficam de fora de
propósito: uma importação da KOB1 regrava dezenas de milhares de linhas, e
anotar cada uma dobraria o tempo da importação pelo SMB. A ZCP015, a ZSD033N
e o SGF saíram dessa lista em 18/11/2026: as importações delas passaram a
gravar só o que mudou (core/views/romaneios.py::_so_alteradas) — poucas
centenas de linhas por dia —, e uma importação grande delas cai sozinha na
cópia inteira pelo LIMITE_LINHAS. Nelas a "impressão digital" que
manda fazer cópia inteira quando muda é:
- o `sqlite_sequence` da tabela, para INSERÇÃO: as tabelas do Django são
  AUTOINCREMENT e as importações nunca informam o id, então toda inserção
  (inclusive o INSERT OR REPLACE da ZCP015/ZSD033N) sobe esse número. Sem
  trigger de INSERT de propósito: medido em 14/11/2026 no banco real, um
  trigger de INSERT (mesmo vazio) levava a importação de 50 mil linhas da
  KOB1 de 0,6 s para 2,1 s; o de DELETE não custava nada;
- um contador em `_mudanca_grande`, subido pelos triggers de DELETE e
  UPDATE.
Só um INSERT manual com id explícito menor que o maior da tabela passaria
despercebido — o app não faz isso, e o "Atualizar" (cópia inteira) cobre.

Cópia inteira continua sendo usada quando (PrecisaCopiaInteira):
- a cópia local não tem estado (veio de versão antiga do app);
- o schema da rede mudou (migrate) — o cookie de schema do cabeçalho;
- uma tabela do SAP mudou;
- o histórico que esta máquina precisa já foi limpo (podar_historico);
- há mais de LIMITE_LINHAS linhas para trazer.
"""
import json
import logging
import os
import sqlite3

logger = logging.getLogger(__name__)

TABELA_MUDANCA = "_mudanca"
TABELA_GRANDES = "_mudanca_grande"
TABELA_META = "_mudanca_meta"
TABELA_ESTADO_LOCAL = "_sync_local"
PREFIXO_TRIGGER = "_mud_"

# Tabelas cuja importação regrava muitas linhas de uma vez. Vazia desde
# 21/11/2026: KOB1, FBL1N e Medição Clientes (as últimas) passaram a gravar
# só a diferença (core/services/importacao_diff.py) e ganharam os triggers
# por linha, como a ZCP015/ZSD033N/SGF em 18/11. Uma importação que ainda
# mexa em muita coisa (carga inicial, planilha reordenada) cai sozinha na
# cópia inteira pelo LIMITE_LINHAS. Tabela nova de importação que regrave
# tudo a cada vez entra aqui até gravar só o que mudou.
TABELAS_GRANDES = frozenset()

# Sem trigger nenhum: as tabelas da própria sincronização e a de migrações
# (que só muda em migrate, e migrate já força cópia inteira).
_SEM_TRIGGER = frozenset({
    "django_migrations", TABELA_MUDANCA, TABELA_GRANDES, TABELA_META, TABELA_ESTADO_LOCAL,
})

# Acima disso, a cópia inteira sai mais barata que buscar linha a linha.
LIMITE_LINHAS = 5000
# Quantas chaves por "IN (...)" (o SQLite aceita até 32766 parâmetros).
_LOTE = 500
# Quanto tempo o histórico fica na rede (podar_historico).
DIAS_HISTORICO = 30


class PrecisaCopiaInteira(Exception):
    """A sincronização por linha não serve agora — o motivo vai na mensagem."""


# ── Cabeçalho do SQLite (100 primeiros bytes) ──────────────────────────────

def ler_cabecalho(caminho):
    with open(caminho, "rb") as f:
        cab = f.read(100)
    if len(cab) < 100 or not cab.startswith(b"SQLite format 3\x00"):
        raise sqlite3.DatabaseError(f"Cabeçalho SQLite inválido: {caminho}")
    return cab


def contador_alteracoes(cab):
    """Bytes 24-27: sobe a cada transação de escrita (journal DELETE)."""
    return cab[24:28].hex()


def cookie_schema(cab):
    """Bytes 40-43: sobe a cada mudança de schema (migrate, trigger)."""
    return int.from_bytes(cab[40:44], "big")


# ── Utilitários ────────────────────────────────────────────────────────────

def _q(nome):
    return '"' + nome.replace('"', '""') + '"'


def _literal(texto):
    return "'" + texto.replace("'", "''") + "'"


def _lotes(valores):
    valores = list(valores)
    try:
        valores.sort()  # chaves vizinhas caem na mesma página: menos leitura
    except TypeError:
        pass
    for i in range(0, len(valores), _LOTE):
        yield valores[i:i + _LOTE]


def _chave_primaria(cur, tabela):
    """Nome da coluna da chave primária, ou None se não houver uma só."""
    cur.execute(f"PRAGMA table_info({_q(tabela)})")
    pk = [linha[1] for linha in cur.fetchall() if linha[5]]
    return pk[0] if len(pk) == 1 else None


def _colunas(cur, tabela):
    cur.execute(f"PRAGMA table_info({_q(tabela)})")
    return [linha[1] for linha in cur.fetchall()]


def _existe_tabela(cur, tabela):
    cur.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (tabela,))
    return cur.fetchone() is not None


# ── Instalação na rede ─────────────────────────────────────────────────────

def _triggers_da_tabela(tabela, pk, autoincrement):
    """{nome: sql} dos triggers (insert/update/delete) da tabela."""
    t, lit = _q(tabela), _literal(tabela)
    if pk is None or tabela in TABELAS_GRANDES:
        sobe = f"UPDATE {TABELA_GRANDES} SET versao = versao + 1 WHERE tabela = {lit};"
        corpo = {"UPDATE": sobe, "DELETE": sobe}
        if not autoincrement:
            corpo["INSERT"] = sobe  # sem sqlite_sequence para denunciar a inserção
    else:
        k = _q(pk)
        anota = f"INSERT INTO {TABELA_MUDANCA} (tabela, chave) VALUES ({lit}, %s.{k});"
        corpo = {
            "INSERT": anota % "NEW",
            # A chave pode ter mudado: anota a antiga (sumiu) e a nova.
            "UPDATE": anota % "OLD" + f" INSERT INTO {TABELA_MUDANCA} (tabela, chave) "
                      f"SELECT {lit}, NEW.{k} WHERE NEW.{k} IS NOT OLD.{k};",
            "DELETE": anota % "OLD",
        }
    triggers = {}
    for ev, sufixo in (("INSERT", "i"), ("UPDATE", "u"), ("DELETE", "d")):
        if ev not in corpo:
            continue
        nome = f"{PREFIXO_TRIGGER}{tabela}_{sufixo}"
        triggers[nome] = f"CREATE TRIGGER {_q(nome)} AFTER {ev} ON {t} BEGIN {corpo[ev]} END"
    return triggers


def instalar(cur):
    """
    Cria as tabelas da sincronização e deixa os triggers de TODAS as tabelas
    como devem estar (cria os que faltam, recria os que mudaram, apaga os de
    tabela que não existe mais). Idempotente: sem mudança, não mexe no schema
    — senão todo migrate forçaria cópia inteira em todas as máquinas.

    `cur` é um cursor DB-API (do Django ou do sqlite3) — rodar dentro de uma
    transação. Sem parâmetros nas queries (só literais escapados): o cursor
    do Django usa `%s` e o do sqlite3 usa `?`, e com DEBUG o do Django ainda
    formata o SQL com `%` para o log.
    """
    cur.execute(
        f"CREATE TABLE IF NOT EXISTS {TABELA_MUDANCA} ("
        "seq INTEGER PRIMARY KEY AUTOINCREMENT, "
        "tabela TEXT NOT NULL, "
        "chave, "  # sem tipo: guarda inteiro como inteiro e texto como texto
        "quando REAL NOT NULL DEFAULT (julianday('now')))"
    )
    cur.execute(
        f"CREATE TABLE IF NOT EXISTS {TABELA_GRANDES} ("
        "tabela TEXT PRIMARY KEY, versao INTEGER NOT NULL DEFAULT 0)"
    )
    cur.execute(f"CREATE TABLE IF NOT EXISTS {TABELA_META} (chave TEXT PRIMARY KEY, valor)")

    cur.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    tabelas = [(nome, sql) for (nome, sql) in cur.fetchall() if nome not in _SEM_TRIGGER]

    desejados = {}
    grandes = []
    for tabela, sql_tabela in tabelas:
        pk = _chave_primaria(cur, tabela)
        if pk is None or tabela in TABELAS_GRANDES:
            grandes.append(tabela)
            cur.execute(f"INSERT OR IGNORE INTO {TABELA_GRANDES} (tabela, versao) "
                        f"VALUES ({_literal(tabela)}, 0)")
        autoincrement = "AUTOINCREMENT" in (sql_tabela or "").upper()
        desejados.update(_triggers_da_tabela(tabela, pk, autoincrement))

    # Tabela que saiu de TABELAS_GRANDES (ou sumiu): sai da impressão
    # digital. Se ficasse, o sqlite_sequence dela (_versoes_grandes) seguiria
    # mandando fazer cópia inteira a cada inserção. Só dado, não schema.
    # (Lista vazia: apaga tudo. "NOT IN (NULL)" nunca é verdadeiro no SQL —
    # foi assim que KOB1/FBL1N/Medição ficavam presas aqui em 21/11/2026.)
    if grandes:
        cur.execute(f"DELETE FROM {TABELA_GRANDES} WHERE tabela NOT IN "
                    f"({', '.join(_literal(t) for t in grandes)})")
    else:
        cur.execute(f"DELETE FROM {TABELA_GRANDES}")

    cur.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger' "
                f"AND substr(name, 1, {len(PREFIXO_TRIGGER)}) = {_literal(PREFIXO_TRIGGER)}")
    existentes = dict(cur.fetchall())

    for nome, sql in existentes.items():
        if desejados.get(nome) != sql:
            cur.execute(f"DROP TRIGGER {_q(nome)}")
    criados = 0
    for nome, sql in desejados.items():
        if existentes.get(nome) != sql:
            cur.execute(sql)
            criados += 1
    if criados:
        logger.info("Sincronização por linha: %d trigger(s) criado(s)/recriado(s)", criados)
    return criados


def _corte_da_poda(con, dias):
    """Maior seq com mais de `dias`, ou None se não há nada a apagar. seq e
    quando crescem juntos, então basta andar pela chave (seq) desde o começo
    até a primeira anotação recente: lê só o que vai ser apagado. No caso
    comum (nada antigo) é uma linha só."""
    limite = "julianday('now') - ?"
    primeira = con.execute(f"SELECT quando < {limite} FROM {TABELA_MUDANCA} ORDER BY seq LIMIT 1",
                           (dias,)).fetchone()
    if not primeira or not primeira[0]:
        return None
    recente = con.execute(f"SELECT seq FROM {TABELA_MUDANCA} WHERE quando >= {limite} "
                          "ORDER BY seq LIMIT 1", (dias,)).fetchone()
    if recente is None:
        return con.execute(f"SELECT max(seq) FROM {TABELA_MUDANCA}").fetchone()[0]
    return con.execute(f"SELECT max(seq) FROM {TABELA_MUDANCA} WHERE seq < ?",
                       (recente[0],)).fetchone()[0]


def podar_historico(caminho_rede, dias=DIAS_HISTORICO):
    """Apaga da rede as anotações com mais de `dias`. Quem ainda precisava
    delas (máquina parada há mais tempo que isso) vê `podado_ate` e faz
    cópia inteira. Devolve quantas apagou.

    O corte é lido ANTES de travar e sem varrer a tabela: antes, o `max(seq)
    WHERE quando < …` varria a _mudanca inteira (427 mil linhas, sem índice
    em `quando`) segurando o BEGIN IMMEDIATE — pela VPN, 5 min com as outras
    máquinas sem gravar ("Banco de dados ocupado", 13/12/2026). Ler fora do
    lock é seguro: só entram linhas novas (seq maior, quando mais recente)."""
    con = sqlite3.connect(caminho_rede, isolation_level=None, timeout=20)
    try:
        cur = con.cursor()
        if not _existe_tabela(cur, TABELA_MUDANCA):
            return 0
        corte = _corte_da_poda(con, dias)
        if corte is None:
            return 0
        con.execute("BEGIN IMMEDIATE")
        try:
            apagadas = con.execute(f"DELETE FROM {TABELA_MUDANCA} WHERE seq <= ?",
                                   (corte,)).rowcount
            con.execute(
                f"INSERT INTO {TABELA_META} (chave, valor) VALUES ('podado_ate', ?) "
                "ON CONFLICT(chave) DO UPDATE SET valor = max(valor, excluded.valor)",
                (corte,))
            con.execute("COMMIT")
            return apagadas
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()


# ── Estado da cópia local ──────────────────────────────────────────────────

def _versoes_grandes(cur):
    """Impressão digital (JSON ordenado) das tabelas do SAP — contador de
    DELETE/UPDATE e sqlite_sequence (inserção) de cada uma —, ou None se a
    rede ainda não tem a sincronização por linha instalada."""
    if not _existe_tabela(cur, TABELA_GRANDES):
        return None
    # sqlite_sequence sempre existe aqui: a própria _mudanca é AUTOINCREMENT.
    cur.execute(f"SELECT g.tabela, g.versao, s.seq FROM {TABELA_GRANDES} g "
                "LEFT JOIN sqlite_sequence s ON s.name = g.tabela ORDER BY g.tabela")
    return json.dumps({t: [v, s] for t, v, s in cur.fetchall()}, sort_keys=True)


def ler_estado_local(caminho_local):
    """{'seq', 'schema', 'grandes', 'contador'} da cópia local, ou None se ela
    não tem estado (não existe, ou veio de uma versão antiga do app)."""
    if not os.path.exists(caminho_local):
        return None
    con = sqlite3.connect(caminho_local, timeout=20)
    try:
        linhas = con.execute(f"SELECT chave, valor FROM {TABELA_ESTADO_LOCAL}").fetchall()
    except sqlite3.OperationalError:
        return None
    finally:
        con.close()
    estado = dict(linhas)
    if "schema" not in estado:
        return None
    return {
        "seq": estado.get("seq"),
        "schema": estado["schema"],
        "grandes": estado.get("grandes"),
        "contador": estado.get("contador"),
    }


def _gravar_estado(con, estado):
    con.execute(f"CREATE TABLE IF NOT EXISTS {TABELA_ESTADO_LOCAL} (chave TEXT PRIMARY KEY, valor)")
    con.execute(f"DELETE FROM {TABELA_ESTADO_LOCAL}")
    con.executemany(f"INSERT INTO {TABELA_ESTADO_LOCAL} (chave, valor) VALUES (?, ?)",
                    list(estado.items()))


def preparar_copia_inteira(caminho_tmp, contador):
    """
    Depois de copiar o arquivo inteiro (ainda no temporário, antes de virar a
    cópia local): anota de que ponto da rede ele é e tira os triggers. Sem
    tirar, aplicar as mudanças na cópia local dispararia os triggers dela
    também — inútil, e encheria a `_mudanca` local à toa.

    Devolve o estado gravado.
    """
    cab = ler_cabecalho(caminho_tmp)  # ANTES de mexer: o cookie ainda é o da rede
    con = sqlite3.connect(caminho_tmp, isolation_level=None, timeout=20)
    try:
        cur = con.cursor()
        seq = None
        if _existe_tabela(cur, TABELA_MUDANCA):
            seq = con.execute(f"SELECT coalesce(max(seq), 0) FROM {TABELA_MUDANCA}").fetchone()[0]
            # A anotação pode ter sido podada até depois do último seq que
            # sobrou (podar apaga tudo o que é antigo): o seq da foto é pelo
            # menos o sqlite_sequence.
            linha = con.execute("SELECT seq FROM sqlite_sequence WHERE name = ?",
                                (TABELA_MUDANCA,)).fetchone()
            if linha and linha[0] > seq:
                seq = linha[0]
        estado = {
            "seq": seq,
            "schema": cookie_schema(cab),
            "grandes": _versoes_grandes(cur),
            "contador": contador,
        }
        con.execute("BEGIN")
        try:
            triggers = con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND substr(name, 1, ?) = ?",
                (len(PREFIXO_TRIGGER), PREFIXO_TRIGGER)).fetchall()
            for (nome,) in triggers:
                con.execute(f"DROP TRIGGER {_q(nome)}")
            _gravar_estado(con, estado)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        # WAL já no arquivo: a cópia local é lida pelo Django enquanto a
        # sincronização grava nela.
        con.execute("PRAGMA journal_mode=WAL")
    finally:
        con.close()
    return estado


# ── Sincronização por linha ────────────────────────────────────────────────

def _ler_mudancas_da_rede(caminho_rede, estado):
    """Tudo o que a cópia local precisa, lido numa transação de leitura só
    (foto consistente). O lock SHARED fica aberto só durante essas leituras."""
    con = sqlite3.connect(caminho_rede, isolation_level=None, timeout=20)
    try:
        cur = con.cursor()
        con.execute("BEGIN")
        con.execute("SELECT count(*) FROM sqlite_master").fetchone()
        try:
            cab = ler_cabecalho(caminho_rede)
            if cookie_schema(cab) != estado["schema"]:
                raise PrecisaCopiaInteira("o schema da rede mudou (migrate)")
            grandes = _versoes_grandes(cur)
            if grandes is None:
                raise PrecisaCopiaInteira("a rede ainda não tem a sincronização por linha")
            if grandes != estado["grandes"]:
                raise PrecisaCopiaInteira("tabela do SAP importada")
            linha = con.execute(f"SELECT valor FROM {TABELA_META} WHERE chave = 'podado_ate'").fetchone()
            if linha and estado["seq"] < linha[0]:
                raise PrecisaCopiaInteira("o histórico de mudanças já foi limpo")

            mudancas = con.execute(
                f"SELECT seq, tabela, chave FROM {TABELA_MUDANCA} WHERE seq > ? ORDER BY seq LIMIT ?",
                (estado["seq"], LIMITE_LINHAS + 1)).fetchall()
            if len(mudancas) > LIMITE_LINHAS:
                raise PrecisaCopiaInteira(f"mais de {LIMITE_LINHAS} linhas alteradas")

            chaves_por_tabela = {}
            for _seq, tabela, chave in mudancas:
                chaves_por_tabela.setdefault(tabela, set()).add(chave)

            tabelas = {}
            for tabela, chaves in chaves_por_tabela.items():
                pk = _chave_primaria(cur, tabela)
                if pk is None:
                    raise PrecisaCopiaInteira(f"tabela sem chave única: {tabela}")
                colunas = _colunas(cur, tabela)
                lista_cols = ", ".join(_q(c) for c in colunas)
                linhas = []
                for lote in _lotes(chaves):
                    marcas = ", ".join("?" * len(lote))
                    linhas += con.execute(
                        f"SELECT {lista_cols} FROM {_q(tabela)} WHERE {_q(pk)} IN ({marcas})",
                        lote).fetchall()
                tabelas[tabela] = (pk, colunas, chaves, linhas)

            novo_seq = mudancas[-1][0] if mudancas else estado["seq"]
            return tabelas, novo_seq, contador_alteracoes(cab), len(mudancas)
        finally:
            con.execute("ROLLBACK")
    finally:
        con.close()


def sincronizar_por_linha(caminho_rede, caminho_local):
    """
    Traz para a cópia local as linhas que mudaram na rede desde a última
    sincronização. Devolve (estado_novo, quantas_anotacoes). Levanta
    PrecisaCopiaInteira quando não dá — e aí não mexe em nada.
    """
    estado = ler_estado_local(caminho_local)
    if estado is None or estado["seq"] is None:
        raise PrecisaCopiaInteira("a cópia local não sabe de que ponto da rede ela é")

    tabelas, novo_seq, contador, n = _ler_mudancas_da_rede(caminho_rede, estado)

    con = sqlite3.connect(caminho_local, isolation_level=None, timeout=20)
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            for tabela, (pk, colunas, chaves, linhas) in tabelas.items():
                for lote in _lotes(chaves):
                    marcas = ", ".join("?" * len(lote))
                    con.execute(f"DELETE FROM {_q(tabela)} WHERE {_q(pk)} IN ({marcas})", lote)
                if linhas:
                    lista_cols = ", ".join(_q(c) for c in colunas)
                    marcas = ", ".join("?" * len(colunas))
                    # OR REPLACE: um INSERT OR REPLACE na rede apaga a linha que
                    # conflita numa chave única SEM disparar o trigger de
                    # DELETE (o SQLite só dispara com recursive_triggers) — a
                    # chave antiga não vem anotada, e um INSERT simples aqui
                    # bateria na linha velha. A rede é a verdade: a linha
                    # local que conflita já não existe lá.
                    con.executemany(
                        f"INSERT OR REPLACE INTO {_q(tabela)} ({lista_cols}) VALUES ({marcas})", linhas)
            novo = dict(estado, seq=novo_seq, contador=contador)
            _gravar_estado(con, novo)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()
    return novo, n
