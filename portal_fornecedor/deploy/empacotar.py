"""
Empacota o Portal do Fornecedor (pasta portal_fornecedor/) para subir no servidor.

    python portal_fornecedor/deploy/empacotar.py

Gera portal_fornecedor/deploy/pacotes/fornecedor_AAAAMMDD_HHMM.tar.gz com o
código, os templates, os estáticos e as raízes da ICP-Brasil
(relatorios/raizes_icp/). Fica de fora o que é só desta máquina: banco de dev,
PDFs, caches e pacotes anteriores.
"""
import tarfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "deploy" / "pacotes"

FORA_PASTAS = {"media", "staticfiles", "__pycache__", "pacotes", ".pytest_cache"}
FORA_ARQUIVOS = {"portal.db", "portal.db-journal", "portal.db-wal", "portal.db-shm"}
FORA_SUFIXOS = {".pyc", ".pyo", ".log"}


def entra(caminho: Path) -> bool:
    rel = caminho.relative_to(RAIZ)
    if any(p in FORA_PASTAS for p in rel.parts):
        return False
    return caminho.name not in FORA_ARQUIVOS and caminho.suffix not in FORA_SUFIXOS


def main():
    SAIDA.mkdir(parents=True, exist_ok=True)
    obrigatorios = ["manage.py", "requirements.txt", "deploy/instalar.sh", "relatorios/assinatura.py"]
    faltam = [o for o in obrigatorios if not (RAIZ / o).is_file()]
    if faltam:
        raise SystemExit(f"Faltam no pacote: {faltam}")
    raizes = [p for p in (RAIZ / "relatorios" / "raizes_icp").glob("*")
              if p.suffix.lower() in (".crt", ".cer", ".pem")]
    if not raizes:
        print("ATENÇÃO: relatorios/raizes_icp/ está vazia. Sem as AC Raiz da ICP-Brasil toda "
              "assinatura vai para a análise manual da equipe. Baixe os certificados no "
              "repositório AC-Raiz do ITI (gov.br/iti) e empacote de novo.")
    destino = SAIDA / f"fornecedor_{time.strftime('%Y%m%d_%H%M')}.tar.gz"
    arquivos = sorted(p for p in RAIZ.rglob("*") if p.is_file() and entra(p))
    with tarfile.open(destino, "w:gz") as tar:
        for p in arquivos:
            info = tar.gettarinfo(str(p), arcname=p.relative_to(RAIZ).as_posix())
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if p.suffix == ".sh":
                info.mode = 0o755
            with open(p, "rb") as f:
                tar.addfile(info, f)
    mb = destino.stat().st_size / 2**20
    print(f"{destino}  ({len(arquivos)} arquivos, {mb:.1f} MB, {len(raizes)} raiz(es) ICP-Brasil)")


if __name__ == "__main__":
    main()
