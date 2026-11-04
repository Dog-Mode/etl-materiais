"""PDM (padrao descritivo de materiais): tidy tables and the class proposal heuristic."""

import logging
import re
from dataclasses import dataclass

import pandas as pd

from etl_materiais.normalize import normalize_text

logger = logging.getLogger(__name__)

_CLASS_SOB = "PDM110"
_CLASS_CONEXAO = "PDM050"
_CLASS_FILTRO = "PDM100"
_NCM_PATTERN = re.compile(r"\d{4}\.\d{2}\.\d{2}")

# Only the qualifier tokens of a phrase must appear within this many leading tokens of the
# description; descriptions put the noun and qualifier first, and searching further away
# picks up words from the application text ("PARA BOMBA ...").
_QUALIFIER_WINDOW = 8

# Token expansions used only to build the search text; the stored description is never touched.
_TOKEN_EXPANSIONS: dict[str, str] = {
    "PARAF": "PARAFUSO",
    "SEXT": "SEXTAVADO",
    "SEXTAVADA": "SEXTAVADO",
    "ALLEN": "SEXTAVADO INTERNO",
    "HEXAGONAL": "SEXTAVADO",
    "INT": "INTERNO",
    "RIG": "RIGIDO",
    "VALV": "VALVULA",
    "ESF": "ESFERA",
    "GAV": "GAVETA",
    "MANG": "MANGUEIRA",
    "HIDR": "HIDRAULICA",
    "JTA": "JUNTA",
    "ELETR": "ELETRODO",
    "FILT": "FILTRO",
    "MANOM": "MANOMETRO",
    "ARR": "ARRUELA",
    "FLG": "FLANGE",
    "DISJ": "DISJUNTOR",
    "CONTACTOR": "CONTATOR",
    "LAMP": "LAMPADA",
    "SEG": "SEGURANCA",
    "EPI": "SEGURANCA",
}
# Expansions that are only safe in noun position: mid-text "T", "COR" or "PCA" mean other things
# (PCA as a unit is "peca"; as a leading noun in FIX01 it abbreviates PORCA).
_HEAD_EXPANSIONS: dict[str, str] = {
    "ROL": "ROLAMENTO",
    "RET": "RETENTOR",
    "COTOV": "COTOVELO",
    "COR": "CORREIA",
    "CONT": "CONTATOR",
    "PCA": "PORCA",
    "T": "TE",
    "JOELHO": "COTOVELO",
    "CURVA": "COTOVELO",
    "CONDUTOR": "CABO ELETRICO",
    "BOTINA": "CALCADO SEGURANCA",
    "ORING": "ANEL O-RING",
    "O-RING": "ANEL O-RING",
}
_PHRASE_EXPANSIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bAUTO[- ]COMPENSADOR\b"), "AUTOCOMPENSADOR"),
    (re.compile(r"\bO[- ]RING\b"), "O-RING"),
    (re.compile(r"^ELEMENTO FILTRANTE\b"), "FILTRO"),
)
# Legacy consolidation marker written into the description: "NAO UTILIZAR - USAR COD 12345678 -".
OBSOLETE_MARKER = re.compile(
    r"^\s*NAO\s+(?:UTILIZAR|USAR)\b[\s\-:,]*(?:USAR\s+)?(?:O\s+)?(?:COD(?:IGO)?\.?\s*:?\s*(\d+))?"
    r"[\s\-:,]*"
)
# Dots and commas stay inside tokens: "8.8", "1.1/4POL" and "M12X1,5" are single values.
_TOKEN_SPLIT = re.compile(r"[^A-Z0-9/#\-.,]+")


@dataclass(frozen=True)
class ClassProposal:
    """Outcome of the class heuristic for one description."""

    id_pdm: str | None
    phrase: str | None
    rule: str
    candidates: tuple[str, ...] = ()


def search_text(description: str) -> str:
    """Build the search text: normalized description with abbreviations expanded."""
    text, _ = normalize_text(description)
    text = OBSOLETE_MARKER.sub("", text or "")
    for pattern, replacement in _PHRASE_EXPANSIONS:
        text = pattern.sub(replacement, text)
    tokens = [t.strip("-.,") for t in _TOKEN_SPLIT.split(text)]
    tokens = [t for t in tokens if t]
    if not tokens:
        return ""
    head = _HEAD_EXPANSIONS.get(tokens[0], _TOKEN_EXPANSIONS.get(tokens[0], tokens[0]))
    return " ".join([head, *(_TOKEN_EXPANSIONS.get(t, t) for t in tokens[1:])])


def _split_ncm(value: str | None) -> list[str]:
    return _NCM_PATTERN.findall(value or "")


def tidy_tables(pdm: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Turn the PDM sheets into join-friendly tables, keeping source location columns.

    Args:
        pdm: Raw PDM sheets keyed by sheet name.

    Returns:
        Tables keyed by their SQLite name.
    """
    classes = pdm["CLASSES"].rename(columns=str.lower)

    ncm_rows: list[dict[str, object]] = []
    for row in pdm["NCM_REFERENCIA"].itertuples(index=False):
        for ncm in _split_ncm(row.NCM):
            ncm_rows.append(
                {
                    "id_pdm": row.ID_PDM,
                    "ncm": ncm,
                    "regra": row.REGRA,
                    "fonte_linha": row.fonte_linha,
                }
            )
    noun_rows = [
        {"id_pdm": id_pdm, "substantivo_qualificador": r.SUBSTANTIVO_E_QUALIFICADOR}
        for sheet, id_pdm in (
            ("SUBSTANTIVOS_SOBRESSALENTES", _CLASS_SOB),
            ("SUBSTANTIVOS_CONEXOES", _CLASS_CONEXAO),
        )
        for r in pdm[sheet].itertuples(index=False)
    ]
    return {
        "pdm_classe": classes,
        "pdm_atributo": pdm["ATRIBUTOS"].rename(columns=str.lower),
        "pdm_ncm": pd.DataFrame(ncm_rows),
        "pdm_unidade": pdm["UNIDADES"].rename(columns=str.lower),
        "pdm_grupo": pdm["GRUPOS_MERCADORIA"].rename(columns=str.lower),
        "pdm_substantivo": pd.DataFrame(noun_rows),
        "pdm_regra": pdm["REGRAS_GERAIS"].rename(columns=str.lower),
    }


class Pdm:
    """Lookup structures derived from the tidy PDM tables."""

    def __init__(self, tables: dict[str, pd.DataFrame]) -> None:
        """Build the lookups.

        Args:
            tables: Output of :func:`tidy_tables`.
        """
        classes = tables["pdm_classe"]
        self.classes: dict[str, dict[str, str | None]] = {
            r["id_pdm"]: r for r in classes.to_dict("records")
        }
        self.units: frozenset[str] = frozenset(tables["pdm_unidade"]["unidade"])
        self.ncm_by_class: dict[str, frozenset[str]] = {
            id_pdm: frozenset(group["ncm"])
            for id_pdm, group in tables["pdm_ncm"].groupby("id_pdm")
        }
        self._phrases = self._build_phrases(classes, tables["pdm_substantivo"])

    @staticmethod
    def _build_phrases(
        classes: pd.DataFrame, nouns: pd.DataFrame
    ) -> list[tuple[tuple[str, ...], str]]:
        phrases: list[tuple[tuple[str, ...], str]] = []
        for r in classes.itertuples(index=False):
            if r.id_pdm in (_CLASS_SOB, _CLASS_CONEXAO):
                continue
            # Noun and qualifier go through search_text together so head-only expansions
            # never fire on the qualifier ("ANEL O-RING" must not become "ANEL ANEL O-RING").
            if r.id_pdm == _CLASS_FILTRO or not r.qualificador:
                phrase = search_text(r.substantivo)
            else:
                phrase = search_text(f"{r.substantivo} {r.qualificador}")
            phrases.append((tuple(phrase.split()), r.id_pdm))
        for r in nouns.itertuples(index=False):
            phrases.append((tuple(search_text(r.substantivo_qualificador).split()), r.id_pdm))
        return phrases

    def propose_class(self, description: str | None, grupo: str | None = None) -> ClassProposal:
        """Propose a PDM class from a description.

        The first token must equal the phrase noun and the remaining phrase tokens must appear
        among the leading tokens. The longest matching phrase wins; a tie between classes is
        reported as ambiguous instead of guessed. When only the bare noun matched and a sibling
        class with the same noun belongs to the record's commodity group (bare "LUVA" in EPI01),
        the result is also ambiguous: the group hints at the sibling but does not prove it.

        Args:
            description: Long (or short) description as written in the source.
            grupo: Commodity group of the record, used only to detect the ambiguity above.

        Returns:
            The proposal; ``id_pdm`` is None when nothing or more than one class matched.
        """
        tokens = search_text(description or "").split()
        if not tokens:
            return ClassProposal(None, None, "SEM DESCRICAO")
        window = set(tokens[:_QUALIFIER_WINDOW])
        same_noun = [(p, c) for p, c in self._phrases if p[0] == tokens[0]]
        if not same_noun:
            return ClassProposal(None, None, f"SUBSTANTIVO NAO RECONHECIDO: {tokens[0]}")
        matches = [(p, c) for p, c in same_noun if all(t in window for t in p[1:])]
        if not matches:
            return ClassProposal(
                None,
                None,
                f"QUALIFICADOR NAO IDENTIFICADO: {tokens[0]}",
                tuple(sorted({c for _, c in same_noun})),
            )
        best_len = max(len(p) for p, _ in matches)
        best = {(" ".join(p), c) for p, c in matches if len(p) == best_len}
        best_classes = tuple(sorted({c for _, c in best}))
        if len(best_classes) > 1:
            return ClassProposal(None, None, "CLASSE AMBIGUA", best_classes)
        phrase = sorted(p for p, _ in best)[0]
        chosen = best_classes[0]
        if best_len == 1 and grupo and self._group(chosen) != grupo:
            siblings = {c for _, c in same_noun if c != chosen and self._group(c) == grupo}
            if siblings:
                return ClassProposal(
                    None, None, "CLASSE AMBIGUA (grupo indica outra classe)",
                    tuple(sorted({chosen, *siblings})),
                )
        return ClassProposal(chosen, phrase, f"FRASE PDM: {phrase}")

    def _group(self, id_pdm: str) -> str | None:
        return (self.classes.get(id_pdm) or {}).get("grupo_mercadoria")
