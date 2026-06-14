"""Calculadora de PIS e COFINS (cumulativo e não-cumulativo)."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from src.calculators import ResultadoCalculo, arred
from src.fiscal.constants import (
    ALIQ_COFINS_LUCRO_PRESUMIDO,
    ALIQ_COFINS_LUCRO_REAL,
    ALIQ_PIS_LUCRO_PRESUMIDO,
    ALIQ_PIS_LUCRO_REAL,
)
from src.fiscal.entities import RegimeTributario


@dataclass
class ReceitaBruta:
    descricao: str
    valor: Decimal
    cst_pis: str = "01"
    cst_cofins: str = "01"
    aliq_pis_especifica: Optional[Decimal] = None
    aliq_cofins_especifica: Optional[Decimal] = None


@dataclass
class CreditoPisCofins:
    descricao: str
    base_calculo: Decimal
    aliquota_pis: Decimal
    aliquota_cofins: Decimal
    cst_pis: str = "50"
    cst_cofins: str = "50"

    @property
    def valor_pis(self) -> Decimal:
        return arred(self.base_calculo * self.aliquota_pis / 100)

    @property
    def valor_cofins(self) -> Decimal:
        return arred(self.base_calculo * self.aliquota_cofins / 100)


@dataclass
class ResultadoPisCofins:
    # PIS
    base_pis: Decimal = Decimal("0")
    aliq_pis: Decimal = Decimal("0")
    valor_pis_debito: Decimal = Decimal("0")
    creditos_pis: Decimal = Decimal("0")
    pis_a_recolher: Decimal = Decimal("0")
    # COFINS
    base_cofins: Decimal = Decimal("0")
    aliq_cofins: Decimal = Decimal("0")
    valor_cofins_debito: Decimal = Decimal("0")
    creditos_cofins: Decimal = Decimal("0")
    cofins_a_recolher: Decimal = Decimal("0")
    # Regime
    regime: str = ""
    detalhes: dict = field(default_factory=dict)


def calcular_pis_cofins(
    receitas: list[ReceitaBruta],
    regime: RegimeTributario,
    creditos: list[CreditoPisCofins] | None = None,
    saldo_anterior_pis: Decimal = Decimal("0"),
    saldo_anterior_cofins: Decimal = Decimal("0"),
) -> ResultadoPisCofins:
    creditos = creditos or []
    r = ResultadoPisCofins()

    is_nao_cumulativo = regime == RegimeTributario.LUCRO_REAL
    aliq_pis = ALIQ_PIS_LUCRO_REAL if is_nao_cumulativo else ALIQ_PIS_LUCRO_PRESUMIDO
    aliq_cofins = ALIQ_COFINS_LUCRO_REAL if is_nao_cumulativo else ALIQ_COFINS_LUCRO_PRESUMIDO

    r.regime = "Não-Cumulativo" if is_nao_cumulativo else "Cumulativo"
    r.aliq_pis = aliq_pis
    r.aliq_cofins = aliq_cofins

    # Calcular débitos por receita
    pis_debito_total = Decimal("0")
    cofins_debito_total = Decimal("0")
    base_tributavel_pis = Decimal("0")
    base_tributavel_cofins = Decimal("0")

    detalhes_receitas = []
    for rec in receitas:
        # CSTs que geram débito: 01, 02, 03, 04, 05
        if rec.cst_pis in {"01", "02", "03", "04", "05"}:
            ap = rec.aliq_pis_especifica if rec.aliq_pis_especifica is not None else aliq_pis
            vp = arred(rec.valor * ap / 100)
            pis_debito_total += vp
            base_tributavel_pis += rec.valor
        else:
            vp = Decimal("0")

        if rec.cst_cofins in {"01", "02", "03", "04", "05"}:
            ac = rec.aliq_cofins_especifica if rec.aliq_cofins_especifica is not None else aliq_cofins
            vc = arred(rec.valor * ac / 100)
            cofins_debito_total += vc
            base_tributavel_cofins += rec.valor
        else:
            vc = Decimal("0")

        detalhes_receitas.append({
            "descricao": rec.descricao,
            "valor": rec.valor,
            "cst_pis": rec.cst_pis,
            "cst_cofins": rec.cst_cofins,
            "valor_pis": vp,
            "valor_cofins": vc,
        })

    r.base_pis = arred(base_tributavel_pis)
    r.base_cofins = arred(base_tributavel_cofins)
    r.valor_pis_debito = arred(pis_debito_total)
    r.valor_cofins_debito = arred(cofins_debito_total)

    # Créditos (apenas regime não-cumulativo)
    creditos_pis = Decimal("0")
    creditos_cofins = Decimal("0")
    if is_nao_cumulativo:
        for cred in creditos:
            creditos_pis += cred.valor_pis
            creditos_cofins += cred.valor_cofins

    creditos_pis = arred(creditos_pis + saldo_anterior_pis)
    creditos_cofins = arred(creditos_cofins + saldo_anterior_cofins)

    r.creditos_pis = creditos_pis
    r.creditos_cofins = creditos_cofins
    r.pis_a_recolher = max(Decimal("0"), arred(r.valor_pis_debito - creditos_pis))
    r.cofins_a_recolher = max(Decimal("0"), arred(r.valor_cofins_debito - creditos_cofins))

    r.detalhes = {
        "receitas": detalhes_receitas,
        "saldo_credor_pis": max(Decimal("0"), arred(creditos_pis - r.valor_pis_debito)),
        "saldo_credor_cofins": max(Decimal("0"), arred(creditos_cofins - r.valor_cofins_debito)),
    }

    return r


def calcular_pis_cofins_retencao(
    valor_servico: Decimal,
    aliq_pis: Decimal = Decimal("0.65"),
    aliq_cofins: Decimal = Decimal("3.00"),
    aliq_csll: Decimal = Decimal("1.00"),
    aliq_ir: Decimal = Decimal("1.50"),
) -> dict[str, Decimal]:
    """Retenção de PIS/COFINS/CSLL/IR na fonte para serviços (IN SRF 459/2004)."""
    MIN_RETENCAO = Decimal("10.00")

    valor_pis = arred(valor_servico * aliq_pis / 100)
    valor_cofins = arred(valor_servico * aliq_cofins / 100)
    valor_csll = arred(valor_servico * aliq_csll / 100)
    valor_ir = arred(valor_servico * aliq_ir / 100)
    total = arred(valor_pis + valor_cofins + valor_csll + valor_ir)

    if total < MIN_RETENCAO:
        return {
            "valor_pis": Decimal("0"),
            "valor_cofins": Decimal("0"),
            "valor_csll": Decimal("0"),
            "valor_ir": Decimal("0"),
            "total_retido": Decimal("0"),
            "observacao": f"Retenção dispensada: total R$ {total} < R$ {MIN_RETENCAO}",
        }

    return {
        "valor_pis": valor_pis,
        "valor_cofins": valor_cofins,
        "valor_csll": valor_csll,
        "valor_ir": valor_ir,
        "total_retido": total,
        "observacao": "",
    }
