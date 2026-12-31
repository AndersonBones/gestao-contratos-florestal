"""
SuiteBiomassa.exe — o app da suíte de atualização das bases (13/12/2026).

    SuiteBiomassa.exe                         a tela (instalar, contas, situação)
    SuiteBiomassa.exe --vigiar                a vigia (a tarefa do Agendador roda isto)
    SuiteBiomassa.exe --etapas SGF,ZCP015 --origem "..."   uma execução (a vigia chama)
    SuiteBiomassa.exe --tratamento ...        scripts/tratamento_bases.py (a etapa do SAP chama)

Mesmo código do projeto (core/services/suite_bases.py), empacotado com Python,
Django, pandas e o Playwright: na máquina da suíte não precisa de mais nada
além do Edge, do SAP GUI e do acesso ao F:. Em dev: python -m suite_app.entrada
"""
import os
import sys
from pathlib import Path


def raiz():
    """A pasta com config/, core/ e scripts/ (o projeto em dev; dentro do .exe, _MEIPASS)."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


def _pasta_log():
    p = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Biomassa" / "suite"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _saida(nome=None):
    """O .exe não tem console (a tarefa roda sem janela): o que seria impresso
    vai para %LOCALAPPDATA%\\Biomassa\\suite\\<nome> — ou para o pipe de quem
    chamou, se houver."""
    if nome:
        fh = open(_pasta_log() / nome, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = fh
        return
    for fd, attr in ((1, "stdout"), (2, "stderr")):
        if getattr(sys, attr) is None:
            try:
                setattr(sys, attr, os.fdopen(fd, "w", encoding="utf-8", buffering=1))
            except OSError:
                setattr(sys, attr, open(os.devnull, "w", encoding="utf-8"))


def preparar():
    """Ambiente da suíte: o banco escolhido (padrão: PRD), a pasta da suíte ao
    lado dele e o Django."""
    from suite_app import config_app
    os.environ["BIOMASSA_SUITE_APP"] = "1"
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    cfg = config_app.ler()
    os.environ["BIOMASSA_DB_PATH"] = cfg["banco"]
    os.environ["BIOMASSA_SUITE_DIR"] = str(config_app.pasta_suite(cfg["banco"]))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    if str(raiz()) not in sys.path:
        sys.path.insert(0, str(raiz()))
    import django
    django.setup()
    return cfg


def _arg(args, nome, padrao=""):
    return args[args.index(nome) + 1] if nome in args and args.index(nome) + 1 < len(args) else padrao


def main(args=None):
    args = list(sys.argv[1:] if args is None else args)

    if args[:1] == ["--tratamento"]:
        import runpy
        _saida()
        script = raiz() / "scripts" / "tratamento_bases.py"
        sys.argv = [str(script), *args[1:]]
        runpy.run_path(str(script), run_name="__main__")
        return 0

    if "--vigiar" in args:
        _saida("suite.log")
        from datetime import datetime
        print(f"===== {datetime.now():%d/%m/%Y %H:%M:%S} vigia (app da suíte)")
        preparar()
        from core.services import suite_bases as suite
        try:
            suite.vigiar(log=print)
        except suite.FalhaSuite as e:
            print(f"Vigia: {e}")
            return 1
        return 0

    if "--etapas" in args:
        _saida("suite.log")
        preparar()
        from core.services import suite_bases as suite
        lista = [e.strip().upper() for e in _arg(args, "--etapas").split(",") if e.strip()] or None
        try:
            r = suite.executar(lista, _arg(args, "--origem", "manual (app da suíte)"), log=print)
        except suite.FalhaSuite as e:
            print(f"Suíte: {e}")
            return 1
        return 1 if r["situacao"] == "erro" else 0

    preparar()
    from suite_app import tela
    tela.abrir()
    return 0


if __name__ == "__main__":
    sys.exit(main())
