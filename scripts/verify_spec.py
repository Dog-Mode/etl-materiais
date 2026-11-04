"""Check the ETL spec cases (no test framework yet): pure-function cases, then the output DB.

Usage: uv run python scripts/verify_spec.py [data/processed/materiais.sqlite]
Exit code 1 when any case fails.
"""

import logging
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path

from etl_materiais.normalize import (
    RULE_NCM,
    normalize_ncm,
    normalize_reference,
    normalize_text,
    normalize_unit,
)
from etl_materiais.pdm import OBSOLETE_MARKER, search_text

logger = logging.getLogger("verify_spec")

_PURE_CASES: list[tuple[str, Callable[[], object], object]] = [
    ("ncm-8-digits", lambda: normalize_ncm("73181500")[:2], ("7318.15.00", RULE_NCM)),
    ("ncm-partial-dots", lambda: normalize_ncm("7318.1500")[0], "7318.15.00"),
    ("ncm-standard-no-log", lambda: normalize_ncm("7318.15.00")[1], None),
    ("ncm-7-digits-invalid", lambda: normalize_ncm("7318150")[2], False),
    ("unit-pc-cedilla", lambda: normalize_unit("PÇ")[0], "PC"),
    ("unit-cx-kept", lambda: normalize_unit("CX")[0], "CX"),
    ("ref-suffix-kept", lambda: normalize_reference("6206-2RSH")[0], "6206-2RSH"),
    ("ref-slash-kept", lambda: normalize_reference(" 6205-2rs/c3 ")[0], "6205-2RS/C3"),
    ("text-decimal-kept", lambda: normalize_text("parafuso m10x1,25 1/2pol")[0], "PARAFUSO M10X1,25 1/2POL"),
    ("text-accent", lambda: normalize_text("válvula  esfera aço")[0], "VALVULA ESFERA ACO"),
    ("search-paraf", lambda: search_text("PARAF. SEXT M12X50 8.8").split()[:2], ["PARAFUSO", "SEXTAVADO"]),
    ("search-keeps-8.8", lambda: "8.8" in search_text("PARAF. SEXT M12X50 8.8").split(), True),
    ("search-pca-head-only", lambda: search_text("PCA SEXTAVADA M16 PCA").split()[-1], "PCA"),
    (
        "obsolete-marker",
        lambda: OBSOLETE_MARKER.match("NAO UTILIZAR - USAR COD 14134058 - CORREIA").group(1),
        "14134058",
    ),
]

_MATERIAL_RAW = (
    "from material m join raw_material r on r.CODIGO_MATERIAL = m.codigo_material"
)
_DB_CASES: list[tuple[str, str, object]] = [
    ("rows-material", "select count(*) from material", 23554),
    ("rows-pedido", "select count(*) from pedido", 520),
    ("rows-raw-equal", "select count(*) from raw_material", 23554),
    (
        "rolete-not-bearing",
        "select count(*) from material "
        "where descricao_longa like 'ROLETE%' and id_pdm_proposto = 'PDM020'",
        0,
    ),
    (
        "sextavado-int-is-pdm002",
        "select count(*) from material "
        "where texto_busca like 'PARAFUSO SEXTAVADO INTERNO%' and id_pdm_proposto = 'PDM001'",
        0,
    ),
    (
        "nut-ncm-flagged",
        "select count(*) > 0 from flag f join material m on m.codigo_material = f.chave "
        "where f.tipo = 'NCM_INCOMPATIVEL_CLASSE' and m.id_pdm_proposto = 'PDM003' "
        "and m.ncm = '7318.15.00'",
        1,
    ),
    (
        "packaging-not-converted",
        f"select count(*) {_MATERIAL_RAW} where r.UNIDADE_MEDIDA = 'CX' and m.unidade <> 'CX'",
        0,
    ),
    (
        "ref-never-altered-beyond-case",
        f"select count(*) {_MATERIAL_RAW} where r.REFERENCIA_FABRICANTE is not null "
        "and m.referencia_fabricante <> upper(trim(r.REFERENCIA_FABRICANTE))",
        0,
    ),
    ("every-transform-has-rule", "select count(*) from transformacao where coalesce(regra, '') = ''", 0),
    ("one-run-recorded", "select count(*) from etl_execucao", 1),
]


def _check(case_id: str, got: object, want: object) -> bool:
    ok = got == want
    if ok:
        logger.info("PASS %s", case_id)
    else:
        logger.error("FAIL %s: got %r, want %r", case_id, got, want)
    return ok


def main() -> int:
    """Run every case and return the process exit code."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    db = Path(sys.argv[1] if len(sys.argv) > 1 else "data/processed/materiais.sqlite")
    results = [_check(cid, fn(), want) for cid, fn, want in _PURE_CASES]
    conn = sqlite3.connect(db)
    try:
        results += [
            _check(cid, conn.execute(sql).fetchone()[0], want) for cid, sql, want in _DB_CASES
        ]
    finally:
        conn.close()
    logger.info("%d/%d cases passed", sum(results), len(results))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
