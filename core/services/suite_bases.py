"""
Suíte de atualização das bases (29/11/2026): SGF → ZSD033N → ZCP015, cada uma
baixada/exportada e importada na produção pelas MESMAS rotinas da tela.

A suíte roda numa máquina SÓ — a que tem o SAP e o Edge com a sessão do SGF.
Lá fica a "vigia" (SuiteBiomassa.exe --vigiar, do app suite_app/, iniciada
pela tarefa do Agendador "Biomassa - Atualizar bases" ao entrar no Windows):
de 5 em 5 s ela dá sinal de vida, pega o pedido do painel e roda os horários
agendados. Em dev: manage.py atualizar_bases --vigiar.

O painel do app, em QUALQUER PC, só lê e grava arquivos na pasta da suíte, na
rede ao lado do banco de produção (PASTA_PRD):
  - pedido.json: "Atualizar agora" — a vigia pega em segundos;
  - config.json: agendamento (horários do dia) e configuração do SAP;
  - estado.json, pulso.json, ultima_execucao.log: andamento e histórico;
  - vigia.json: qual máquina roda a suíte e quando deu sinal pela última vez;
  - dona.json: a máquina DONA da suíte (13/12/2026, app suite_app/): quem
    instala "assume"; a vigia de outra máquina, ao ver que não é a dona, para
    e tira a própria tarefa do Agendador.

Instalação (13/12/2026): pelo app "Suíte de Atualização" (suite_app/, um .exe
com Python, robôs e Playwright dentro — sem clonar o projeto nem pip). Dentro
dele (`no_app()`), as etapas e o tratamento rodam pelo próprio .exe.

SAP (ZSD033N e ZCP015), por base: scripts/sap_conectar.vbs (abre o SAP Logon e
a conexão, login pelo Windows/SSO) → scripts/sap_exportar.vbs (o script gravado
pelo usuário em 29/11/2026, numa janela PRÓPRIA do SAP) → scripts/
tratamento_bases.py (o tratamento do usuário: datas de pesagem, números em texto,
linhas repetidas) → importação. O scripting está liberado no servidor
(conferido em 29/11/2026: S4P, mandante 400).
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings

ETAPAS = [("SGF", "SGF (romaneios)"), ("ZSD033N", "ZSD033N (vendas)"), ("ZCP015", "ZCP015 (compras)"),
          # LogBio (12/12/2026): status e horários das viagens — só para mostrar.
          ("VIAGENS", "LogBio (viagens)")]
ROTULO = dict(ETAPAS)
TAREFA = "Biomassa - Atualizar bases"
TAREFA_ANTIGA = "Biomassa - Robo SGF"
HISTORICO_MAX = 30
CONEXAO_SAP_PADRAO = "FSBIO -S/4HANA PRD - LOAD - Single Sign-On (SSO)"
RAIZ_PROJETO = Path(__file__).resolve().parents[2]
# Os scripts NÃO são configuráveis (decisão do usuário, 29/11/2026): sempre
# os de scripts/ do projeto — sap_exportar.vbs (do script gravado por ele) e
# tratamento_bases.py (cópia do C:\Temp\Python dele). Mudou a regra? Muda lá.
SCRIPT_SAP = RAIZ_PROJETO / "scripts" / "sap_exportar.vbs"
SCRIPT_TRATAMENTO = RAIZ_PROJETO / "scripts" / "tratamento_bases.py"
SCRIPT_FECHAR_EXCEL = RAIZ_PROJETO / "scripts" / "fechar_excel.vbs"
# O SAP abre o Excel sozinho depois do export e isso leva alguns segundos:
# espera até este tanto pela planilha aparecer aberta para fechá-la.
ESPERA_EXCEL_S = 30
CONFIG_PADRAO = {
    "sap_conexao": CONEXAO_SAP_PADRAO,
    "sap_timeout_min": 20,
    # Mesmo usuário do SAP já logado em outro PC (o login é pelo Windows):
    # o que responder na janela "Logon múltiplo" (scripts/sap_conectar.vbs).
    "sap_logon_multiplo": "junto_ou_derrubar",
    "pasta_saida": r"C:\Temp",
    # Início do período no SAP: o dia 1º do mês corrente (como na gravação) ou
    # do mês anterior (pega o que entrou atrasado no fim do mês passado).
    "periodo": "mes_corrente",
    # Agendamento: a vigia roda todas as bases em cada horário do dia.
    "ativa": False,
    "horas": ["18:00"],
    # LogBio entre os horários (13/12/2026): só a etapa VIAGENS (sem o SAP) a
    # cada tantos minutos, para o Portal mostrar o caminhão que está indo para
    # a fazenda antes de o operador apontar. 0 = só junto com as outras bases.
    "logbio_min": 30,
}
LOGBIO_MIN_OPCOES = (0, 15, 20, 30, 45, 60, 90, 120)
PERIODOS = {"mes_corrente": "Do dia 1º do mês corrente", "mes_anterior": "Do dia 1º do mês anterior"}
LOGON_MULTIPLO = {
    "junto_ou_derrubar": "Entrar junto; se o SAP não deixar, derrubar o outro acesso",
    "derrubar": "Derrubar o outro acesso",
    "parar": "Parar e avisar",
}


class FalhaSuite(Exception):
    """Erro com a mensagem para a tela."""


class SuiteOcupada(FalhaSuite):
    """Já está rodando ou há pedido na fila (409 na API)."""


# A pasta da suíte fica na rede, ao lado do banco de PRODUÇÃO (o que o app da
# suíte usa por padrão): a suíte sempre importa na produção, e o
# painel de qualquer PC — e de qualquer ambiente — enxerga a mesma suíte.
PASTA_PRD = Path(r"F:\BIOMASSA\23. Base de Dados\Banco de dados\suite")


def _base():
    return Path(os.environ.get("BIOMASSA_SUITE_DIR") or PASTA_PRD)


def pasta():
    p = _base()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _ler_json(nome, padrao):
    try:
        return json.loads((pasta() / nome).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return padrao


def _gravar_json(nome, dados):
    alvo = pasta() / nome
    tmp = alvo.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, alvo)          # troca atômica: o painel nunca lê meio arquivo


def _agora():
    return datetime.now().isoformat(timespec="seconds")


# ── configuração ─────────────────────────────────────────────────────────────

def ler_config():
    cfg = dict(CONFIG_PADRAO)
    cfg.update({k: v for k, v in _ler_json("config.json", {}).items() if k in CONFIG_PADRAO})
    return cfg


def gravar_config(dados):
    """Só os campos conhecidos; caminhos sem aspas."""
    cfg = ler_config()
    if dados.get("pasta_saida") is not None:
        cfg["pasta_saida"] = str(dados["pasta_saida"]).strip().strip('"')
    if dados.get("periodo") is not None:
        if dados["periodo"] not in PERIODOS:
            raise FalhaSuite("Período inválido.")
        cfg["periodo"] = dados["periodo"]
    if dados.get("sap_conexao"):
        cfg["sap_conexao"] = str(dados["sap_conexao"]).strip()
    if dados.get("sap_logon_multiplo") is not None:
        if dados["sap_logon_multiplo"] not in LOGON_MULTIPLO:
            raise FalhaSuite("Opção de logon múltiplo inválida.")
        cfg["sap_logon_multiplo"] = dados["sap_logon_multiplo"]
    if dados.get("sap_timeout_min"):
        try:
            cfg["sap_timeout_min"] = max(2, min(120, int(dados["sap_timeout_min"])))
        except (TypeError, ValueError):
            raise FalhaSuite("Tempo limite do SAP inválido.")
    if dados.get("horas") is not None:
        cfg["horas"] = _horas(dados["horas"])
    if dados.get("ativa") is not None:
        cfg["ativa"] = bool(dados["ativa"])
    if dados.get("logbio_min") is not None:
        try:
            n = int(dados["logbio_min"])
        except (TypeError, ValueError):
            n = -1
        if n not in LOGBIO_MIN_OPCOES:
            raise FalhaSuite("Intervalo do LogBio inválido.")
        cfg["logbio_min"] = n
    _gravar_json("config.json", cfg)
    return cfg


# ── estado / trava ───────────────────────────────────────────────────────────

def _processo_vivo(pid):
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))   # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        codigo = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(codigo))
        ctypes.windll.kernel32.CloseHandle(h)
        return codigo.value == 259                                        # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _maquina():
    import socket
    return os.environ.get("COMPUTERNAME") or socket.gethostname()


def _recente(iso, segundos):
    """O instante `iso` (gravado por outra máquina, talvez) foi há no máximo
    `segundos`? Relógio adiantado do outro lado conta como recente."""
    try:
        return (datetime.now() - datetime.fromisoformat(str(iso))).total_seconds() <= segundos
    except (TypeError, ValueError):
        return False


def _execucao_viva(r):
    """Na máquina que roda, pelo processo; de outro PC, pelo pulso que a
    execução grava de PULSO_S em PULSO_S segundos."""
    if r.get("maquina") and r["maquina"] != _maquina():
        p = _ler_json("pulso.json", {})
        return (p.get("maquina") == r["maquina"] and p.get("pid") == r.get("pid")
                and _recente(p.get("em"), 6 * PULSO_S))
    return _processo_vivo(r.get("pid"))


def ler_estado():
    """{rodando: {...} | None, ultimas: {etapa: {...}}, historico: [...]}."""
    e = _ler_json("estado.json", {})
    e.setdefault("ultimas", {})
    e.setdefault("historico", [])
    r = e.get("rodando")
    if r and not _execucao_viva(r):
        # O processo caiu sem terminar (máquina desligada, janela fechada).
        r["interrompida"] = True
        e["rodando"] = None
        e["historico"] = ([{**r, "fim": r.get("fim") or "—", "situacao": "interrompida"}] + e["historico"])[:HISTORICO_MAX]
        _gravar_json("estado.json", e)
    return e


def log_ultima(linhas=60):
    try:
        texto = (pasta() / "ultima_execucao.log").read_text(encoding="utf-8")
    except OSError:
        return ""
    return "\n".join(texto.splitlines()[-linhas:])


# ── as etapas ────────────────────────────────────────────────────────────────

def _existe(caminho, segundos=20):
    """Path.exists com limite: F: desconectado trava por minutos."""
    res = []
    t = threading.Thread(target=lambda: res.append(Path(caminho).exists()), daemon=True)
    t.start()
    t.join(segundos)
    return bool(res and res[0])


def _banco_disponivel():
    from django.conf import settings
    from core.db_router import alias_escrita
    return _existe(str(settings.DATABASES[alias_escrita()]["NAME"]))


def migracoes_pendentes():
    """Migrações do projeto que o banco de destino ainda não tem.

    A vigia roda o código DESTA árvore contra o banco da produção. Se o
    projeto já tem migrações que a produção não recebeu (o app novo ainda não
    abriu lá), as consultas pedem colunas que não existem e a importação
    quebra no meio. A suíte NÃO migra: migrar pela VPN pode levar horas e
    quem migra a produção é o app ao abrir."""
    from django.db import connections
    from django.db.migrations.executor import MigrationExecutor
    from core.db_router import alias_escrita
    ex = MigrationExecutor(connections[alias_escrita()])
    return [f"{m.app_label}.{m.name}" for m, _volta in ex.migration_plan(ex.loader.graph.leaf_nodes())]


def _aviso_versao(pendentes):
    return (f"O banco de destino está atrás deste projeto: faltam {len(pendentes)} migração(ões) "
            f"({pendentes[0]}{' … ' + pendentes[-1] if len(pendentes) > 1 else ''}). "
            "Abra uma vez o app na versão nova (ele atualiza o banco) e rode de novo — "
            "importar assim daria erro.")


def _resumo(r):
    return (f"{r['total_lidas']} linhas · {r['inseridas']} novas · {r['atualizadas']} atualizadas · "
            f"{r['sem_alteracao']} sem alteração"
            + "".join(f" · {a}" for a in r.get("avisos") or []))


def _fase(log, texto):
    """Passo atual da etapa (o painel e o indicador do menu mostram). O `log`
    da execução tem `.fase`; chamado de fora dela (testes), só registra."""
    marcar = getattr(log, "fase", None)
    if marcar:
        marcar(texto)
    else:
        log(f"-- {texto}")


# Banco ocupado por outra gravação (alguém removendo/importando pela tela,
# 08/12/2026: "database is locked" no meio da ZSD033N): espera e tenta de
# novo em vez de perder a etapa. A importação é idempotente (linha igual não
# duplica), então repetir depois de uma falha no meio é seguro.
ESPERA_BANCO_TENTATIVAS = 6
ESPERA_BANCO_S = 30


def _gravar_com_espera(trava, importar, log):
    """Grava na vez da fila de gravação (core/services/operacoes.py: uma
    gravação pesada por vez, em todas as máquinas) e com a trava da base."""
    from django.db import OperationalError
    from core.services import operacoes
    from core.utils_lock import OperacaoOcupada, travar

    def na_fila(quem):
        if getattr(na_fila, "visto", None) != quem:      # um aviso por "quem", não a cada 3 s
            na_fila.visto = quem
            _fase(log, f"Na fila: esperando {quem}")
    for n in range(1, ESPERA_BANCO_TENTATIVAS + 1):
        try:
            with operacoes.vez_de_gravar(f"Suíte: {trava.replace('import_', '').upper()}",
                                         "suíte de atualização", ao_esperar=na_fila):
                if getattr(na_fila, "visto", None):
                    _fase(log, "Gravando no banco")
                with travar(trava, "suíte de atualização"):
                    return importar()
        except operacoes.FilaOcupada as e:
            raise FalhaSuite(str(e))
        except (OperacaoOcupada, OperationalError) as e:
            if isinstance(e, OperationalError) and "locked" not in str(e).lower():
                raise
            if n == ESPERA_BANCO_TENTATIVAS:
                raise FalhaSuite(f"o banco seguiu ocupado por outra gravação por "
                                 f"{ESPERA_BANCO_TENTATIVAS * ESPERA_BANCO_S // 60} min ({e}). Rode de novo.")
            _fase(log, f"Banco ocupado por outra gravação — tentando de novo em {ESPERA_BANCO_S} s "
                       f"({n}/{ESPERA_BANCO_TENTATIVAS - 1})")
            time.sleep(ESPERA_BANCO_S)
            _fase(log, "Gravando no banco")


def _etapa_sgf(log):
    from core.services import sgf_robo
    from core.views.sgf import importar_planilha
    _fase(log, "Baixando do SGF")
    try:
        arquivo = sgf_robo.baixar(Path.home() / "Downloads" / "SGF", log=log)
    except sgf_robo.FalhaRobo as e:
        raise FalhaSuite(f"SGF: {e}")
    log(f"Baixado: {arquivo}")
    if not _banco_disponivel():
        return {"resumo": "baixado, mas o banco da rede está indisponível: importa na próxima", "parcial": True}
    _fase(log, "Gravando no banco")
    r = _gravar_com_espera("import_sgf", lambda: importar_planilha(str(arquivo), Path(arquivo).name), log)
    return {"resumo": _resumo(r), **{k: r[k] for k in ("inseridas", "atualizadas", "total_lidas")}}


def _etapa_viagens(log):
    """Status e horários das viagens do LogBio (core/services/viagens_robo.py)."""
    from core.services import viagens, viagens_robo
    _fase(log, "Baixando do LogBio")
    # Rodada curta do LogBio (entre os horários): sessão expirada não abre a
    # janela nem prende a vigia esperando o login — avisa e segue.
    so_logbio = _ORIGEM["atual"].startswith(ORIGEM_LOGBIO)
    try:
        arquivos, marcos, veiculos = viagens_robo.baixar(Path.home() / "Downloads" / "LogBio", log=log,
                                                         pedir_login=not so_logbio)
    except viagens_robo.FalhaRobo as e:
        raise FalhaSuite(f"LogBio: {e}")
    log(f"Baixado: {len(arquivos)} CSV, {len(marcos)} registro(s) de horários e {len(veiculos)} veículo(s)")
    if not _banco_disponivel():
        return {"resumo": "baixado, mas o banco da rede está indisponível: importa na próxima", "parcial": True}
    _fase(log, "Gravando no banco")
    try:
        r = _gravar_com_espera("import_viagens", lambda: viagens.importar(arquivos, marcos, veiculos), log)
    except viagens.ErroViagens as e:
        raise FalhaSuite(f"LogBio: baixou, mas não importou: {e}")
    resumo = _resumo(r)
    if r.get("veiculos"):
        resumo += f" · {r['veiculos']['total_lidos']} veículo(s) no cadastro"
    return {"resumo": resumo, **{k: r[k] for k in ("inseridas", "atualizadas", "total_lidas")}}


def _cscript(script, argumentos, timeout_s, log):
    cmd = ["cscript", "//nologo", str(script), *map(str, argumentos)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise FalhaSuite(f"{Path(script).name}: passou de {timeout_s // 60} min sem terminar.")
    for linha in (p.stdout + p.stderr).splitlines():
        if linha.strip():
            log(f"  {linha.strip()}")
    if p.returncode != 0:
        raise FalhaSuite(f"{Path(script).name} terminou com erro (código {p.returncode}).")


def _arquivo_preso(arquivo):
    """True se algum programa (o Excel) segura o arquivo e ninguém mais pode
    gravá-lo — o tratamento regrava a planilha e falharia."""
    try:
        with open(arquivo, "r+b"):
            return False
    except FileNotFoundError:
        return False
    except PermissionError:
        return True


def _fechar_excel(arquivo, log, espera_s=0):
    """TENTA fechar a planilha `arquivo` se o Excel a tiver aberta, esperando
    até `espera_s` por ela abrir (o SAP abre o Excel depois do export). Fecha
    sem salvar e só essa planilha (scripts/fechar_excel.vbs). True se ficou
    livre. Nunca derruba a etapa: com o Excel ocupado (07/12/2026: o script
    travou com outra planilha do usuário aberta) a suíte segue numa cópia."""
    limite = time.time() + espera_s
    while not _arquivo_preso(arquivo):
        if time.time() >= limite:
            return False
        time.sleep(1)
    try:
        _cscript(SCRIPT_FECHAR_EXCEL, [arquivo], 45, log)
    except FalhaSuite as e:
        log(f"  Excel: não deu para fechar {Path(arquivo).name} ({e}); seguindo sem fechar.")
    for _ in range(10):                      # o Excel solta o arquivo em instantes
        if not _arquivo_preso(arquivo):
            return True
        time.sleep(1)
    return False


EXPORTS_GUARDADOS = 5


def _nome_export(pasta_saida, base):
    """<BASE>.xlsx; se a da vez anterior ficou aberta no Excel (o SAP não a
    substituiria), um nome com a hora. Apaga os exports com hora antigos que
    já estão livres (guarda os últimos)."""
    antigos = sorted(pasta_saida.glob(f"{base}_*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True)
    for velho in antigos[EXPORTS_GUARDADOS:]:
        if not _arquivo_preso(velho):
            velho.unlink(missing_ok=True)
    padrao = pasta_saida / f"{base}.xlsx"
    if not _arquivo_preso(padrao):
        return padrao
    return pasta_saida / f"{base}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"


def _inicio_periodo(periodo, hoje=None):
    """DDMMAAAA do 1º dia do mês corrente ou do anterior (formato do SAP)."""
    hoje = hoje or datetime.now().date()
    a, m = hoje.year, hoje.month
    if periodo == "mes_anterior":
        a, m = (a - 1, 12) if m == 1 else (a, m - 1)
    return f"01{m:02d}{a:04d}"


def _etapa_sap(base, log):
    """Conectar → exportar (sap_exportar.vbs) → fechar o Excel que o SAP abriu
    → tratar (tratamento_bases.py) → importar com a mesma rotina da tela."""
    from core.views import romaneios
    cfg = ler_config()
    script, tratamento = SCRIPT_SAP, SCRIPT_TRATAMENTO
    for arq in (script, tratamento, SCRIPT_FECHAR_EXCEL):
        if not arq.is_file():
            raise FalhaSuite(f"{base}: arquivo não encontrado: {arq}")
    pasta_saida = Path(cfg["pasta_saida"] or CONFIG_PADRAO["pasta_saida"])
    pasta_saida.mkdir(parents=True, exist_ok=True)
    inicio_sap = _inicio_periodo(cfg["periodo"])
    log(f"Período no SAP: de {inicio_sap[:2]}/{inicio_sap[2:4]}/{inicio_sap[4:]} em diante")

    # Planilha da vez anterior ainda aberta? Tenta fechar; se não der, o SAP
    # grava com outro nome (não conseguiria substituí-la).
    _fechar_excel(pasta_saida / f"{base}.xlsx", log)
    arquivo = _nome_export(pasta_saida, base)
    _fase(log, "Abrindo o SAP")
    _cscript(RAIZ_PROJETO / "scripts" / "sap_conectar.vbs",
             [cfg["sap_conexao"], cfg["sap_logon_multiplo"]], 180, log)
    inicio = time.time()
    _fase(log, "Exportando do SAP")
    _cscript(script, [base, inicio_sap, str(pasta_saida), arquivo.name, cfg["sap_conexao"]],
             int(cfg["sap_timeout_min"]) * 60, log)
    if not arquivo.is_file() or arquivo.stat().st_mtime < inicio - 5:
        raise FalhaSuite(f"{base}: o SAP terminou, mas não gerou um arquivo novo em {arquivo}")
    log(f"Exportado: {arquivo}")
    if not _fechar_excel(arquivo, log, ESPERA_EXCEL_S) and _arquivo_preso(arquivo):
        log("  A planilha continua aberta no Excel; a suíte segue com uma cópia.")

    # Trata e importa uma CÓPIA: o tratamento regrava a planilha, e o Excel
    # (que o SAP abriu) pode estar segurando o original. Fica no disco local,
    # ao lado do export (a pasta da suíte é na rede, pela VPN).
    copia = pasta_saida / f"{base}_suite.xlsx"
    try:
        shutil.copyfile(arquivo, copia)
    except OSError as e:
        raise FalhaSuite(f"{base}: exportou, mas não conseguiu copiar {arquivo.name} ({e}).")
    arquivo = copia

    _fase(log, "Tratando a planilha")
    outra ="--skip-zsd033n" if base == "ZCP015" else "--skip-zcp015"
    p = subprocess.run(comando_tratamento(tratamento, [f"--{base.lower()}", str(arquivo), outra,
                                                       "--log", str(pasta() / "tratamento.log")]),
                       capture_output=True, text=True, timeout=600,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for linha in p.stdout.splitlines()[-4:]:
        log(f"  {linha.strip()}")
    if p.returncode != 0:
        raise FalhaSuite(f"{base}: o tratamento da planilha falhou (veja tratamento.log na pasta da suíte).")

    if not _banco_disponivel():
        return {"resumo": "exportado e tratado, mas o banco da rede está indisponível: importe depois",
                "parcial": True}
    importar = romaneios.importar_zsd033n if base == "ZSD033N" else romaneios.importar_zcp015
    _fase(log, "Gravando no banco")
    try:
        r = _gravar_com_espera("import_" + base.lower(), lambda: importar(str(arquivo), str(arquivo)), log)
    except romaneios.ErroImportacao as e:
        raise FalhaSuite(f"{base}: exportou, mas não importou: {e}")
    return {"resumo": _resumo(r), **{k: r[k] for k in ("inseridas", "atualizadas", "total_lidas")}}


_EXECUTORES = {"SGF": _etapa_sgf, "ZSD033N": lambda log: _etapa_sap("ZSD033N", log),
               "ZCP015": lambda log: _etapa_sap("ZCP015", log), "VIAGENS": _etapa_viagens}


def executar(etapas=None, origem="agendada", log=print):
    """Roda as etapas (todas, na ordem, se None). Uma que falha não impede as
    outras. Devolve a execução registrada no histórico."""
    etapas = [k for k, _r in ETAPAS if etapas is None or k in etapas]
    if not etapas:
        raise FalhaSuite("Nenhuma etapa escolhida.")
    estado = ler_estado()
    if estado.get("rodando"):
        raise FalhaSuite("A suíte já está rodando (iniciada em "
                         f"{estado['rodando'].get('inicio', '?')}).")
    # A rodada curta do LogBio tem log próprio: não apaga o da última completa.
    so_logbio = str(origem or "").startswith(ORIGEM_LOGBIO)
    arq_log = pasta() / ("ultima_logbio.log" if so_logbio else "ultima_execucao.log")
    arq_log.write_text("", encoding="utf-8")

    def escrever(texto):
        linha = f"{datetime.now():%H:%M:%S} {texto}"
        with arq_log.open("a", encoding="utf-8") as fh:
            fh.write(linha + "\n")
        try:
            log(linha)
        except UnicodeEncodeError:   # console sem UTF-8: o registro em arquivo já tem tudo
            log(linha.encode("ascii", "replace").decode())

    execucao = {"pid": os.getpid(), "maquina": _maquina(), "origem": origem, "inicio": _agora(), "fim": None,
                "etapas": [{"etapa": k, "rotulo": ROTULO[k], "situacao": "aguardando"} for k in etapas]}
    estado["rodando"] = execucao
    _gravar_json("estado.json", estado)
    parar_pulso = threading.Event()

    def pulsar():                  # sinal de vida para o painel dos outros PCs
        while True:
            try:
                _gravar_json("pulso.json", {"maquina": execucao["maquina"], "pid": execucao["pid"], "em": _agora()})
            except OSError:
                pass
            if parar_pulso.wait(PULSO_S):
                return
    threading.Thread(target=pulsar, daemon=True).start()
    try:
        return _executar_etapas(estado, execucao, origem, escrever)
    finally:
        parar_pulso.set()


_ORIGEM = {"atual": ""}


def _executar_etapas(estado, execucao, origem, escrever):
    from core.utils_lock import OperacaoOcupada
    _ORIGEM["atual"] = origem or ""
    escrever(f"Início ({origem}): {', '.join(i['etapa'] for i in execucao['etapas'])}")
    try:
        pendentes = migracoes_pendentes()
    except Exception as e:   # noqa: BLE001 — banco fora (VPN): cada etapa já trata
        pendentes = []
        escrever(f"Aviso: não deu para conferir a versão do banco ({type(e).__name__}).")
    bloqueio = _aviso_versao(pendentes) if pendentes else None
    for item in execucao["etapas"]:
        if bloqueio:
            item.update(situacao="erro", resumo=bloqueio, inicio=_agora(), fim=_agora())
            estado["ultimas"][item["etapa"]] = {k: v for k, v in item.items() if k != "rotulo"} | {"origem": origem}
            continue
        item.update(situacao="rodando", inicio=_agora(), fase="Começando", fase_desde=_agora())
        _gravar_json("estado.json", estado)
        escrever(f"== {item['rotulo']}")

        def log_etapa(texto):
            escrever(texto)

        def marcar_fase(texto, item=item):
            item.update(fase=texto, fase_desde=_agora())
            try:
                _gravar_json("estado.json", estado)
            except OSError:          # rede piscou: o passo aparece no próximo
                pass
            escrever(f"-- {texto}")
        log_etapa.fase = marcar_fase
        try:
            res = _EXECUTORES[item["etapa"]](log_etapa)
            item.update(situacao="parcial" if res.get("parcial") else "ok", **res)
            escrever(f"OK: {res['resumo']}")
        except (FalhaSuite, OperacaoOcupada) as e:
            item.update(situacao="erro", resumo=str(e))
            escrever(f"ERRO: {e}")
        except Exception as e:   # noqa: BLE001 — uma etapa não derruba as outras
            item.update(situacao="erro", resumo=f"{type(e).__name__}: {e}")
            escrever(f"ERRO inesperado: {type(e).__name__}: {e}")
        item["fim"] = _agora()
        item.pop("fase", None)
        item.pop("fase_desde", None)
        estado["ultimas"][item["etapa"]] = {k: v for k, v in item.items() if k != "rotulo"} | {"origem": origem}
        _gravar_json("estado.json", estado)
    if bloqueio:
        escrever(f"ERRO: {bloqueio}")
    elif (any(i["situacao"] in ("ok", "parcial") for i in execucao["etapas"])
          and getattr(settings, "PONTE_APOS_IMPORTACAO", True)):
        # 12/12/2026: bases novas → o Portal de Campo recebe sem ninguém
        # clicar em "Atualizar". Falha aqui não muda a situação da suíte.
        from core.services.ponte_online import atualizar_portal
        escrever("== Portal de Campo")
        ok, texto = atualizar_portal("suíte de atualização", log=escrever)
        execucao["portal"] = {"ok": ok, "texto": texto, "em": _agora()}
        escrever(("OK: " if ok else "AVISO: ") + texto)
    execucao["fim"] = _agora()
    sits = {i["situacao"] for i in execucao["etapas"]}
    execucao["situacao"] = "ok" if sits == {"ok"} else ("erro" if "erro" in sits else "parcial")
    estado["rodando"] = None
    # Rodada curta do LogBio que deu certo não entra no histórico (seriam
    # dezenas por dia); a última fica em "ultimas" e a com erro aparece.
    if not (str(origem).startswith(ORIGEM_LOGBIO) and execucao["situacao"] == "ok"):
        estado["historico"] = ([execucao] + estado["historico"])[:HISTORICO_MAX]
    _gravar_json("estado.json", estado)
    escrever(f"Fim: {execucao['situacao']}")
    return execucao


# ── agendamento ──────────────────────────────────────────────────────────────

def _hora(hora):
    """'HH:MM' validado — entra num comando do PowerShell, então nada além disso."""
    try:
        h, m = (int(x) for x in str(hora).strip().split(":"))
        assert 0 <= h < 24 and 0 <= m < 60
    except (ValueError, AssertionError):
        raise FalhaSuite("Horário inválido (use HH:MM).")
    return f"{h:02d}:{m:02d}"


MAX_HORARIOS = 12
# Horário que passou com a máquina desligada (ou a vigia fora) ainda roda se
# ela voltar em até tanto tempo; depois disso, espera o próximo.
RECUPERA_S = 3 * 3600


def _horas(valor):
    """Lista de horários validados, sem repetir e em ordem. Aceita lista ou
    texto "08:00,18:00"."""
    itens = valor if isinstance(valor, (list, tuple)) else str(valor or "").split(",")
    horas = sorted({_hora(h) for h in itens if str(h).strip()})
    if not horas:
        raise FalhaSuite("Deixe ao menos um horário (ou desmarque \"Rodar todo dia\").")
    if len(horas) > MAX_HORARIOS:
        raise FalhaSuite(f"No máximo {MAX_HORARIOS} horários por dia.")
    return horas


def _horario_atual(cfg, agora=None):
    """O último horário do agendamento que já passou HOJE ("AAAA-MM-DDTHH:MM"), ou None."""
    agora = agora or datetime.now()
    passados = [h for h in cfg.get("horas") or [] if h <= agora.strftime("%H:%M")]
    return f"{agora.date().isoformat()}T{passados[-1]}" if passados else None


def horario_devido(cfg, ultimo, agora=None):
    """O horário de hoje que já passou e ainda não rodou, ou None."""
    if not cfg.get("ativa"):
        return None
    agora = agora or datetime.now()
    h = _horario_atual(cfg, agora)
    if not h or h <= (ultimo or ""):
        return None
    if (agora - datetime.fromisoformat(h)).total_seconds() > RECUPERA_S:
        return None
    return h


def proximo_horario(cfg, agora=None):
    if not cfg.get("ativa") or not cfg.get("horas"):
        return None
    agora = agora or datetime.now()
    for h in cfg["horas"]:
        if h > agora.strftime("%H:%M"):
            return f"{agora.date().isoformat()}T{h}:00"
    return f"{(agora.date() + timedelta(days=1)).isoformat()}T{cfg['horas'][0]}:00"


def alterar_agendamento(ativa=None, horas=None, logbio_min=None):
    """Pelo painel, de qualquer PC: vai para o config.json da rede e a vigia
    segue na próxima volta."""
    cfg = gravar_config({"ativa": ativa, "horas": horas, "logbio_min": logbio_min})
    return {"ativa": cfg["ativa"], "horas": cfg["horas"], "logbio_min": cfg["logbio_min"],
            "proximo": proximo_horario(cfg)}


# ── a máquina da suíte (vigia) ───────────────────────────────────────────────

VIGIA_NO_AR_S = 90          # sem sinal da vigia por mais que isso = fora do ar
VIGIA_VOLTA_S = 5
PULSO_S = 20                # a execução em andamento dá sinal de vida
PEDIDO_VALIDO_S = 600       # pedido que ninguém pegou nesse tempo vence
CONFERE_BANCO_VOLTAS = 120  # a vigia reconfere a versão do banco a cada ~10 min


def vigia_info():
    v = _ler_json("vigia.json", {})
    dona = _ler_json("dona.json", {})
    if not v.get("maquina"):
        return {"instalada": bool(dona.get("maquina")), "no_ar": False, "esta_maquina": False,
                "maquina": dona.get("maquina", ""), "usuario": dona.get("usuario", ""), "dona": dona}
    return {**v, "instalada": True, "no_ar": _recente(v.get("visto_em"), VIGIA_NO_AR_S),
            "esta_maquina": v["maquina"] == _maquina(), "dona": dona}


def dona():
    """A máquina dona da suíte ({"maquina", "usuario", "em"}) ou {} — sem
    dona.json (instalada antes do app), vale quem está no ar."""
    return _ler_json("dona.json", {})


def _nao_sou_dona():
    """A máquina dona é outra? (passaram a suíte para lá)"""
    d = dona().get("maquina")
    return bool(d) and d.upper() != _maquina().upper()


def _largar(log):
    """Esta máquina não é mais a dona: tira a própria tarefa do Agendador (a
    vigia não volta ao entrar no Windows) e apaga o sinal se ele for daqui."""
    try:
        _powershell(f"Unregister-ScheduledTask -TaskName '{TAREFA}' -Confirm:$false -ErrorAction SilentlyContinue")
    except Exception:   # noqa: BLE001 — sem permissão: a vigia só sai de novo a cada vez
        pass
    if (_ler_json("vigia.json", {}).get("maquina") or "").upper() == _maquina().upper():
        (pasta() / "vigia.json").unlink(missing_ok=True)
    log(f"Vigia: a suíte passou para {dona().get('maquina')}; parando nesta máquina.")


def _fmt(iso):
    try:
        return datetime.fromisoformat(str(iso)).strftime("%d/%m %H:%M")
    except ValueError:
        return "?"


def pedido_atual():
    """O pedido do painel ainda válido (esperando ou já iniciado), ou None;
    apaga o vencido."""
    pedido = _ler_json("pedido.json", None)
    if not pedido:
        return None
    if pedido.get("iniciado_em") or _recente(pedido.get("pedido_em"), PEDIDO_VALIDO_S):
        return pedido
    (pasta() / "pedido.json").unlink(missing_ok=True)
    return None


def disparar(etapas, quem=""):
    """"Atualizar agora", de qualquer PC: deixa o pedido na pasta da suíte e a
    vigia da máquina da suíte roda em segundos. Não depende do agendamento."""
    escolhidas = [k for k, _r in ETAPAS if k in (etapas or [])]
    if not escolhidas:
        raise FalhaSuite("Escolha ao menos uma base.")
    if ler_estado().get("rodando"):
        raise SuiteOcupada("A suíte já está rodando: acompanhe o andamento abaixo.")
    if pedido_atual():
        raise SuiteOcupada("Já há uma atualização pedida, esperando a máquina da suíte começar.")
    v = vigia_info()
    if not v["instalada"]:
        raise FalhaSuite("A suíte ainda não foi instalada em nenhuma máquina. Na máquina que vai rodá-la "
                         "(com o SAP), abra o app Suíte de Atualização e clique em Instalar.")
    if not v["no_ar"]:
        raise FalhaSuite(f"A máquina da suíte ({v['maquina']}) não dá sinal desde {_fmt(v.get('visto_em'))}: "
                         "ela precisa estar ligada e com o usuário dela logado no Windows.")
    if v.get("aviso_banco"):
        raise FalhaSuite(v["aviso_banco"])
    _gravar_json("pedido.json", {"etapas": escolhidas, "pedido_em": _agora(), "pedido_por": quem})
    return {"etapas": escolhidas, "maquina": v["maquina"]}


def comando_tratamento(script, argumentos):
    """O tratamento da planilha. No app (.exe) não há python.exe: o próprio
    .exe roda o script (SuiteBiomassa.exe --tratamento ...)."""
    import sys
    return [sys.executable, *(["--tratamento"] if no_app() else [str(script)]), *argumentos]


def comando_etapas(etapas, origem):
    """Uma execução num processo à parte: o comando do terminal ou, no app,
    o próprio .exe (SuiteBiomassa.exe --etapas ...)."""
    import sys
    antes = [sys.executable] if no_app() else [sys.executable, str(RAIZ_PROJETO / "manage.py"), "atualizar_bases"]
    return [*antes, "--etapas", ",".join(etapas), "--origem", origem]


def _rodar_processo(etapas, origem, bater):
    """Roda as etapas num processo à parte (o mesmo comando do terminal) e
    segue dando sinal de vida enquanto ele roda."""
    proc = subprocess.Popen(comando_etapas(etapas, origem), cwd=str(RAIZ_PROJETO), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    while proc.poll() is None:
        bater()
        time.sleep(VIGIA_VOLTA_S)
    return proc.returncode


def _marcar_horario():
    """Horários que caíram até agora (inclusive durante a execução) já contam
    como feitos — como o IgnoreNew do Agendador."""
    agenda = _ler_json("agenda.json", {})
    antigo = agenda.get("ultimo") or ""
    _gravar_json("agenda.json", {**agenda, "ultimo": max(antigo, _horario_atual(ler_config()) or "")})


ORIGEM_LOGBIO = "LogBio"


def logbio_devido(cfg, ultimo, agora=None):
    """Hora de rodar só o LogBio: agendamento ligado, intervalo > 0 e passou o
    intervalo desde a última vez (que conta do início, mesmo se falhou)."""
    n = int(cfg.get("logbio_min") or 0)
    if not cfg.get("ativa") or n <= 0:
        return False
    if not ultimo:
        return True
    agora = agora or datetime.now()
    try:
        return (agora - datetime.fromisoformat(ultimo)).total_seconds() >= n * 60
    except ValueError:
        return True


def _volta_da_vigia(rodar, bater, log):
    """Uma volta: sinal de vida, pedido do painel ou horário agendado.
    Devolve False quando mandaram parar esta máquina."""
    bater()
    if _nao_sou_dona():
        _largar(log)
        return False
    parar = _ler_json("parar_vigia.json", {})
    if parar.get("maquina") == _maquina():
        (pasta() / "parar_vigia.json").unlink(missing_ok=True)
        (pasta() / "vigia.json").unlink(missing_ok=True)
        log("Vigia: desinstalada nesta máquina, parando.")
        return False
    if ler_estado().get("rodando"):          # alguém rodou pelo comando
        return True
    pedido = pedido_atual()
    if pedido and not pedido.get("iniciado_em"):
        _gravar_json("pedido.json", {**pedido, "iniciado_em": _agora()})
        etapas = [k for k, _r in ETAPAS if k in (pedido.get("etapas") or [])]
        origem = "manual" + (f" ({pedido['pedido_por']})" if pedido.get("pedido_por") else "")
    else:
        cfg = ler_config()
        agenda = _ler_json("agenda.json", {})
        h = horario_devido(cfg, agenda.get("ultimo"))
        if h:
            etapas, origem = [k for k, _r in ETAPAS], f"agendada ({h[11:]})"
        elif logbio_devido(cfg, agenda.get("logbio_ultimo")):
            _gravar_json("agenda.json", {**agenda, "logbio_ultimo": _agora()})
            etapas, origem = ["VIAGENS"], f"{ORIGEM_LOGBIO} (a cada {cfg['logbio_min']} min)"
        else:
            return True
    log(f"Vigia: rodando {', '.join(etapas)} — {origem}")
    try:
        log(f"Vigia: terminou (código {rodar(etapas, origem, bater)})")
    finally:
        (pasta() / "pedido.json").unlink(missing_ok=True)
        _marcar_horario()
    return True


ESPERA_LARGAR_S = 6 * 3600   # a antiga pode estar no meio de uma execução longa


def _esperar_largar(voltas=None):
    """Até a vigia da outra máquina parar de dar sinal (ou sumir). False se
    esta deixou de ser a dona enquanto esperava."""
    fim = time.time() + ESPERA_LARGAR_S
    n = 0
    while time.time() < fim and (voltas is None or n < voltas):
        n += 1
        v = vigia_info()
        if not v["no_ar"] or v["esta_maquina"]:
            return True
        if _nao_sou_dona():
            return False
        time.sleep(VIGIA_VOLTA_S)
    return not _nao_sou_dona()


def vigiar(log=print, rodar=None, voltas=None):
    """A vigia da máquina da suíte (manage.py atualizar_bases --vigiar). Uma
    por vez: se outra máquina está no ar, recusa; se já há uma nesta, sai."""
    eu, pid = _maquina(), os.getpid()
    if _nao_sou_dona():
        _largar(log)
        return
    v = vigia_info()
    if v["no_ar"] and not v["esta_maquina"]:
        if not dona():
            raise FalhaSuite(f"A suíte já roda em {v['maquina']} (sinal às {_fmt(v.get('visto_em'))}): "
                             "assuma pelo app da suíte (SuiteBiomassa.exe) ou desinstale lá antes.")
        # Esta é a dona (acabou de assumir): espera a antiga terminar o que
        # estiver rodando e largar — ela vê o dona.json na próxima volta.
        log(f"Vigia: esperando {v['maquina']} largar a suíte…")
        if not _esperar_largar(voltas):
            return
        v = vigia_info()
    if v["no_ar"] and v.get("pid") != pid and _processo_vivo(v.get("pid")):
        log("Vigia: já há uma rodando nesta máquina.")
        return
    rodar = rodar or _rodar_processo
    desde = _agora()
    aviso = {"banco": None}

    def conferir_banco():
        # Projeto à frente do banco: o painel avisa e trava os botões antes
        # de alguém pedir (a execução também recusa, ver _executar_etapas).
        try:
            pendentes = migracoes_pendentes()
        except Exception:   # noqa: BLE001 — banco fora: confere na próxima
            return
        aviso["banco"] = _aviso_versao(pendentes) if pendentes else None

    def bater():
        _gravar_json("vigia.json", {"maquina": eu, "usuario": os.environ.get("USERNAME", ""), "pid": pid,
                                    "desde": desde, "visto_em": _agora(), "projeto": str(RAIZ_PROJETO),
                                    "aviso_banco": aviso["banco"]})
    conferir_banco()
    bater()
    sobra = pedido_atual()
    if sobra and sobra.get("iniciado_em"):   # de uma vigia que caiu no meio
        (pasta() / "pedido.json").unlink(missing_ok=True)
    if not (pasta() / "agenda.json").exists():
        _marcar_horario()                    # instalou agora: não roda o horário que já passou
    log(f"Vigia no ar em {eu} (pasta {pasta()}).")
    n = 0
    while voltas is None or n < voltas:
        n += 1
        if n % CONFERE_BANCO_VOLTAS == 0:
            conferir_banco()
        try:
            if not _volta_da_vigia(rodar, bater, log):
                return
        except Exception as e:   # noqa: BLE001 — rede caiu etc.: a vigia não morre
            log(f"Vigia: {type(e).__name__}: {e}")
        if voltas is None:
            time.sleep(VIGIA_VOLTA_S)


# ── instalação (na máquina da suíte, pelo comando) ───────────────────────────

def _powershell(comando, timeout=30):
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", comando],
                       capture_output=True, text=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def no_app():
    """Rodando dentro do app "Suíte de Atualização" (suite_app/, .exe)."""
    import sys
    return bool(getattr(sys, "frozen", False)) and os.environ.get("BIOMASSA_SUITE_APP") == "1"


def pode_instalar():
    """Só o app da suíte (suite_app/, SuiteBiomassa.exe) instala a vigia: ele
    traz Python e os robôs (13/12/2026: o .bat do projeto saiu)."""
    return no_app()


_USUARIO_WINDOWS = re.compile(r"^(?:[A-Za-z0-9._ -]{1,64}\\)?[A-Za-z0-9._ $-]{1,64}$")


def usuario_windows(usuario=None):
    """DOMÍNIO\\usuário validado (entra num comando do PowerShell). Vazio =
    o usuário de agora."""
    u = (usuario or "").strip()
    if not u:
        return f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")
    if not _USUARIO_WINDOWS.match(u):
        raise FalhaSuite(f"Usuário do Windows inválido: {u!r} (use DOMÍNIO\\usuário).")
    return u


def instalar_tarefa(horas=None, usuario=None, executavel=None, assumir=False, registrar=None):
    """Cria a tarefa que mantém a vigia no ar NESTA máquina: ao entrar no
    Windows e, se ela cair, de novo em até 10 min (sem janela; uma por vez).
    `horas` (opcional) já liga o agendamento nesses horários. Desativa a
    tarefa antiga, só do SGF (não apaga).

    13/12/2026 (app suite_app/): `usuario` = o usuário do Windows que roda a
    suíte (outro que não o de agora exige administrador); `executavel` = o
    .exe instalado (padrão: o que está rodando); `assumir` = a suíte roda em
    outra máquina e passa para esta (dona.json: a outra para sozinha);
    `registrar` = quem roda o comando que cria a tarefa (o app passa um que
    pede administrador; padrão: _powershell)."""
    if not pode_instalar():
        raise FalhaSuite("Instale pelo app da suíte (SuiteBiomassa.exe), na máquina da suíte.")
    import sys
    u = usuario_windows(usuario)
    v = vigia_info()
    outra = v["no_ar"] and not v["esta_maquina"]
    d = dona().get("maquina")
    if not outra and d and d.upper() != _maquina().upper():
        outra = True
    if outra and not assumir:
        raise FalhaSuite(f"A suíte já roda em {v.get('maquina') or d}: assuma por aqui "
                         "(app Suíte de Atualização) ou desinstale lá antes.")
    if horas:
        gravar_config({"horas": horas, "ativa": True})
    acao = f"$a = New-ScheduledTaskAction -Execute '{_ps(executavel or sys.executable)}' -Argument '--vigiar'; "
    cmd = (acao +
           f"$u = '{_ps(u)}'; "
           "$g = @((New-ScheduledTaskTrigger -AtLogOn -User $u), "
           "(New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 10))); "
           "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
           "-ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew; "
           "$p = New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive; "
           f"Register-ScheduledTask -TaskName '{TAREFA}' -Action $a -Trigger $g -Settings $s -Principal $p "
           "-Description 'Biomassa: vigia da suite de atualizacao das bases (core/services/suite_bases.py)' -Force | Out-Null; "
           f"if (Get-ScheduledTask -TaskName '{TAREFA_ANTIGA}' -ErrorAction SilentlyContinue) "
           f"{{ Disable-ScheduledTask -TaskName '{TAREFA_ANTIGA}' | Out-Null }}")
    cod, _s, err = (registrar or _powershell)(cmd, timeout=60)
    if cod != 0:
        dica = (" Para outro usuário do Windows, abra o app como administrador."
                if u.upper() != usuario_windows().upper() else "")
        raise FalhaSuite(f"Não foi possível criar a tarefa: {err[:300]}{dica}")
    if (_ler_json("parar_vigia.json", {}).get("maquina") or "").upper() == _maquina().upper():
        (pasta() / "parar_vigia.json").unlink(missing_ok=True)
    # A dona é gravada ANTES de a vigia nova subir (ela confere o dona.json
    # ao começar) e só depois que a tarefa foi aceita.
    _gravar_json("dona.json", {"maquina": _maquina(), "usuario": u, "em": _agora(),
                               **({"assumiu_de": v.get("maquina") or d} if outra else {})})
    cod, _s, err = _powershell(f"Start-ScheduledTask -TaskName '{TAREFA}'")
    if cod != 0:
        raise FalhaSuite(f"Tarefa criada, mas não iniciou ({err[:200]}): ela sobe ao entrar no Windows "
                         f"com {u}.")


def _ps(texto):
    """Texto entre aspas simples do PowerShell."""
    return str(texto).replace("'", "''")


def desinstalar_tarefa():
    """Apaga a tarefa desta máquina e manda a vigia daqui parar (para passar a
    suíte para outra máquina)."""
    cod, _s, err = _powershell(f"Unregister-ScheduledTask -TaskName '{TAREFA}' -Confirm:$false "
                               "-ErrorAction SilentlyContinue")
    _gravar_json("parar_vigia.json", {"maquina": _maquina(), "em": _agora()})
    if (dona().get("maquina") or "").upper() == _maquina().upper():
        (pasta() / "dona.json").unlink(missing_ok=True)
    if cod != 0:
        raise FalhaSuite(f"O Agendador recusou: {err[:200]}")


# ── painel ───────────────────────────────────────────────────────────────────

def status():
    """O mínimo para o indicador do menu, consultado de qualquer tela: o que
    roda agora (com o passo), o pedido na fila e a última execução. Só lê a
    pasta da suíte; sem ela (sem VPN), `disponivel` False e o menu se cala."""
    if not _existe(_base().parent, 5):
        return {"disponivel": False}
    estado = ler_estado()
    return {"disponivel": True, "agora": _agora(), "rodando": estado.get("rodando"),
            "pedido": pedido_atual(), "ultima": (estado["historico"] or [None])[0]}


def painel():
    """Tudo o que a tela mostra, numa chamada — só arquivos da pasta da suíte."""
    if not _existe(_base().parent, 8):
        raise FalhaSuite(f"Sem acesso à pasta da suíte na rede ({_base()}): confira a VPN e a unidade F:.")
    estado = ler_estado()
    cfg = ler_config()
    vigia = vigia_info()
    pedido = pedido_atual()
    if pedido and vigia["instalada"] and not vigia["no_ar"]:
        (pasta() / "pedido.json").unlink(missing_ok=True)     # a vigia caiu: ninguém vai pegar
        pedido = None
    return {
        "etapas": [{"etapa": k, "rotulo": r, "ultima": estado["ultimas"].get(k)} for k, r in ETAPAS],
        "rodando": estado.get("rodando"),
        "pedido": pedido,
        "historico": estado["historico"][:15],
        "log": log_ultima(),
        "config": cfg,
        "periodos": PERIODOS,
        "logon_multiplo": LOGON_MULTIPLO,
        "agenda": {"ativa": cfg["ativa"], "horas": cfg["horas"], "proximo": proximo_horario(cfg),
                   "logbio_min": cfg["logbio_min"], "logbio_opcoes": list(LOGBIO_MIN_OPCOES)},
        "vigia": vigia,
        "pasta": str(_base()),
        "agora": _agora(),
    }
