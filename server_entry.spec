# Build: python -m PyInstaller server_entry.spec --noconfirm --clean
# Gera dist/server_entry/ (modo onedir) — copiado como recurso do Tauri
# (bundle.resources em src-tauri/tauri.conf.json), não via externalBin.
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

PROJECT_ROOT = Path(SPECPATH)

datas = []
binaries = []
hiddenimports = []

# reportlab: gera o PDF do relatorio de Faturamento por fornecedor. Puxa PIL
# (Pillow) como dependencia obrigatoria — nao e opcional nem so quando se usa
# imagem —, e o PIL precisa ser coletado explicitamente porque o reportlab so
# o importa em tempo de execucao, o que o PyInstaller nao detecta sozinho.
# pypdfium2 (+ pypdfium2_raw, que traz o pdfium.dll): imagem PNG do 📷 Print do
# Recebimento Diário (core/services/print_imagem.py), importado só na hora.
for pkg in ("django", "rest_framework", "corsheaders", "pandas", "reportlab", "PIL",
            "pypdfium2", "pypdfium2_raw"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

hiddenimports += collect_submodules("core")
hiddenimports += collect_submodules("config")

# frontend/ e core/static/ viram recursos empacotados — servidos por
# core/urls_frontend.py via settings.BASE_DIR (== sys._MEIPASS quando frozen)
datas += [
    (str(PROJECT_ROOT / "frontend"), "frontend"),
    (str(PROJECT_ROOT / "core" / "static"), "core/static"),
]

a = Analysis(
    [str(PROJECT_ROOT / "scripts" / "server_entry.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # Nenhuma dessas é usada pelo app — são pacotes instalados no Python
    # global por outros projetos nesta máquina (confirmado: sem nenhum
    # import em core/); sem excludes, o PyInstaller os detecta como
    # dependências opcionais do pandas e infla o build em
    # centenas de MB desnecessariamente (torch sozinho tinha 310MB).
    excludes=[
        "cv2", "torch", "torchvision", "scipy", "matplotlib", "safetensors",
        "psycopg2", "psycopg2_binary", "botocore", "boto3", "s3fs", "gcsfs",
        "google", "google.cloud",
        # Robô do SGF (core/services/sgf_robo.py): roda pela tarefa agendada no
        # .venv, nunca pelo app instalado — e o playwright são ~78 MB (1.4.3).
        "playwright",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="server_entry",
    console=True,  # manter True até a validação isolada passar; False depois
    icon=str(PROJECT_ROOT / "src-tauri" / "icons" / "icon.ico"),
)

coll = COLLECT(
    exe, a.binaries, a.zipfiles, a.datas,
    name="server_entry",
)
