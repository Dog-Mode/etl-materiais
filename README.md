# etl-materiais

ETL da base de materiais, PDM e pedidos de cadastro (Hackathon VX Desafio 01).

```bash
uv sync
uv run etl-materiais --input-dir <pasta com os 3 xlsx>
uv run python scripts/verify_spec.py
```

Detalhes em [AGENTS.md](AGENTS.md).
