"""Agente Fiscal LLM — orquestra cálculos, geração SPED e transmissão."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from src.calculators.icms import ParametrosICMS, calcular_icms
from src.calculators.ipi import ParametrosIPI, calcular_ipi
from src.calculators.irpj_csll import (
    calcular_csll_lucro_presumido,
    calcular_csll_lucro_real,
    calcular_irpj_lucro_presumido,
    calcular_irpj_lucro_real,
)
from src.calculators.iss import ParametrosISS, calcular_iss
from src.calculators.pis_cofins import ReceitaBruta, calcular_pis_cofins
from src.fiscal.constants import CALENDARIO_OBRIGACOES
from src.fiscal.entities import PeriodoApuracao, RegimeTributario
from src.generators.ecd import GeradorECD
from src.generators.efd_contribuicoes import GeradorEFDContribuicoes
from src.generators.efd_icms_ipi import GeradorEFDICMSIPI
from src.models.fiscal_llm import (
    BancoEmbeddingsFiscais,
    ClassificadorIntencaoFiscal,
    TokenizadorFiscal,
    TransformerFiscal,
    criar_pipeline_fiscal,
)
from src.transmitters.receita_federal import (
    TransmissorNFe,
    TransmissorSPEDLocal,
    ValidadorArquivoSPED,
)


@dataclass
class RespostaAgente:
    texto: str
    dados: Optional[dict] = None
    arquivos_gerados: list[str] = None
    erros: list[str] = None

    def __post_init__(self):
        if self.arquivos_gerados is None:
            self.arquivos_gerados = []
        if self.erros is None:
            self.erros = []


class FerramentasFiscais:
    """Conjunto de ferramentas disponíveis para o agente fiscal."""

    def __init__(self, diretorio_saida: str = "./output"):
        self.diretorio_saida = Path(diretorio_saida)
        self.diretorio_saida.mkdir(parents=True, exist_ok=True)
        self.transmissor_sped = TransmissorSPEDLocal(diretorio_saida)
        self.validador = ValidadorArquivoSPED()

    def calcular_icms(self, params: dict) -> dict:
        p = ParametrosICMS(
            valor_mercadoria=Decimal(str(params.get("valor_mercadoria", 0))),
            aliquota=Decimal(str(params.get("aliquota", 18))),
            cst=params.get("cst", "000"),
            uf_origem=params.get("uf_origem", "SP"),
            uf_destino=params.get("uf_destino", "SP"),
            reducao_base=Decimal(str(params.get("reducao_base", 0))),
            frete=Decimal(str(params.get("frete", 0))),
            seguro=Decimal(str(params.get("seguro", 0))),
            outras_despesas=Decimal(str(params.get("outras_despesas", 0))),
            desconto=Decimal(str(params.get("desconto", 0))),
            calcular_difal=params.get("calcular_difal", False),
            consumidor_final=params.get("consumidor_final", False),
        )
        r = calcular_icms(p)
        return {
            "base_calculo": float(r.base_calculo),
            "aliquota": float(r.aliquota),
            "valor_icms": float(r.valor_icms),
            "valor_icms_st": float(r.valor_st),
            "valor_fcp": float(r.valor_fcp),
            "valor_difal": float(r.valor_difal_destino + r.valor_difal_origem),
            "valor_total_icms": float(r.valor_total_icms),
        }

    def calcular_ipi(self, params: dict) -> dict:
        p = ParametrosIPI(
            valor_produtos=Decimal(str(params.get("valor_produtos", 0))),
            aliquota=Decimal(str(params.get("aliquota", 5))),
            cst=params.get("cst", "50"),
            frete=Decimal(str(params.get("frete", 0))),
        )
        r = calcular_ipi(p)
        return {
            "base_calculo": float(r.base_calculo),
            "aliquota": float(r.aliquota),
            "valor_ipi": float(r.valor_tributo),
        }

    def calcular_pis_cofins(self, params: dict) -> dict:
        receitas = [
            ReceitaBruta(
                descricao=r.get("descricao", "Receita"),
                valor=Decimal(str(r.get("valor", 0))),
                cst_pis=r.get("cst_pis", "01"),
                cst_cofins=r.get("cst_cofins", "01"),
            )
            for r in params.get("receitas", [{"descricao": "Receita", "valor": params.get("valor", 0)}])
        ]
        regime_str = params.get("regime", "lucro_presumido")
        regime_map = {
            "lucro_real": RegimeTributario.LUCRO_REAL,
            "lucro_presumido": RegimeTributario.LUCRO_PRESUMIDO,
            "simples": RegimeTributario.SIMPLES_NACIONAL,
        }
        regime = regime_map.get(regime_str, RegimeTributario.LUCRO_PRESUMIDO)
        r = calcular_pis_cofins(receitas, regime)
        return {
            "regime": r.regime,
            "base_pis": float(r.base_pis),
            "aliquota_pis": float(r.aliq_pis),
            "valor_pis": float(r.valor_pis_debito),
            "creditos_pis": float(r.creditos_pis),
            "pis_a_recolher": float(r.pis_a_recolher),
            "base_cofins": float(r.base_cofins),
            "aliquota_cofins": float(r.aliq_cofins),
            "valor_cofins": float(r.valor_cofins_debito),
            "creditos_cofins": float(r.creditos_cofins),
            "cofins_a_recolher": float(r.cofins_a_recolher),
        }

    def calcular_irpj_csll(self, params: dict) -> dict:
        regime = params.get("regime", "lucro_presumido")
        valor = Decimal(str(params.get("valor", 0)))
        atividade = params.get("atividade", "venda_mercadorias")

        if regime == "lucro_real":
            irpj = calcular_irpj_lucro_real(lucro_antes_ir=valor)
            csll = calcular_csll_lucro_real(lucro_antes_csll=valor)
        else:
            irpj = calcular_irpj_lucro_presumido(receita_bruta=valor, atividade=atividade)
            csll = calcular_csll_lucro_presumido(receita_bruta=valor, atividade=(
                "comercio_industria" if atividade != "servicos_em_geral" else "servicos_em_geral"
            ))

        return {
            "regime": regime,
            "base_irpj": float(irpj.base_calculo),
            "valor_irpj_base": float(irpj.valor_base),
            "valor_irpj_adicional": float(irpj.valor_adicional),
            "irpj_total": float(irpj.valor_irpj_total),
            "irpj_a_recolher": float(irpj.irpj_a_recolher),
            "base_csll": float(csll.base_calculo),
            "aliquota_csll": float(csll.aliquota),
            "csll_total": float(csll.valor_csll),
            "csll_a_recolher": float(csll.csll_a_recolher),
            "total_impostos": float(irpj.irpj_a_recolher + csll.csll_a_recolher),
        }

    def calcular_iss(self, params: dict) -> dict:
        p = ParametrosISS(
            valor_servico=Decimal(str(params.get("valor_servico", 0))),
            codigo_servico=params.get("codigo_servico", "17"),
            aliquota_municipal=Decimal(str(params["aliquota"])) if "aliquota" in params else None,
            retencao_fonte=params.get("retencao_fonte", False),
        )
        r = calcular_iss(p)
        return {
            "base_calculo": float(r.base_calculo),
            "aliquota": float(r.aliquota),
            "valor_iss": float(r.valor_tributo),
            "retencao_na_fonte": p.retencao_fonte,
            "detalhes": r.detalhes,
        }

    def gerar_efd_icms_ipi(self, periodo: PeriodoApuracao) -> dict:
        gerador = GeradorEFDICMSIPI(periodo)
        caminho = gerador.gerar(self.diretorio_saida)
        resultado = self.transmissor_sped.preparar_efd_icms_ipi(caminho)
        return resultado

    def gerar_efd_contribuicoes(self, periodo: PeriodoApuracao) -> dict:
        gerador = GeradorEFDContribuicoes(periodo)
        caminho = gerador.gerar(self.diretorio_saida)
        resultado = self.transmissor_sped.preparar_efd_contribuicoes(caminho)
        return resultado

    def gerar_ecd(self, periodo: PeriodoApuracao) -> dict:
        gerador = GeradorECD(periodo)
        caminho = gerador.gerar(self.diretorio_saida)
        resultado = self.transmissor_sped.preparar_ecd(caminho)
        return resultado

    def consultar_calendario(self, obrigacao: Optional[str] = None) -> dict:
        if obrigacao:
            prazos = CALENDARIO_OBRIGACOES.get(obrigacao.upper(), [])
            return {obrigacao.upper(): prazos}
        return CALENDARIO_OBRIGACOES

    def verificar_status_sefaz(self, uf: str = "SP") -> dict:
        transmissor = TransmissorNFe(uf=uf, ambiente="2")
        resultado = transmissor.verificar_status_servico()
        return {
            "uf": uf,
            "sucesso": resultado.sucesso,
            "codigo": resultado.codigo_retorno,
            "mensagem": resultado.mensagem,
            "timestamp": resultado.timestamp.isoformat(),
        }


class AgenteFiscal:
    """
    Agente LLM fiscal que combina:
    - TransformerFiscal (PyTorch) para classificação de intenção e RAG
    - Ferramentas fiscais para cálculos e geração de arquivos SPED
    - Interface de consulta em linguagem natural
    """

    FERRAMENTAS_DISPONIVEIS = {
        "calcular_icms": "Calcula ICMS para uma operação fiscal",
        "calcular_ipi": "Calcula IPI para produtos industrializados",
        "calcular_pis_cofins": "Calcula PIS e COFINS sobre receitas",
        "calcular_irpj_csll": "Calcula IRPJ e CSLL (Lucro Real ou Presumido)",
        "calcular_iss": "Calcula ISS para serviços",
        "gerar_efd_icms_ipi": "Gera o arquivo EFD ICMS/IPI para transmissão ao SPED",
        "gerar_efd_contribuicoes": "Gera o arquivo EFD Contribuições (PIS/COFINS)",
        "gerar_ecd": "Gera o arquivo ECD (Escrituração Contábil Digital)",
        "consultar_calendario": "Consulta prazos de obrigações fiscais",
        "verificar_status_sefaz": "Verifica disponibilidade dos serviços SEFAZ",
    }

    def __init__(self, diretorio_saida: str = "./output", caminho_modelo: Optional[str] = None):
        self.ferramentas = FerramentasFiscais(diretorio_saida)
        self.modelo, self.tokenizador, self.banco_rag, self.classificador = criar_pipeline_fiscal(
            caminho_modelo=caminho_modelo
        )
        self._historico: list[dict] = []

    def _classificar_intencao(self, query: str) -> list[tuple[str, float]]:
        return self.classificador.classificar(query, top_k=3)

    def _buscar_contexto(self, query: str, top_k: int = 3) -> list[tuple[str, float]]:
        return self.banco_rag.buscar(query, top_k=top_k)

    def _determinar_ferramenta(self, intencoes: list[tuple[str, float]], query: str) -> Optional[str]:
        """Determina qual ferramenta usar baseado na intenção classificada."""
        query_lower = query.lower()
        mapa_palavras = {
            "calcular_icms": ["icms", "imposto mercadorias", "difal", "substituição tributária"],
            "calcular_ipi": ["ipi", "imposto produtos industrializados", "industrializado"],
            "calcular_pis_cofins": ["pis", "cofins", "contribuição", "não cumulativo", "cumulativo"],
            "calcular_irpj_csll": ["irpj", "csll", "lucro real", "lucro presumido", "imposto renda"],
            "calcular_iss": ["iss", "imposto serviços", "serviço"],
            "gerar_efd_icms_ipi": ["gerar efd", "efd icms", "escrituração fiscal", "sped icms"],
            "gerar_efd_contribuicoes": ["efd contribuições", "sped pis", "sped cofins", "contribuições"],
            "gerar_ecd": ["ecd", "escrituração contábil", "livro diário", "balanço"],
            "consultar_calendario": ["prazo", "calendário", "vencimento", "quando entregar", "data"],
            "verificar_status_sefaz": ["sefaz", "status", "disponível", "nfe online"],
        }

        for ferramenta, palavras in mapa_palavras.items():
            if any(p in query_lower for p in palavras):
                return ferramenta

        if intencoes:
            top_intencao = intencoes[0][0]
            if "calculo" in top_intencao:
                tributo = top_intencao.replace("calculo_", "")
                return f"calcular_{tributo}"
            mapa_intencao = {
                "EFD_ICMS_IPI": "gerar_efd_icms_ipi",
                "EFD_CONTRIBUICOES": "gerar_efd_contribuicoes",
                "ECD": "gerar_ecd",
            }
            return mapa_intencao.get(top_intencao)

        return None

    def _executar_ferramenta(self, ferramenta: str, params: dict) -> dict:
        metodo = getattr(self.ferramentas, ferramenta, None)
        if metodo is None:
            return {"erro": f"Ferramenta '{ferramenta}' não encontrada"}
        try:
            return metodo(params) if not isinstance(params, PeriodoApuracao) else metodo(params)
        except Exception as e:
            return {"erro": str(e)}

    def _formatar_resposta_calculo(self, ferramenta: str, resultado: dict) -> str:
        if "erro" in resultado:
            return f"Erro no cálculo: {resultado['erro']}"

        linhas = [f"=== Resultado: {ferramenta.replace('_', ' ').upper()} ==="]

        if ferramenta == "calcular_icms":
            linhas += [
                f"Base de cálculo: R$ {resultado['base_calculo']:,.2f}",
                f"Alíquota: {resultado['aliquota']:.2f}%",
                f"Valor ICMS próprio: R$ {resultado['valor_icms']:,.2f}",
                f"Valor ICMS-ST: R$ {resultado['valor_icms_st']:,.2f}",
                f"Valor FCP: R$ {resultado['valor_fcp']:,.2f}",
                f"DIFAL: R$ {resultado['valor_difal']:,.2f}",
                f"TOTAL ICMS: R$ {resultado['valor_total_icms']:,.2f}",
            ]
        elif ferramenta == "calcular_pis_cofins":
            linhas += [
                f"Regime: {resultado['regime']}",
                f"Base PIS: R$ {resultado['base_pis']:,.2f}  |  Alíquota: {resultado['aliquota_pis']:.2f}%",
                f"PIS débito: R$ {resultado['valor_pis']:,.2f}  |  Créditos: R$ {resultado['creditos_pis']:,.2f}",
                f"PIS A RECOLHER: R$ {resultado['pis_a_recolher']:,.2f}",
                f"Base COFINS: R$ {resultado['base_cofins']:,.2f}  |  Alíquota: {resultado['aliquota_cofins']:.2f}%",
                f"COFINS débito: R$ {resultado['valor_cofins']:,.2f}  |  Créditos: R$ {resultado['creditos_cofins']:,.2f}",
                f"COFINS A RECOLHER: R$ {resultado['cofins_a_recolher']:,.2f}",
            ]
        elif ferramenta == "calcular_irpj_csll":
            linhas += [
                f"Regime: {resultado['regime']}",
                f"Base IRPJ: R$ {resultado['base_irpj']:,.2f}",
                f"IRPJ (15%): R$ {resultado['valor_irpj_base']:,.2f}",
                f"IRPJ adicional (10%): R$ {resultado['valor_irpj_adicional']:,.2f}",
                f"IRPJ A RECOLHER: R$ {resultado['irpj_a_recolher']:,.2f}",
                f"Base CSLL: R$ {resultado['base_csll']:,.2f}  |  Alíquota: {resultado['aliquota_csll']:.0f}%",
                f"CSLL A RECOLHER: R$ {resultado['csll_a_recolher']:,.2f}",
                f"TOTAL TRIBUTOS: R$ {resultado['total_impostos']:,.2f}",
            ]
        elif ferramenta in ("gerar_efd_icms_ipi", "gerar_efd_contribuicoes", "gerar_ecd"):
            tipo = resultado.get("tipo", "SPED")
            valido = resultado.get("valido", False)
            erros = resultado.get("erros", [])
            hash_md5 = resultado.get("hash_md5", "")
            linhas += [
                f"Arquivo: {resultado.get('arquivo', '')}",
                f"Válido: {'SIM' if valido else 'NÃO'}",
                f"Hash MD5: {hash_md5}",
            ]
            if erros:
                linhas += [f"  ERRO: {e}" for e in erros]
            linhas += ["", "Instruções para transmissão:"]
            linhas += [f"  {inst}" for inst in resultado.get("instrucoes", [])]
        else:
            for k, v in resultado.items():
                if isinstance(v, float):
                    linhas.append(f"{k}: R$ {v:,.2f}")
                else:
                    linhas.append(f"{k}: {v}")

        return "\n".join(linhas)

    def consultar(self, query: str, params: Optional[dict] = None) -> RespostaAgente:
        """
        Processa uma consulta fiscal em linguagem natural.

        Args:
            query: Pergunta ou instrução em português
            params: Parâmetros adicionais para cálculos (opcional)

        Returns:
            RespostaAgente com texto, dados e arquivos gerados
        """
        # 1. Classificar intenção usando o modelo PyTorch
        intencoes = self._classificar_intencao(query)

        # 2. Buscar contexto relevante na base de conhecimento (RAG)
        contexto = self._buscar_contexto(query, top_k=2)

        # 3. Determinar ferramenta
        ferramenta = self._determinar_ferramenta(intencoes, query)

        # 4. Construir resposta
        partes_resposta = []

        if contexto:
            texto_contexto = contexto[0][0][:300]
            partes_resposta.append(f"Contexto fiscal relevante:\n{texto_contexto}\n")

        resultado_ferramenta = None
        if ferramenta and params is not None:
            resultado_ferramenta = self._executar_ferramenta(ferramenta, params)
            partes_resposta.append(self._formatar_resposta_calculo(ferramenta, resultado_ferramenta))

        if not partes_resposta:
            partes_resposta.append(
                "Posso ajudar com:\n"
                + "\n".join(f"  - {desc}" for desc in self.FERRAMENTAS_DISPONIVEIS.values())
            )

        self._historico.append({"query": query, "ferramenta": ferramenta, "params": params})

        return RespostaAgente(
            texto="\n".join(partes_resposta),
            dados=resultado_ferramenta,
            arquivos_gerados=[resultado_ferramenta.get("arquivo", "")] if resultado_ferramenta and "arquivo" in resultado_ferramenta else [],
        )

    def processar_periodo(
        self,
        periodo: PeriodoApuracao,
        obrigacoes: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """
        Processa automaticamente todas as obrigações fiscais de um período.

        Gera e valida os arquivos SPED conforme o regime tributário da empresa.
        """
        obrigacoes = obrigacoes or self._obrigacoes_por_regime(periodo.empresa.regime_tributario)
        resultados: dict[str, Any] = {}

        for obrigacao in obrigacoes:
            if obrigacao == "EFD_ICMS_IPI":
                resultados[obrigacao] = self.ferramentas.gerar_efd_icms_ipi(periodo)
            elif obrigacao == "EFD_CONTRIBUICOES":
                resultados[obrigacao] = self.ferramentas.gerar_efd_contribuicoes(periodo)
            elif obrigacao == "ECD":
                resultados[obrigacao] = self.ferramentas.gerar_ecd(periodo)

        return resultados

    @staticmethod
    def _obrigacoes_por_regime(regime: RegimeTributario) -> list[str]:
        if regime == RegimeTributario.LUCRO_REAL:
            return ["EFD_ICMS_IPI", "EFD_CONTRIBUICOES", "ECD"]
        elif regime == RegimeTributario.LUCRO_PRESUMIDO:
            return ["EFD_ICMS_IPI", "EFD_CONTRIBUICOES"]
        return []  # Simples Nacional tem obrigações próprias

    def resumo_obrigacoes(self, regime: RegimeTributario) -> str:
        obrigacoes = self._obrigacoes_por_regime(regime)
        linhas = [f"Obrigações para regime {regime.value}:"]
        for ob in obrigacoes:
            prazos = CALENDARIO_OBRIGACOES.get(ob, ["Consulte a legislação"])
            linhas.append(f"\n  {ob}:")
            for prazo in prazos:
                linhas.append(f"    - {prazo}")
        return "\n".join(linhas)
