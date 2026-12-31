# Copia versionada de C:\Temp\Python\tratamento_bases.py (do usuario, 29/11/2026),
# usada pela suite de atualizacao das bases (core/services/suite_bases.py) entre
# exportar do SAP e importar no app. Mudou a regra? Mude AQUI (ou aponte o painel
# para outro arquivo em Configuracao).
from __future__ import annotations

import argparse
import configparser
import logging
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from datetime import date, datetime, time as dt_time
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


DEFAULT_ZCP015 = Path(r"C:\Temp\ZCP015.xlsx")
DEFAULT_ZSD033N = Path(r"C:\Temp\ZSD033N.xlsx")
DEFAULT_LOG = Path(r"C:\Temp\tratamento_bases_python.log")
DEFAULT_LABEL_CONFIG = Path(r"C:\Temp\rotulo_confidencialidade.ini")
LABEL_NAME = "Interno - Confidencial"

# Se True, faz backup do arquivo original antes de substitui-lo.
# Para RPA diario normalmente False e suficiente.
CREATE_BACKUP = False

# Quantidade de tentativas para aguardar o arquivo terminar de ser gravado/liberado.
FILE_RETRIES = 10
FILE_RETRY_SECONDS = 1.0


# -----------------------------------------------------------------------------
# Logging
# -----------------------------------------------------------------------------
def configure_logging(log_path: Path) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%d/%m/%Y %H:%M:%S",
        handlers=[
            logging.FileHandler(log_path, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
        force=True,
    )


# -----------------------------------------------------------------------------
# Utilitarios de arquivo
# -----------------------------------------------------------------------------
def wait_for_stable_file(path: Path) -> None:
    """Aguarda o arquivo existir e manter o mesmo tamanho em duas leituras."""
    previous_size: int | None = None

    for attempt in range(1, FILE_RETRIES + 1):
        if path.exists():
            try:
                current_size = path.stat().st_size
                if current_size > 0 and current_size == previous_size:
                    # Testa leitura binaria simples. Nao usa Excel.
                    with path.open("rb") as f:
                        f.read(4)
                    return
                previous_size = current_size
            except OSError:
                pass

        logging.info(
            "Aguardando arquivo ficar disponivel: %s (tentativa %d/%d)",
            path,
            attempt,
            FILE_RETRIES,
        )
        time.sleep(FILE_RETRY_SECONDS)

    if not path.exists():
        raise FileNotFoundError(f"Arquivo nao encontrado: {path}")

    raise RuntimeError(f"Arquivo nao ficou estavel/disponivel: {path}")


def atomic_save(workbook, original_path: Path) -> None:
    """Salva em arquivo temporario e substitui o original de forma atomica."""
    original_path.parent.mkdir(parents=True, exist_ok=True)

    fd, temp_name = tempfile.mkstemp(
        prefix=f".{original_path.stem}_tratando_",
        suffix=original_path.suffix,
        dir=original_path.parent,
    )
    os.close(fd)
    temp_path = Path(temp_name)

    try:
        workbook.save(temp_path)
        workbook.close()

        if CREATE_BACKUP:
            backup_path = original_path.with_suffix(original_path.suffix + ".bak")
            shutil.copy2(original_path, backup_path)
            logging.info("Backup criado: %s", backup_path)

        # os.replace sobrescreve o destino quando permitido pelo sistema operacional.
        os.replace(temp_path, original_path)
    except Exception:
        try:
            workbook.close()
        except Exception:
            pass
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
        raise


# -----------------------------------------------------------------------------
# Cabecalhos
# -----------------------------------------------------------------------------
def normalize_header(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip().lower()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"\s+", " ", text)
    return text


def header_map(ws) -> dict[str, int]:
    result: dict[str, int] = {}
    for col in range(1, ws.max_column + 1):
        key = normalize_header(ws.cell(1, col).value)
        if key:
            result[key] = col
    return result


def find_header(headers: dict[str, int], *accepted_names: str) -> int:
    normalized = [normalize_header(name) for name in accepted_names]

    # Primeiro tenta igualdade exata.
    for name in normalized:
        if name in headers:
            return headers[name]

    # Depois aceita correspondencia parcial para tolerar pequenas variacoes do SAP.
    for key, col in headers.items():
        for name in normalized:
            if name and (name in key or key in name):
                return col

    raise KeyError(f"Cabecalho nao encontrado. Esperado: {accepted_names}")


# -----------------------------------------------------------------------------
# Conversao de numeros armazenados como texto
# -----------------------------------------------------------------------------
_PLAIN_INTEGER = re.compile(r"^[+-]?\d+$")
_PTBR_NUMBER = re.compile(r"^[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?$")
_US_NUMBER = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
_DECIMAL_COMMA = re.compile(r"^[+-]?\d+,\d+$")
_DECIMAL_DOT = re.compile(r"^[+-]?\d+\.\d+$")


def parse_numeric_text(value: Any) -> int | float | None:
    """
    Converte strings numericas para int/float.

    Prioriza o padrao pt-BR:
      '00123'     -> 123
      '123,45'    -> 123.45
      '1.234,56'  -> 1234.56

    Tambem aceita numero no padrao internacional quando inequivoco:
      '1,234.56'  -> 1234.56

    Retorna None quando o texto nao representa numero.
    """
    if not isinstance(value, str):
        return None

    text = value.strip().replace("\u00a0", "").replace(" ", "")
    if not text:
        return None

    # Texto de formula deve continuar texto/formula.
    if text.startswith("="):
        return None

    # Excel as vezes armazena um numero textual com apostrofo inicial.
    if text.startswith("'"):
        text = text[1:].strip()
        if not text:
            return None

    negative_parentheses = text.startswith("(") and text.endswith(")")
    if negative_parentheses:
        text = text[1:-1]

    # Nao converte textos com simbolos/letras. % e moeda ficam fora de proposito.
    if not re.fullmatch(r"[+-]?[0-9.,]+", text):
        return None

    try:
        if _PLAIN_INTEGER.fullmatch(text):
            number: int | float = int(text)

        elif "," in text and "." in text:
            # O separador mais a direita e tratado como decimal.
            if text.rfind(",") > text.rfind("."):
                # 1.234,56
                normalized = text.replace(".", "").replace(",", ".")
            else:
                # 1,234.56
                normalized = text.replace(",", "")
            number = float(normalized)

        elif _DECIMAL_COMMA.fullmatch(text):
            number = float(text.replace(",", "."))

        elif _PTBR_NUMBER.fullmatch(text) and "." in text:
            # Em pt-BR, ponto isolado com grupos de 3 e separador de milhar.
            number = int(text.replace(".", ""))

        elif _US_NUMBER.fullmatch(text) and "," in text:
            number = int(text.replace(",", ""))

        elif _DECIMAL_DOT.fullmatch(text):
            # Caso sem agrupamento de milhar, aceita ponto como decimal.
            number = float(text)

        else:
            return None

        if negative_parentheses:
            number = -number

        # Evita float 123.0 quando o valor e inteiro.
        if isinstance(number, float) and number.is_integer():
            return int(number)
        return number

    except (TypeError, ValueError, OverflowError):
        return None


def convert_numeric_text_cells(ws) -> int:
    converted = 0

    # Linha 1 e cabecalho e nao deve ser convertida.
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            # Preserva datas/horas/numeros que ja estao tipados corretamente.
            if isinstance(cell.value, (int, float, datetime, date, dt_time)):
                continue

            number = parse_numeric_text(cell.value)
            if number is not None:
                cell.value = number
                converted += 1

    return converted


# -----------------------------------------------------------------------------
# Regras ZCP015
# -----------------------------------------------------------------------------
def fill_initial_weighing_date(ws) -> int:
    headers = header_map(ws)
    col_weigh = find_header(headers, "Dt. Pesagem Inicial")
    col_created = find_header(headers, "Data de criação", "Data de criacao")

    filled = 0

    for row in range(2, ws.max_row + 1):
        target = ws.cell(row, col_weigh)
        source = ws.cell(row, col_created)

        target_empty = target.value is None or (
            isinstance(target.value, str) and not target.value.strip()
        )
        source_has_value = source.value is not None and not (
            isinstance(source.value, str) and not source.value.strip()
        )

        if target_empty and source_has_value:
            target.value = source.value
            # Se a celula destino estiver em General, herda o formato de data da origem.
            if target.number_format == "General" and source.number_format:
                target.number_format = source.number_format
            filled += 1

    return filled


def _hashable_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return ("datetime", value.isoformat())
    if isinstance(value, date):
        return ("date", value.isoformat())
    if isinstance(value, dt_time):
        return ("time", value.isoformat())
    if isinstance(value, float):
        # Evita diferencas irrelevantes de representacao binaria.
        return ("float", round(value, 12))
    return (type(value).__name__, value)


def remove_fully_duplicate_rows(ws) -> int:
    """Remove apenas linhas totalmente identicas, preservando a primeira ocorrencia."""
    seen: set[tuple[Any, ...]] = set()
    duplicates: list[int] = []

    max_col = ws.max_column

    for row in range(2, ws.max_row + 1):
        key = tuple(_hashable_value(ws.cell(row, col).value) for col in range(1, max_col + 1))

        if key in seen:
            duplicates.append(row)
        else:
            seen.add(key)

    # Exclui de baixo para cima para nao deslocar os indices restantes.
    for row in reversed(duplicates):
        ws.delete_rows(row, 1)

    return len(duplicates)


# -----------------------------------------------------------------------------
# Processamento das bases
# -----------------------------------------------------------------------------
def process_zcp015(path: Path) -> None:
    wait_for_stable_file(path)
    logging.info("Iniciando ZCP015: %s", path)

    wb = load_workbook(path, data_only=False, keep_links=True)
    ws = wb[wb.sheetnames[0]]

    filled = fill_initial_weighing_date(ws)
    converted = convert_numeric_text_cells(ws)
    duplicates = remove_fully_duplicate_rows(ws)

    atomic_save(wb, path)

    logging.info(
        "ZCP015 concluido | Datas preenchidas: %d | Numeros convertidos: %d | "
        "Linhas 100%% duplicadas removidas: %d",
        filled,
        converted,
        duplicates,
    )


def process_zsd033n(path: Path) -> None:
    wait_for_stable_file(path)
    logging.info("Iniciando ZSD033N: %s", path)

    wb = load_workbook(path, data_only=False, keep_links=True)
    ws = wb[wb.sheetnames[0]]

    converted = convert_numeric_text_cells(ws)

    # Nao remove duplicatas e nao altera campos de data por regra de negocio.
    atomic_save(wb, path)

    logging.info(
        "ZSD033N concluido | Numeros convertidos: %d | Duplicatas preservadas",
        converted,
    )


# -----------------------------------------------------------------------------
# Rotulo de confidencialidade - opcional
# -----------------------------------------------------------------------------
def read_label_config(config_path: Path) -> tuple[str, str]:
    """Le o arquivo gerado pelo VBS de captura: LabelId=... / SiteId=..."""
    if not config_path.exists():
        raise FileNotFoundError(
            f"Configuracao do rotulo nao encontrada: {config_path}. "
            "Execute primeiro o script de captura do rotulo."
        )

    values: dict[str, str] = {}
    for line in config_path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip().lower()] = value.strip()

    label_id = values.get("labelid", "")
    site_id = values.get("siteid", "")

    if not label_id or not site_id:
        raise RuntimeError(f"LabelId ou SiteId ausente em {config_path}")

    return label_id, site_id


def apply_sensitivity_label(path: Path, config_path: Path) -> None:
    """
    Aplica 'Interno - Confidencial' via Excel COM.

    Esta etapa e opcional e requer Windows + Microsoft Excel + pywin32.
    O tratamento dos dados nao depende dela.
    """
    try:
        import win32com.client  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "pywin32 nao instalado. Execute: pip install pywin32"
        ) from exc

    label_id, site_id = read_label_config(config_path)
    excel = None
    wb = None

    try:
        excel = win32com.client.DispatchEx("Excel.Application")
        excel.Visible = False
        excel.DisplayAlerts = False

        # UpdateLinks=0, ReadOnly=False, IgnoreReadOnlyRecommended=True
        wb = excel.Workbooks.Open(
            str(path),
            UpdateLinks=0,
            ReadOnly=False,
            IgnoreReadOnlyRecommended=True,
        )

        sens = wb.SensitivityLabel
        current = sens.GetLabel()
        current_name = ""
        try:
            current_name = str(current.LabelName or "").strip()
        except Exception:
            pass

        if current_name.casefold() != LABEL_NAME.casefold():
            info = sens.CreateLabelInfo()
            info.LabelId = label_id
            info.LabelName = LABEL_NAME
            info.SiteId = site_id
            info.AssignmentMethod = 1  # PRIVILEGED
            info.IsEnabled = True
            info.SetDate = datetime.now()
            sens.SetLabel(info, info)
            wb.Save()
            logging.info("Rotulo aplicado em %s: %s", path.name, LABEL_NAME)
        else:
            logging.info("Rotulo ja presente em %s: %s", path.name, LABEL_NAME)

    finally:
        if wb is not None:
            try:
                wb.Close(SaveChanges=False)
            except Exception:
                pass
        if excel is not None:
            try:
                excel.Quit()
            except Exception:
                pass


# -----------------------------------------------------------------------------
# CLI / RPA
# -----------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Tratamento diario das bases ZCP015 e ZSD033N exportadas do SAP."
    )
    parser.add_argument("--zcp015", type=Path, default=DEFAULT_ZCP015)
    parser.add_argument("--zsd033n", type=Path, default=DEFAULT_ZSD033N)
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG)
    parser.add_argument("--skip-zcp015", action="store_true")
    parser.add_argument("--skip-zsd033n", action="store_true")
    parser.add_argument(
        "--apply-label",
        action="store_true",
        help="Aplica o rotulo 'Interno - Confidencial' via Excel COM ao final.",
    )
    parser.add_argument(
        "--label-config",
        type=Path,
        default=DEFAULT_LABEL_CONFIG,
        help="Arquivo com LabelId e SiteId do rotulo.",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    configure_logging(args.log)

    logging.info("========== INICIO DO TRATAMENTO ==========")

    processed: list[Path] = []

    try:
        if not args.skip_zcp015:
            process_zcp015(args.zcp015)
            processed.append(args.zcp015)

        if not args.skip_zsd033n:
            process_zsd033n(args.zsd033n)
            processed.append(args.zsd033n)

        if args.apply_label:
            for path in processed:
                apply_sensitivity_label(path, args.label_config)

        logging.info("Tratamento concluido com sucesso.")
        logging.info("=========== FIM DO TRATAMENTO ===========")
        return 0

    except Exception as exc:
        logging.exception("ERRO NO TRATAMENTO: %s", exc)
        logging.info("=========== FIM COM ERRO =================")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
