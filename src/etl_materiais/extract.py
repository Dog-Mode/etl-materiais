"""Extract: read the challenge spreadsheets verbatim, tagging each row with its source location."""

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

BASE_FILE = "base_materiais.xlsx"
PDM_FILE = "padrao_cadastro.xlsx"
PEDIDOS_FILE = "pedidos_cadastro.xlsx"

_BASE_SHEET = "BASE_MATERIAIS"
_PEDIDOS_SHEET = "PEDIDOS"
_PDM_SHEETS = (
    "REGRAS_GERAIS",
    "CLASSES",
    "ATRIBUTOS",
    "GRUPOS_MERCADORIA",
    "UNIDADES",
    "NCM_REFERENCIA",
    "SUBSTANTIVOS_SOBRESSALENTES",
    "SUBSTANTIVOS_CONEXOES",
)

_BASE_COLUMNS = (
    "CODIGO_MATERIAL",
    "DESCRICAO_CURTA",
    "DESCRICAO_LONGA",
    "UNIDADE_MEDIDA",
    "NCM",
    "GRUPO_MERCADORIA",
    "FABRICANTE",
    "REFERENCIA_FABRICANTE",
    "CENTRO",
    "STATUS",
)
_PEDIDOS_COLUMNS = ("ID_PEDIDO", "TEXTO_SOLICITACAO", "TIPO_ANEXO", "CONTEUDO_ANEXO")


class MissingColumnsError(ValueError):
    """Raised when a source sheet lacks a column the pipeline depends on."""


@dataclass(frozen=True)
class Sources:
    """Raw tables read from the input directory."""

    materiais: pd.DataFrame
    pedidos: pd.DataFrame
    pdm: dict[str, pd.DataFrame]
    hashes: dict[str, str]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_sheet(path: Path, sheet: str, required: tuple[str, ...] = ()) -> pd.DataFrame:
    """Read one sheet as text, keeping empty cells as None and adding source columns.

    Args:
        path: Workbook path.
        sheet: Sheet name.
        required: Columns that must exist; a missing one aborts the run.

    Returns:
        DataFrame with every cell as ``str`` or ``None`` plus ``fonte_arquivo``,
        ``fonte_aba`` and ``fonte_linha`` (1-based Excel row, header is row 1).
    """
    df = pd.read_excel(path, sheet_name=sheet, dtype=str, keep_default_na=False, na_values=[""])
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise MissingColumnsError(f"{path.name}/{sheet}: missing columns {missing}")
    df = df.astype(object).where(df.notna(), None)
    df["fonte_arquivo"] = path.name
    df["fonte_aba"] = sheet
    df["fonte_linha"] = range(2, len(df) + 2)
    logger.info("Read %s/%s (%d rows)", path.name, sheet, len(df))
    return df


def extract(input_dir: Path) -> Sources:
    """Read the three source workbooks from ``input_dir``.

    Args:
        input_dir: Directory holding the base, PDM and requests workbooks.

    Returns:
        The raw tables and the SHA-256 of each input file.
    """
    paths = {name: input_dir / name for name in (BASE_FILE, PDM_FILE, PEDIDOS_FILE)}
    absent = [str(p) for p in paths.values() if not p.is_file()]
    if absent:
        raise FileNotFoundError(f"Input files not found: {absent}")

    hashes = {name: _sha256(p) for name, p in paths.items()}
    materiais = _read_sheet(paths[BASE_FILE], _BASE_SHEET, _BASE_COLUMNS)
    pedidos = _read_sheet(paths[PEDIDOS_FILE], _PEDIDOS_SHEET, _PEDIDOS_COLUMNS)
    pdm = {sheet: _read_sheet(paths[PDM_FILE], sheet) for sheet in _PDM_SHEETS}
    return Sources(materiais=materiais, pedidos=pedidos, pdm=pdm, hashes=hashes)
