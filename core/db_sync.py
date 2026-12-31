"""
Sincroniza a cópia LOCAL do banco (usada pra leitura — ver core/db_router.py)
com o arquivo de REDE (fonte da verdade, onde toda escrita acontece). Usado
tanto pelo botão "Atualizar" (core/views, ver config/urls.py::sincronizar_banco)
quanto automaticamente logo depois de uma escrita bem-sucedida (ver
core/middleware.py::RoteamentoBancoMiddleware), pelo vigia de gravações de
outras máquinas (abaixo) e no boot depois de migrar (ver
scripts/server_entry.py).

Dois jeitos de sincronizar: por linha (core/sync_linhas.py — o normal, traz
só o que mudou) e cópia do arquivo inteiro (boot, "Atualizar", e quando a
por linha não serve: migrate, importação do SAP, histórico limpo).
"""
import logging
import os
import sqlite3
import threading
import time

from django.conf import settings
from django.core.cache import cache
from django.db import connections

from core import sync_linhas

logger = logging.getLogger(__name__)

# Evita duas sincronizações rodando ao mesmo tempo (ex. clique manual em
# "Atualizar" coincidindo com o auto-sync disparado por uma escrita). Quem
# chega com uma em andamento NÃO pode simplesmente desistir achando que ela
# cobre o mesmo dado: ela pode ter fotografado a rede ANTES da escrita nova —
# era assim que uma importação da ZCP015 ficava fora da cópia local até a
# próxima escrita. Quem resolve isso são as gerações abaixo: a sincronização
# em andamento repete a cópia enquanto houver escrita que ela ainda não pegou.
_sync_lock = threading.Lock()

# Gerações — o que garante que quem grava LÊ o que gravou (ver
# core/middleware.py::RoteamentoBancoMiddleware e core/cache_backend.py).
#
#   _geracao_escrita: sobe no INÍCIO de toda requisição de escrita;
#   _geracao_copiada: a maior geração de escrita que a cópia local já contém;
#   _versao_dados:    sobe a cada escrita E a cada troca da cópia local — é o
#                     "relógio" que o cache usa para não guardar um resultado
#                     calculado sobre dados que mudaram no meio do cálculo.
#
# Enquanto _geracao_copiada < _geracao_escrita a cópia local está atrasada, e
# as leituras vão para a rede (copia_local_em_dia). Processo único por
# instalação, então contador em memória basta.
_geracao_lock = threading.Lock()
_geracao_escrita = 0
_geracao_copiada = 0
_versao_dados = 0


def marcar_escrita():
    """Chamado no início de toda requisição de escrita, ANTES da view rodar:
    a partir daqui nenhuma leitura confia na cópia local até ela ser refeita
    com esta escrita dentro."""
    global _geracao_escrita, _versao_dados
    with _geracao_lock:
        _geracao_escrita += 1
        _versao_dados += 1


def copia_local_em_dia():
    with _geracao_lock:
        return _geracao_copiada >= _geracao_escrita


def versao_dados():
    with _geracao_lock:
        return _versao_dados

# Progresso da sincronização em andamento (se houver) — lido por
# config/urls.py::sincronizar_progresso, consultado via polling pelo
# frontend (ver frontend/src/app.js) pra mostrar uma barra de progresso.
# Processo único por instalação (SQLite local, sem servidor concorrente de
# verdade), então um dict de módulo protegido por lock já basta — não
# precisa de cache/Redis pra isso.
_progresso_lock = threading.Lock()
# motivo: "manual" (Atualizar), "boot" (cópia inteira em segundo plano depois
# de uma atualização do app), "escrita" (depois de gravar aqui) ou
# "externo" (outra máquina gravou, ver _vigiar_rede) — muda o texto da barra.
# externas: quantas sincronizações por gravação de OUTRA máquina já
# terminaram — o frontend avisa quando o número sobe.
_progresso = {"paginas_feitas": 0, "paginas_total": 0, "em_andamento": False,
              "motivo": "manual", "externas": 0}


def progresso_sync():
    with _progresso_lock:
        return dict(_progresso)


# Tamanho de cada leitura do arquivo de rede — leituras grandes são o que
# torna a cópia rápida por SMB (o VFS do SQLite lê página a página, 4 KB).
_BLOCO_COPIA = 4 * 1024 * 1024

# Cópias sem lock antes de cair na cópia com lock. Cada tentativa custa uma
# transferência inteira (~15 s pelo SMB): com outra máquina gravando sem
# parar, mais tentativas só atrasariam a cópia (e, depois de uma escrita
# daqui, manteriam as leituras na rede por mais tempo).
_TENTATIVAS_SEM_LOCK = 2

# Uma tentativa sem lock que demorou mais que isto (VPN) NÃO cai na cópia com
# lock: segurar o lock por esse tempo deixaria as outras máquinas sem gravar
# além do busy_timeout delas (20 s) — "Banco de dados ocupado" no escritório
# por causa de quem está em casa. Aí a cópia falha e fica para a próxima.
_COPIA_LONGA_S = 18


class CopiaInconsistente(Exception):
    """A rede foi gravada durante todas as tentativas de cópia."""


# ── Cabeçalho do SQLite ────────────────────────────────────────────────────
# Os 100 primeiros bytes do arquivo (ver core/sync_linhas.py). O que importa
# aqui:
#   bytes 18-19: 2 = WAL;
#   bytes 24-27: "file change counter" — no journal DELETE (o da rede) sobe a
#                cada transação de escrita confirmada. A página 1 é a primeira
#                que o escritor grava no arquivo (o pager grava em ordem de
#                página), então qualquer mudança no arquivo já mexeu nele.
_ler_cabecalho = sync_linhas.ler_cabecalho
_contador = sync_linhas.contador_alteracoes


def _eh_wal(cab):
    return cab[18] == 2


def _contador_sob_lock(caminho_rede):
    """Contador lido com um lock SHARED aberto só por um instante: espera um
    escritor que já esteja gravando no arquivo terminar e reverte o hot
    journal de um escritor que caiu no meio — então o número lido é o de um
    banco consistente."""
    con = sqlite3.connect(caminho_rede, isolation_level=None, timeout=20)
    try:
        con.execute("BEGIN")
        con.execute("SELECT count(*) FROM sqlite_master").fetchone()
        try:
            return _contador(_ler_cabecalho(caminho_rede))
        finally:
            con.execute("ROLLBACK")
    finally:
        con.close()


def _copiar_blocos(caminho_rede, caminho_tmp):
    """Cópia crua em blocos grandes. Progresso em bytes nos campos
    `paginas_*` — o frontend (frontend/src/app.js) só usa a proporção."""
    total = os.path.getsize(caminho_rede)
    feitos = 0
    with _progresso_lock:
        _progresso.update(paginas_feitas=0, paginas_total=total)
    with open(caminho_rede, "rb") as f, open(caminho_tmp, "wb") as g:
        while True:
            bloco = f.read(_BLOCO_COPIA)
            if not bloco:
                break
            g.write(bloco)
            feitos += len(bloco)
            with _progresso_lock:
                _progresso.update(paginas_feitas=feitos, paginas_total=max(total, feitos))


def _copiar_sem_lock(caminho_rede, caminho_tmp):
    """
    Cópia que NÃO trava as outras máquinas. Devolve o contador da foto
    copiada, ou None se uma escrita pode ter caído no meio (aí a cópia não
    serve e se tenta de novo).

    Por que a foto é consistente quando o contador é o mesmo antes e depois:
    toda escrita que tocou o arquivo durante a cópia ou já confirmou antes da
    leitura final (contador subiu), ou ainda está gravando e segura o lock
    EXCLUSIVE, que faz a leitura final esperar o commit (contador subiu do
    mesmo jeito). O -journal na rede no fim cobre o escritor que caiu no meio
    (VPN): o lock da leitura final reverteria as páginas dele e o contador
    voltaria ao de antes, com a cópia já tendo pego página pela metade.
    """
    antes = _contador_sob_lock(caminho_rede)
    _copiar_blocos(caminho_rede, caminho_tmp)
    if os.path.exists(caminho_rede + "-journal"):
        return None
    if _contador_sob_lock(caminho_rede) != antes:
        return None
    # A página 1 copiada tem de ser a mesma foto (redundante com o acima,
    # mas é de graça).
    if _contador(_ler_cabecalho(caminho_tmp)) != antes:
        return None
    return antes


def _copiar_sob_lock_compartilhado(caminho_rede, caminho_tmp):
    """
    Cópia crua SEGURANDO um lock SHARED do SQLite durante a transferência
    toda — no journal DELETE (o da rede, ver config/settings.py::_ativar_wal)
    nenhuma escrita altera o arquivo enquanto houver um SHARED, então a foto
    é consistente na primeira tentativa. O custo é que as outras máquinas não
    conseguem gravar até a cópia acabar (15 s no escritório, mais pela VPN) e
    estouram "Banco de dados ocupado" depois de 20 s. Por isso é só o plano B
    de _copiar_consistente, quando a rede está sendo gravada sem parar.

    Os locks do SQLite no Windows ficam em bytes além de 1 GB (PENDING_BYTE),
    fora da faixa lida enquanto o banco for menor que isso.
    """
    origem = sqlite3.connect(caminho_rede, isolation_level=None, timeout=20)
    try:
        origem.execute("BEGIN")
        origem.execute("SELECT count(*) FROM sqlite_master").fetchone()
        try:
            _copiar_blocos(caminho_rede, caminho_tmp)
            return _contador(_ler_cabecalho(caminho_rede))
        finally:
            origem.execute("ROLLBACK")
    finally:
        origem.close()


def _copiar_consistente(caminho_rede, caminho_tmp):
    """
    Foto consistente do banco de rede em `caminho_tmp`. Devolve o contador de
    alterações da foto (None em WAL, onde ele não acompanha os commits).

    Histórico: o `backup(pages=200, sleep=0.05)` levava ~500 s no PRD (176 MB,
    medido em 2026-10-28) e virou cópia crua com lock SHARED (~tempo de
    transferir o arquivo). Em 2026-11-13 o lock saiu da transferência: ele
    deixava as outras máquinas sem gravar durante a cópia inteira.
    """
    if _eh_wal(_ler_cabecalho(caminho_rede)):
        # Em WAL os commits ficam no -wal, fora do arquivo copiado — backup
        # do SQLite, em passo único.
        origem = sqlite3.connect(caminho_rede, timeout=20)
        destino = sqlite3.connect(caminho_tmp)
        try:
            origem.backup(destino)
        finally:
            destino.close()
            origem.close()
        return None

    for tentativa in range(1, _TENTATIVAS_SEM_LOCK + 1):
        inicio = time.monotonic()
        contador = _copiar_sem_lock(caminho_rede, caminho_tmp)
        if contador is not None:
            return contador
        if time.monotonic() - inicio > _COPIA_LONGA_S:
            raise CopiaInconsistente(
                "O banco de rede foi alterado durante a cópia e a conexão está lenta "
                "demais para copiar com ele travado. Tente de novo em instantes.")
        logger.info("Rede gravada durante a cópia (tentativa %d) — copiando de novo", tentativa)
        time.sleep(0.5)
    logger.info("Rede gravada sem parar — copiando com lock")
    return _copiar_sob_lock_compartilhado(caminho_rede, caminho_tmp)


# ── De que ponto da rede é a cópia local ───────────────────────────────────
# O estado fica DENTRO do local.db (tabela _sync_local, ver
# core/sync_linhas.py), gravado na mesma transação que aplica as mudanças —
# nunca descasa do conteúdo. Aqui só o contador de alterações da rede
# correspondente fica em memória, porque o vigia compara com ele a cada 20 s.
_estado_lock = threading.Lock()
_contador_copiado = None
_estado_lido = False


def _guardar_estado(estado):
    global _contador_copiado, _estado_lido
    with _estado_lock:
        _contador_copiado = (estado or {}).get("contador")
        _estado_lido = True


def _contador_da_copia_local():
    global _contador_copiado, _estado_lido
    with _estado_lock:
        if not _estado_lido:
            estado = sync_linhas.ler_estado_local(settings.DATABASES["default"]["NAME"])
            _contador_copiado = (estado or {}).get("contador")
            _estado_lido = True
        return _contador_copiado


def migrar_copia_local():
    """Aplica na CÓPIA LOCAL as migrações que o boot acabou de rodar na rede.

    Antes, o boot depois de uma atualização do app esperava a cópia inteira
    (225 MB; minutos pela VPN) para abrir, porque a cópia antiga não tinha as
    colunas novas e toda tela que as usasse dava 500. Migrando a cópia no
    disco local (segundos), o app abre na hora com os dados da última
    sincronização e a cópia inteira vem em segundo plano (motivo "boot"),
    trocando o arquivo quando chega. As migrações são as mesmas da rede e
    toda RunPython grava pelo alias da conexão, então nada vai para a rede.
    Sem triggers no local (ver core/apps.py)."""
    from django.core.management import call_command
    from core import db_router
    if not settings.DUAL_DB_ATIVO:
        return
    db_router.MIGRANDO_COPIA_LOCAL = True
    try:
        call_command("migrate", database="default", interactive=False, verbosity=0)
    finally:
        db_router.MIGRANDO_COPIA_LOCAL = False
    cache.clear()


def copiar_em_segundo_plano(motivo="boot"):
    """Cópia inteira numa thread (o boot já abriu com a cópia local migrada).
    Falhou (VPN caiu, rede gravando o tempo todo)? Fica para o vigia, que vê
    o schema diferente e tenta de novo."""
    def _rodar():
        try:
            sincronizar_copia_local(esperar=True, motivo=motivo)
        except Exception:
            logger.exception("Cópia inteira em segundo plano falhou — o vigia tenta de novo")
    threading.Thread(target=_rodar, name="copia-boot", daemon=True).start()


def sincronizar_copia_local(esperar=True, motivo="manual"):
    """
    Atualiza a cópia LOCAL a partir do banco de REDE. Primeiro tenta trazer
    só as linhas que mudaram (core/sync_linhas.py); quando isso não serve
    (migrate, importação do SAP, cópia local sem estado...) ou o motivo é
    "manual" (boot e botão "Atualizar", que ficam como rede de segurança),
    copia o arquivo inteiro (ver _copiar_consistente) e troca o local de forma
    atômica (`os.replace`).

    Sem-op quando `settings.DUAL_DB_ATIVO` é False (dev, teste, ou uma
    instalação single-machine sem BIOMASSA_DB_PATH_REDE configurado) — não
    tem o que sincronizar, "default" e "rede" já são o mesmo arquivo.

    `esperar=True` (botão "Atualizar", boot): espera uma sincronização em
    andamento terminar e faz a sua — quem pediu quer a rede de AGORA.
    `esperar=False` (depois de uma escrita): se já houver uma rodando, deixa
    com ela — ela repete sozinha ao ver a geração de escrita nova.

    Devolve True se ESTA chamada sincronizou (False: sem-op, deixou com a que
    estava rodando, ou o vigia adiou uma cópia inteira).
    """
    if not settings.DUAL_DB_ATIVO:
        cache.clear()
        return False

    sincronizou = False
    while True:
        if not _sync_lock.acquire(blocking=esperar):
            return sincronizou
        try:
            with _progresso_lock:
                _progresso["motivo"] = motivo
            sincronizou = _sincronizar_ate_em_dia(motivo) or sincronizou
        finally:
            with _progresso_lock:
                _progresso["em_andamento"] = False
            _sync_lock.release()
        # Uma escrita marcada entre a última conferência lá dentro e o
        # release acima encontrou o lock ocupado e desistiu — então quem
        # confere de novo é quem acabou de soltar.
        if copia_local_em_dia():
            return sincronizou
        esperar = False
        motivo = "escrita"


def _sincronizar_ate_em_dia(motivo):
    global _geracao_copiada, _versao_dados, _ultima_copia_inteira_fim
    caminho_rede  = settings.DATABASES["rede"]["NAME"]
    caminho_local = settings.DATABASES["default"]["NAME"]
    caminho_tmp   = caminho_local + ".sync_tmp"
    os.makedirs(os.path.dirname(caminho_local) or ".", exist_ok=True)

    # Sempre ao menos uma rodada (o "Atualizar" quer também o que OUTRAS
    # máquinas gravaram, que nenhuma geração local conta); depois, repete
    # enquanto chegar escrita nova desta máquina durante a rodada.
    inteira = motivo in ("manual", "boot")
    while True:
        with _geracao_lock:
            alvo = _geracao_escrita
        with _progresso_lock:
            _progresso.update(paginas_feitas=0, paginas_total=0, em_andamento=True)

        feito = False
        if not inteira:
            try:
                estado, n = sync_linhas.sincronizar_por_linha(caminho_rede, caminho_local)
                _guardar_estado(estado)
                feito = True
                logger.info("Cópia local atualizada por linha (%d mudança(s))", n)
            except sync_linhas.PrecisaCopiaInteira as e:
                logger.info("Cópia inteira: %s", e)
                # O vigia não fica copiando o banco inteiro em sequência
                # enquanto outra máquina importa o SAP em vários lotes.
                if (motivo == "externo" and copia_local_em_dia()
                        and _ultima_copia_inteira_fim is not None
                        and time.monotonic() - _ultima_copia_inteira_fim < _ESPACO_COPIA_INTEIRA_EXTERNA_S):
                    return False
            except sqlite3.DatabaseError as e:
                # Erro inesperado ao aplicar por linha (ex.: chave única que
                # conflita — o INSERT OR REPLACE de uma máquina na versão
                # antiga não anota a linha que ele apaga). A transação local
                # já voltou atrás: a cópia inteira resolve. Lock ocupado não:
                # a cópia inteira esbarraria nele também.
                if "locked" in str(e).lower() or "busy" in str(e).lower():
                    raise
                logger.warning("Sincronização por linha falhou (%s): cópia inteira", e)

        if not feito:
            # Sobra de uma cópia interrompida (app fechado no meio) — o
            # -journal dela não tem nada a ver com a cópia nova.
            for sobra in (caminho_tmp + "-journal", caminho_tmp + "-wal", caminho_tmp + "-shm"):
                try:
                    os.remove(sobra)
                except OSError:
                    pass
            contador = _copiar_consistente(caminho_rede, caminho_tmp)
            estado = sync_linhas.preparar_copia_inteira(caminho_tmp, contador)
            _trocar_arquivo_local(caminho_tmp, caminho_local)
            _guardar_estado(estado)
            _ultima_copia_inteira_fim = time.monotonic()

        with _geracao_lock:
            _geracao_copiada = max(_geracao_copiada, alvo)
            _versao_dados += 1
            em_dia = _geracao_copiada >= _geracao_escrita
        cache.clear()
        if em_dia:
            return True
        inteira = False  # as repetições são por escrita desta máquina


def _trocar_arquivo_local(caminho_tmp, caminho_local, espera_max_s=15):
    """
    `os.replace` do temporário sobre a cópia local. Fecha a conexão Django
    DESTA thread antes — mas as conexões são por thread, e uma requisição de
    leitura em andamento mantém o local.db aberto; no Windows o replace sobre
    arquivo com handle aberto falha (PermissionError). Antes isso acontecia na
    thread de segundo plano, sem aviso nenhum, e a cópia local ficava velha.
    Agora tenta de novo até a requisição soltar o arquivo (o Django fecha a
    conexão no fim de cada requisição). Se não der, propaga o erro: a geração
    copiada não sobe e as leituras continuam indo para a rede, que é o lado
    seguro.
    """
    limite = time.monotonic() + espera_max_s
    while True:
        connections["default"].close()
        try:
            os.replace(caminho_tmp, caminho_local)
            return
        except PermissionError:
            if time.monotonic() >= limite:
                raise
            time.sleep(0.1)


def disparar_sync_em_background():
    """Fire-and-forget — usado depois de uma escrita, pra não atrasar a
    resposta da própria escrita esperando a cópia terminar. Até ela terminar,
    as leituras vão para a rede (ver copia_local_em_dia)."""
    def _rodar():
        try:
            sincronizar_copia_local(esperar=False, motivo="escrita")
        except Exception:
            # Sem a cópia, a geração copiada não sobe e as leituras seguem na
            # rede — correto, só mais lento. A próxima escrita ou o
            # "Atualizar" tentam de novo.
            logger.exception("Falha ao sincronizar a cópia local")
    threading.Thread(target=_rodar, daemon=True).start()


# ── Vigia: gravações de OUTRAS máquinas ────────────────────────────────────
# Antes, o que outra máquina gravava só chegava aqui com um "Atualizar" ou com
# uma gravação feita nesta máquina. Agora uma thread lê o contador de
# alterações da rede (100 bytes, sem lock) e, quando ele não é o da cópia
# local, sincroniza em segundo plano — por linha (core/sync_linhas.py), então
# custa só as linhas que a outra máquina gravou. As leituras continuam na
# cópia local enquanto isso (nenhuma geração de escrita desta máquina muda).
_INTERVALO_VIGIA_S = 20
# Quando a outra máquina força cópia INTEIRA (importação do SAP, que pode vir
# em vários lotes), o vigia não repete a cópia inteira antes deste tempo.
_ESPACO_COPIA_INTEIRA_EXTERNA_S = 300
_TIMEOUT_LEITURA_REDE_S = 3.0
# Limpeza do histórico de mudanças na rede (sync_linhas.podar_historico).
_INTERVALO_PODA_S = 24 * 3600

_ultima_copia_inteira_fim = None   # time.monotonic() do fim da última cópia inteira
_ultima_poda = None
_vigia_iniciado = False
_vigia_lock = threading.Lock()


def _contador_rede_com_timeout(caminho_rede):
    """Contador atual da rede, ou None se não deu para ler a tempo (VPN
    instável pode travar a leitura por dezenas de segundos — mesmo motivo de
    core/rede_status.py)."""
    resultado = {}

    def _ler():
        try:
            resultado["c"] = _contador(_ler_cabecalho(caminho_rede))
        except Exception:
            pass

    t = threading.Thread(target=_ler, daemon=True)
    t.start()
    t.join(_TIMEOUT_LEITURA_REDE_S)
    return resultado.get("c")


def checar_gravacao_externa():
    """Uma rodada do vigia. Devolve True se sincronizou por causa de outra
    máquina."""
    if not settings.DUAL_DB_ATIVO:
        return False
    from core.rede_status import rede_disponivel
    if not rede_disponivel():
        return False
    if _sync_lock.locked():
        return False  # já tem cópia rodando; ela traz o que houver
    atual = _contador_rede_com_timeout(settings.DATABASES["rede"]["NAME"])
    if atual is None or atual == _contador_da_copia_local():
        return False
    logger.info("Banco de rede mudou (outra máquina) — sincronizando a cópia local")
    if not sincronizar_copia_local(esperar=False, motivo="externo"):
        return False  # outra cópia pegou o lock no meio; ela traz a mudança
    with _progresso_lock:
        _progresso["externas"] += 1
    return True


def podar_se_preciso():
    """Uma vez por dia (por máquina aberta), apaga da rede o histórico de
    mudanças com mais de 30 dias. Grava na rede — só com ela disponível."""
    global _ultima_poda
    if not settings.DUAL_DB_ATIVO:
        return
    agora = time.monotonic()
    if _ultima_poda is not None and agora - _ultima_poda < _INTERVALO_PODA_S:
        return
    from core.rede_status import rede_disponivel
    if not rede_disponivel():
        return
    _ultima_poda = agora
    apagadas = sync_linhas.podar_historico(settings.DATABASES["rede"]["NAME"])
    if apagadas:
        logger.info("Histórico de mudanças: %d anotação(ões) antiga(s) apagada(s)", apagadas)


def _vigiar_rede():
    while True:
        time.sleep(_INTERVALO_VIGIA_S)
        try:
            checar_gravacao_externa()
        except Exception:
            logger.exception("Falha ao checar gravações de outras máquinas")
        try:
            podar_se_preciso()
        except Exception:
            logger.exception("Falha ao limpar o histórico de mudanças")


def iniciar_vigia():
    """Chamado uma vez pelo scripts/server_entry.py, antes do runserver (não
    pelo AppConfig: management commands e testes não podem ganhar a thread)."""
    global _vigia_iniciado
    if not settings.DUAL_DB_ATIVO:
        return
    with _vigia_lock:
        if _vigia_iniciado:
            return
        _vigia_iniciado = True
    threading.Thread(target=_vigiar_rede, name="vigia-rede", daemon=True).start()
