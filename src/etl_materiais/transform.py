"""Transform: normalized materials and requests, the transformation log and defect flags."""

import logging
import re
from dataclasses import dataclass, field

import pandas as pd

from etl_materiais.normalize import (
    PACKAGING_UNITS,
    normalize_ncm,
    normalize_reference,
    normalize_text,
    normalize_unit,
)
from etl_materiais.pdm import OBSOLETE_MARKER, Pdm, search_text

logger = logging.getLogger(__name__)

_ERP_SHORT_TEXT_LIMIT = 40

SEV_ALTA = "ALTA"
SEV_MEDIA = "MEDIA"
SEV_INFO = "INFO"


@dataclass
class _Log:
    """Accumulates transformation and flag rows for one entity type."""

    entidade: str
    transformacoes: list[dict[str, object]] = field(default_factory=list)
    flags: list[dict[str, object]] = field(default_factory=list)

    def transform(self, chave: str, campo: str, original: object, novo: object, regra: str) -> None:
        self.transformacoes.append(
            {
                "entidade": self.entidade,
                "chave": chave,
                "campo": campo,
                "valor_original": original,
                "valor_normalizado": novo,
                "regra": regra,
            }
        )

    def flag(self, chave: str, tipo: str, severidade: str, detalhe: str) -> None:
        self.flags.append(
            {
                "entidade": self.entidade,
                "chave": chave,
                "tipo": tipo,
                "severidade": severidade,
                "detalhe": detalhe,
            }
        )


@dataclass(frozen=True)
class Transformed:
    """Output of the transform stage."""

    material: pd.DataFrame
    pedido: pd.DataFrame
    pedido_anexo_campo: pd.DataFrame
    transformacao: pd.DataFrame
    flag: pd.DataFrame


def _apply(log: _Log, chave: str, campo: str, original: object, result: tuple) -> object:
    value, rule = result[0], result[1]
    if rule:
        log.transform(chave, campo, original, value, rule)
    return value


def _ncm_flags(log: _Log, code: str, original: str | None, ncm: str | None, valid: bool,
               id_pdm: str | None, pdm: Pdm) -> None:
    if ncm is None:
        log.flag(code, "NCM_AUSENTE", SEV_ALTA, "NCM nao informado no cadastro")
        return
    if not valid:
        log.flag(code, "NCM_FORMATO_INVALIDO", SEV_ALTA, f"NCM '{original}' nao tem 8 digitos")
        return
    if original != ncm:
        log.flag(code, "NCM_FORMATO_NAO_PADRAO", SEV_INFO, f"'{original}' -> '{ncm}'")
    expected = pdm.ncm_by_class.get(id_pdm or "")
    if expected and ncm not in expected:
        log.flag(
            code,
            "NCM_INCOMPATIVEL_CLASSE",
            SEV_ALTA,
            f"{ncm} fora do esperado para {id_pdm}: {', '.join(sorted(expected))} "
            "(decisao do fiscal)",
        )


def _unit_flags(log: _Log, code: str, original: str | None, unit: str | None,
                id_pdm: str | None, pdm: Pdm) -> None:
    if unit is None:
        log.flag(code, "UNIDADE_AUSENTE", SEV_ALTA, "Unidade de medida nao informada")
        return
    if unit in PACKAGING_UNITS:
        log.flag(
            code,
            "UNIDADE_EMBALAGEM_SEM_FATOR",
            SEV_ALTA,
            f"'{original}' e unidade de embalagem; conversao so com fator cadastrado e confirmado",
        )
    elif unit not in pdm.units:
        log.flag(code, "UNIDADE_FORA_PDM", SEV_MEDIA, f"'{original}' nao consta na aba UNIDADES")
    standard = (pdm.classes.get(id_pdm or "") or {}).get("unidade_padrao")
    if standard and unit != standard:
        log.flag(
            code, "UNIDADE_DIVERGENTE_CLASSE", SEV_MEDIA, f"'{unit}' difere do padrao '{standard}'"
        )


def transform_materials(raw: pd.DataFrame, pdm: Pdm) -> tuple[pd.DataFrame, _Log]:
    """Normalize the materials base, propose classes and raise defect flags.

    Args:
        raw: Raw ``BASE_MATERIAIS`` rows.
        pdm: PDM lookups.

    Returns:
        The ``material`` table and the log with transformations and flags.
    """
    log = _Log("MATERIAL")
    rows: list[dict[str, object]] = []
    for r in raw.to_dict("records"):
        code = r["CODIGO_MATERIAL"]
        longa = _apply(log, code, "DESCRICAO_LONGA", r["DESCRICAO_LONGA"],
                       normalize_text(r["DESCRICAO_LONGA"]))
        curta = _apply(log, code, "DESCRICAO_CURTA", r["DESCRICAO_CURTA"],
                       normalize_text(r["DESCRICAO_CURTA"]))
        ncm, ncm_rule, ncm_valid = normalize_ncm(r["NCM"])
        if ncm_rule:
            log.transform(code, "NCM", r["NCM"], ncm, ncm_rule)
        unit = _apply(log, code, "UNIDADE_MEDIDA", r["UNIDADE_MEDIDA"],
                      normalize_unit(r["UNIDADE_MEDIDA"]))
        fabricante = _apply(log, code, "FABRICANTE", r["FABRICANTE"],
                            normalize_text(r["FABRICANTE"]))
        referencia = _apply(log, code, "REFERENCIA_FABRICANTE", r["REFERENCIA_FABRICANTE"],
                            normalize_reference(r["REFERENCIA_FABRICANTE"]))

        marker = OBSOLETE_MARKER.match(longa or "")
        if marker:
            substitute = marker.group(1)
            sev = SEV_ALTA if r["STATUS"] == "ATIVO" else SEV_INFO
            log.flag(
                code,
                "MARCADO_NAO_UTILIZAR",
                sev,
                f"descricao indica substituto {substitute or '(codigo nao informado)'}; "
                f"status atual {r['STATUS']}",
            )
        proposal = pdm.propose_class(r["DESCRICAO_LONGA"] or r["DESCRICAO_CURTA"],
                                     r["GRUPO_MERCADORIA"])
        classe = pdm.classes.get(proposal.id_pdm or "") or {}
        if proposal.id_pdm is None:
            detail = proposal.rule
            if proposal.candidates:
                detail += f" (candidatas: {', '.join(proposal.candidates)})"
            log.flag(code, "CLASSE_NAO_IDENTIFICADA", SEV_MEDIA, detail)
        elif classe.get("grupo_mercadoria") and r["GRUPO_MERCADORIA"] != classe["grupo_mercadoria"]:
            log.flag(
                code,
                "GRUPO_DIVERGENTE_CLASSE",
                SEV_MEDIA,
                f"grupo '{r['GRUPO_MERCADORIA']}' difere de '{classe['grupo_mercadoria']}' "
                f"da classe {proposal.id_pdm}",
            )

        _ncm_flags(log, code, r["NCM"], ncm, ncm_valid, proposal.id_pdm, pdm)
        _unit_flags(log, code, r["UNIDADE_MEDIDA"], unit, proposal.id_pdm, pdm)
        if r["DESCRICAO_CURTA"] and len(r["DESCRICAO_CURTA"]) >= _ERP_SHORT_TEXT_LIMIT:
            log.flag(code, "DESCRICAO_CURTA_TRUNCADA", SEV_INFO,
                     f"descricao curta no limite de {_ERP_SHORT_TEXT_LIMIT} caracteres do ERP")

        rows.append(
            {
                "codigo_material": code,
                "descricao_longa": longa,
                "descricao_curta": curta,
                "texto_busca": search_text(r["DESCRICAO_LONGA"] or r["DESCRICAO_CURTA"] or ""),
                "unidade": unit,
                "ncm": ncm,
                "ncm_formato_valido": ncm_valid,
                "grupo_mercadoria": r["GRUPO_MERCADORIA"],
                "fabricante": fabricante,
                "referencia_fabricante": referencia,
                "centro": r["CENTRO"],
                "status": r["STATUS"],
                "substituto_indicado": marker.group(1) if marker else None,
                "id_pdm_proposto": proposal.id_pdm,
                "classe_regra": proposal.rule,
                "classe_estado": "proposto, aguardando validacao" if proposal.id_pdm else None,
            }
        )
    known = {row["codigo_material"]: row["status"] for row in rows}
    for row in rows:
        sub = row["substituto_indicado"]
        if sub and sub not in known:
            log.flag(row["codigo_material"], "SUBSTITUTO_INEXISTENTE", SEV_ALTA,
                     f"substituto {sub} nao existe na base")
        elif sub and known[sub] != "ATIVO":
            log.flag(row["codigo_material"], "SUBSTITUTO_INATIVO", SEV_ALTA,
                     f"substituto {sub} esta {known[sub]}")
    logger.info("Transformed %d materials", len(rows))
    return pd.DataFrame(rows), log


_FICHA_LINE = re.compile(r"^\s*([^:\n]{1,60}?)\s*:\s*(.*?)\s*$")


def parse_attachment(tipo: str | None, conteudo: str | None) -> list[tuple[str, str]]:
    """Split an attachment into ordered ``(key, value)`` pairs, values kept as written.

    Args:
        tipo: ``FICHA TECNICA`` or ``CATALOGO FORNECEDOR``.
        conteudo: Attachment text.

    Returns:
        Pairs in source order; unknown types or empty content give an empty list.
    """
    if not conteudo:
        return []
    if tipo == "FICHA TECNICA":
        pairs = []
        for line in conteudo.splitlines():
            m = _FICHA_LINE.match(line)
            if m:
                pairs.append((m.group(1), m.group(2)))
        return pairs
    if tipo == "CATALOGO FORNECEDOR":
        return [(f"CAMPO_{i}", part.strip()) for i, part in enumerate(conteudo.split("|"), 1)]
    return []


def transform_requests(raw: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, _Log]:
    """Normalize request texts and parse their attachments.

    Args:
        raw: Raw ``PEDIDOS`` rows.

    Returns:
        The ``pedido`` and ``pedido_anexo_campo`` tables and the log.
    """
    log = _Log("PEDIDO")
    pedidos: list[dict[str, object]] = []
    campos: list[dict[str, object]] = []
    for r in raw.to_dict("records"):
        pid = r["ID_PEDIDO"]
        texto = _apply(log, pid, "TEXTO_SOLICITACAO", r["TEXTO_SOLICITACAO"],
                       normalize_text(r["TEXTO_SOLICITACAO"]))
        pairs = parse_attachment(r["TIPO_ANEXO"], r["CONTEUDO_ANEXO"])
        if r["TIPO_ANEXO"] and not pairs:
            log.flag(pid, "ANEXO_NAO_INTERPRETADO", SEV_MEDIA, f"anexo '{r['TIPO_ANEXO']}' sem campos")
        for ordem, (chave, valor) in enumerate(pairs, 1):
            campos.append(
                {
                    "id_pedido": pid,
                    "ordem": ordem,
                    "chave_original": chave,
                    "chave": normalize_text(chave)[0],
                    "valor_original": valor,
                    "valor": normalize_text(valor)[0],
                }
            )
        pedidos.append(
            {
                "id_pedido": pid,
                "texto": texto,
                "texto_busca": search_text(r["TEXTO_SOLICITACAO"] or ""),
                "tipo_anexo": r["TIPO_ANEXO"],
                "qtd_campos_anexo": len(pairs),
            }
        )
    logger.info("Transformed %d requests (%d attachment fields)", len(pedidos), len(campos))
    return pd.DataFrame(pedidos), pd.DataFrame(campos), log


def transform(materiais: pd.DataFrame, pedidos: pd.DataFrame, pdm: Pdm) -> Transformed:
    """Run every transform step.

    Args:
        materiais: Raw materials base.
        pedidos: Raw requests.
        pdm: PDM lookups.

    Returns:
        All transformed tables.
    """
    material, mlog = transform_materials(materiais, pdm)
    pedido, anexo, plog = transform_requests(pedidos)
    return Transformed(
        material=material,
        pedido=pedido,
        pedido_anexo_campo=anexo,
        transformacao=pd.DataFrame(mlog.transformacoes + plog.transformacoes),
        flag=pd.DataFrame(mlog.flags + plog.flags),
    )
