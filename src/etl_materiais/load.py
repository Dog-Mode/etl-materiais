"""Load: write every table into one SQLite file, replacing the previous output atomically."""

import json
import logging
import os
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

_INDEXES = (
    "CREATE UNIQUE INDEX ix_material_codigo ON material (codigo_material)",
    "CREATE INDEX ix_material_classe ON material (id_pdm_proposto)",
    "CREATE INDEX ix_raw_material_codigo ON raw_material (CODIGO_MATERIAL)",
    "CREATE INDEX ix_flag_chave ON flag (entidade, chave)",
    "CREATE INDEX ix_flag_tipo ON flag (tipo)",
    "CREATE INDEX ix_transformacao_chave ON transformacao (entidade, chave)",
    "CREATE INDEX ix_anexo_pedido ON pedido_anexo_campo (id_pedido)",
)


def load(
    output: Path,
    tables: dict[str, pd.DataFrame],
    run_id: str,
    started_at: datetime,
    hashes: dict[str, str],
) -> None:
    """Write ``tables`` plus the run record to ``output``.

    The database is built in a sibling temp file and renamed over ``output`` only after the
    commit, so a failed run leaves the previous output intact.

    Args:
        output: Target SQLite path.
        tables: Table name to DataFrame.
        run_id: Identifier of this run.
        started_at: Run start time (UTC).
        hashes: SHA-256 per input file name.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(f".{output.name}.{run_id}.tmp")
    try:
        # Closed explicitly: on Windows an open handle blocks both the rename and the cleanup.
        conn = sqlite3.connect(tmp)
        with conn:
            for name, df in tables.items():
                df.to_sql(name, conn, index=False, if_exists="replace")
                logger.info("Loaded %s (%d rows)", name, len(df))
            for ddl in _INDEXES:
                conn.execute(ddl)
            pd.DataFrame(
                [
                    {
                        "id_execucao": run_id,
                        "iniciado_em": started_at.isoformat(),
                        "finalizado_em": datetime.now(started_at.tzinfo).isoformat(),
                        "arquivos_sha256": json.dumps(hashes, sort_keys=True),
                    }
                ]
            ).to_sql("etl_execucao", conn, index=False)
        conn.close()
        os.replace(tmp, output)
    except Exception as e:
        logger.error("Load failed (%s); previous output at %s left untouched", e, output)
        if "conn" in locals():
            conn.close()
        tmp.unlink(missing_ok=True)
        raise
    logger.info("Wrote %s", output)
