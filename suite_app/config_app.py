"""
Onde o app da suíte mora na máquina e o que ele guarda (13/12/2026).

- C:\\ProgramData\\Biomassa\\Suite\\app\\<versão>\\ — a cópia do app que a tarefa
  do Agendador roda (pasta de todos os usuários: a suíte pode rodar com outro
  usuário do Windows que não o que instalou). Cada versão na sua pasta: a
  vigia da versão anterior continua rodando até largar, sem arquivo preso.
- C:\\ProgramData\\Biomassa\\Suite\\suite_app.json — o banco (padrão: o de
  PRODUÇÃO no F:) e o usuário do Windows escolhido. Nada de senha.

BIOMASSA_SUITE_APP_DIR troca a pasta (testes).
"""
import json
import os
import shutil
import sys
from pathlib import Path

from suite_app.versao import VERSAO

BANCO_PRD = r"F:\BIOMASSA\23. Base de Dados\Banco de dados\biomassa.db"
EXE = "SuiteBiomassa.exe"
PADRAO = {"banco": BANCO_PRD, "usuario": ""}


def pasta_app():
    p = os.environ.get("BIOMASSA_SUITE_APP_DIR")
    return Path(p) if p else Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "Biomassa" / "Suite"


def _arquivo():
    return pasta_app() / "suite_app.json"


def ler():
    cfg = dict(PADRAO)
    try:
        cfg.update({k: v for k, v in json.loads(_arquivo().read_text(encoding="utf-8")).items() if k in PADRAO})
    except (OSError, ValueError):
        pass
    cfg["banco"] = (cfg.get("banco") or BANCO_PRD).strip()
    return cfg


def gravar(**mudancas):
    cfg = ler()
    cfg.update({k: v for k, v in mudancas.items() if k in PADRAO})
    pasta_app().mkdir(parents=True, exist_ok=True)
    tmp = _arquivo().with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, _arquivo())
    return cfg


def pasta_suite(banco):
    """A pasta da suíte fica ao lado do banco (a de PRD: ...\\Banco de dados\\suite)."""
    return Path(banco).parent / "suite"


def e_producao(banco):
    return os.path.normcase(os.path.abspath(banco)) == os.path.normcase(os.path.abspath(BANCO_PRD))


def pasta_versao(versao=VERSAO):
    return pasta_app() / "app" / versao


def exe_atual():
    """O .exe que está rodando (None fora do app empacotado)."""
    return Path(sys.executable) if getattr(sys, "frozen", False) else None


def copiar_app():
    """Copia este app (a pasta do .exe) para a pasta da versão na máquina e
    devolve o .exe de lá — o que a tarefa vai rodar. Já rodando de lá: nada a
    copiar. Apaga as versões antigas que não estão em uso."""
    exe = exe_atual()
    if exe is None:
        raise RuntimeError("Só o app empacotado (SuiteBiomassa.exe) instala.")
    destino = pasta_versao()
    if os.path.normcase(str(exe.parent)) != os.path.normcase(str(destino)):
        tmp = destino.with_name(destino.name + ".copiando")
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(exe.parent, tmp)
        shutil.rmtree(destino, ignore_errors=True)
        os.replace(tmp, destino)
    return destino / EXE


def limpar_versoes_antigas():
    """Apaga as pastas de versões anteriores; a que ainda roda (arquivo preso)
    fica para a próxima vez."""
    base = pasta_app() / "app"
    for p in base.glob("*"):
        if p.is_dir() and p.name != VERSAO:
            shutil.rmtree(p, ignore_errors=True)
