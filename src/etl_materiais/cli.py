"""Command line entry point: ``etl-materiais --input-dir <dir>``."""

import argparse
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path

from etl_materiais.extract import extract
from etl_materiais.load import load
from etl_materiais.pdm import Pdm, tidy_tables
from etl_materiais.transform import transform

logger = logging.getLogger(__name__)

_DEFAULT_OUTPUT = Path("data/processed/materiais.sqlite")


def run(input_dir: Path, output: Path) -> None:
    """Run extract, transform and load once.

    Args:
        input_dir: Directory with the three source workbooks.
        output: SQLite file to (re)create.
    """
    run_id = uuid.uuid4().hex[:12]
    started_at = datetime.now(timezone.utc)
    logger.info("ETL run %s: %s -> %s", run_id, input_dir, output)

    sources = extract(input_dir)
    pdm_tables = tidy_tables(sources.pdm)
    result = transform(sources.materiais, sources.pedidos, Pdm(pdm_tables))
    tables = {
        "raw_material": sources.materiais,
        "raw_pedido": sources.pedidos,
        **pdm_tables,
        "material": result.material,
        "pedido": result.pedido,
        "pedido_anexo_campo": result.pedido_anexo_campo,
        "transformacao": result.transformacao,
        "flag": result.flag,
    }
    load(output, tables, run_id, started_at, sources.hashes)


def main() -> None:
    """Parse arguments, configure logging and run the ETL."""
    parser = argparse.ArgumentParser(prog="etl-materiais", description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True,
                        help="directory with base_materiais, padrao_cadastro, pedidos_cadastro")
    parser.add_argument("--output", type=Path, default=_DEFAULT_OUTPUT,
                        help=f"SQLite output (default: {_DEFAULT_OUTPUT})")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    run(args.input_dir, args.output)


if __name__ == "__main__":
    main()
