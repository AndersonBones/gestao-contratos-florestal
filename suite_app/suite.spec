# App "Suíte de Atualização" (suite_app/LEIA-ME.md).
# Build (na raiz do projeto, com o .venv):  suite_app\gerar.bat
# Gera dist\SuiteBiomassa\ (onedir): SuiteBiomassa.exe + _internal\.
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

PROJECT_ROOT = Path(SPECPATH).parent

datas, binaries, hiddenimports = [], [], []
# Mesmo conjunto do backend do desktop (server_entry.spec) + o Playwright
# (os robôs do SGF e do LogBio; traz o driver, usa o Edge da máquina) e o
# openpyxl (tratamento da planilha do SAP).
for pkg in ("django", "rest_framework", "corsheaders", "pandas", "reportlab", "PIL",
            "pypdfium2", "pypdfium2_raw", "playwright", "openpyxl", "xlsxwriter", "certifi"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

hiddenimports += collect_submodules("core")
hiddenimports += collect_submodules("config")
hiddenimports += collect_submodules("suite_app")
hiddenimports += ["tkinter", "tkinter.ttk", "tkinter.messagebox"]

# Scripts da suíte (SAP, Excel, tratamento): lidos do disco em
# RAIZ_PROJETO/scripts (== _MEIPASS/scripts no .exe).
for nome in ("sap_conectar.vbs", "sap_exportar.vbs", "fechar_excel.vbs", "tratamento_bases.py"):
    datas.append((str(PROJECT_ROOT / "scripts" / nome), "scripts"))

a = Analysis(
    [str(PROJECT_ROOT / "suite_app" / "entrada.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=[
        "cv2", "torch", "torchvision", "scipy", "matplotlib", "safetensors",
        "psycopg2", "psycopg2_binary", "botocore", "boto3", "s3fs", "gcsfs",
        "google", "google.cloud", "freezegun",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="SuiteBiomassa",
    console=False,          # a tarefa roda sem janela; o que sairia no console vai para suite.log
    icon=str(PROJECT_ROOT / "src-tauri" / "icons" / "icon.ico"),
)

coll = COLLECT(
    exe, a.binaries, a.zipfiles, a.datas,
    name="SuiteBiomassa",
)
