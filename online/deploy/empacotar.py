"""
Empacota o Portal de Campo (pasta online/) para subir no servidor.

    python online/deploy/empacotar.py

Gera online/deploy/pacotes/portal_AAAAMMDD_HHMM.tar.gz com o código, os
templates, os estáticos e os modelos da leitura do ticket (descarga/modelos/).
Fica de fora o que é só desta máquina: banco de dev, fotos, certificado do
teste no celular, caches e pacotes anteriores.
"""
import tarfile
import time
from pathlib import Path

ONLINE = Path(__file__).resolve().parent.parent
SAIDA = ONLINE / "deploy" / "pacotes"

FORA_PASTAS = {"media", "staticfiles", ".cert", "__pycache__", "pacotes", ".pytest_cache"}
FORA_ARQUIVOS = {"online.db", "online.db-journal", "online.db-wal", "online.db-shm"}
FORA_SUFIXOS = {".pyc", ".pyo", ".log"}


def entra(caminho: Path) -> bool:
    rel = caminho.relative_to(ONLINE)
    if any(p in FORA_PASTAS for p in rel.parts):
        return False
    return caminho.name not in FORA_ARQUIVOS and caminho.suffix not in FORA_SUFIXOS


def main():
    SAIDA.mkdir(parents=True, exist_ok=True)
    destino = SAIDA / f"portal_{time.strftime('%Y%m%d_%H%M')}.tar.gz"
    arquivos = sorted(p for p in ONLINE.rglob("*") if p.is_file() and entra(p))
    obrigatorios = ["manage.py", "requirements.txt", "deploy/instalar.sh", "descarga/leitura.py"]
    faltam = [o for o in obrigatorios if not (ONLINE / o).is_file()]
    if faltam:
        raise SystemExit(f"Faltam no pacote: {faltam}")
    if not list((ONLINE / "descarga" / "modelos").glob("*.onnx")):
        raise SystemExit("Faltam os modelos da leitura do ticket em descarga/modelos/.")
    with tarfile.open(destino, "w:gz") as tar:
        for p in arquivos:
            info = tar.gettarinfo(str(p), arcname=p.relative_to(ONLINE).as_posix())
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if p.suffix == ".sh":
                info.mode = 0o755
            with open(p, "rb") as f:
                tar.addfile(info, f)
    mb = destino.stat().st_size / 2**20
    print(f"{destino}  ({len(arquivos)} arquivos, {mb:.1f} MB)")


if __name__ == "__main__":
    main()
