
from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Optional

import httpx


class ResultadoTransmissao:
    def __init__(
        self,
        sucesso: bool,
        protocolo: str = "",
        mensagem: str = "",
        codigo_retorno: str = "",
        xml_resposta: str = "",
    ):
        self.sucesso = sucesso
        self.protocolo = protocolo
        self.mensagem = mensagem
        self.codigo_retorno = codigo_retorno
        self.xml_resposta = xml_resposta
        self.timestamp = datetime.now()

    def __repr__(self) -> str:
        status = "OK" if self.sucesso else "ERRO"
        return f"ResultadoTransmissao({status}, protocolo={self.protocolo}, msg={self.mensagem})"


class ValidadorArquivoSPED:
    """Validação básica de arquivo SPED antes da transmissão."""

    REGISTROS_OBRIGATORIOS_EFD = {"0000", "0001", "0990", "9001", "9990", "9999"}
    REGISTROS_OBRIGATORIOS_ECD = {"0000", "0001", "I001", "I990", "9001", "9999"}

    @staticmethod
    def _extrair_registros(conteudo: str) -> set[str]:
        registros = set()
        for linha in conteudo.splitlines():
            partes = linha.strip("|").split("|")
            if partes:
                registros.add(partes[0])
        return registros

    def validar_efd(self, caminho: Path) -> list[str]:
        erros = []
        if not caminho.exists():
            return [f"Arquivo não encontrado: {caminho}"]
        conteudo = caminho.read_text(encoding="utf-8")
        encontrados = self._extrair_registros(conteudo)
        for reg in self.REGISTROS_OBRIGATORIOS_EFD:
            if reg not in encontrados:
                erros.append(f"Registro obrigatório ausente: {reg}")
        linhas = conteudo.splitlines()
        if not linhas:
            erros.append("Arquivo vazio")
            return erros
        # Verifica total de linhas no 9999
        for linha in reversed(linhas):
            if linha.startswith("|9999|"):
                partes = linha.strip("|").split("|")
                if len(partes) >= 2:
                    try:
                        qt_declarada = int(partes[1])
                        qt_real = len(linhas)
                        if abs(qt_declarada - qt_real) > 5:
                            erros.append(
                                f"Total de linhas divergente: declarado={qt_declarada}, real={qt_real}"
                            )
                    except ValueError:
                        erros.append("Registro 9999 com total de linhas inválido")
                break
        return erros

    def validar_ecd(self, caminho: Path) -> list[str]:
        erros = []
        if not caminho.exists():
            return [f"Arquivo não encontrado: {caminho}"]
        conteudo = caminho.read_text(encoding="utf-8")
        encontrados = self._extrair_registros(conteudo)
        for reg in self.REGISTROS_OBRIGATORIOS_ECD:
            if reg not in encontrados:
                erros.append(f"Registro obrigatório ausente: {reg}")
        return erros

    def calcular_hash(self, caminho: Path) -> str:
        conteudo = caminho.read_bytes()
        return hashlib.md5(conteudo).hexdigest()


class TransmissorSPEDLocal:
    """
    Prepara arquivos SPED para transmissão.

    A transmissão efetiva dos arquivos EFD ICMS/IPI, EFD Contribuições e ECD
    é feita através do PGE (Programa Gerador de Escriturações) da Receita Federal,
    um aplicativo Java que deve ser instalado localmente. Esta classe prepara e
    valida os arquivos para uso com o PGE/SPED Validador.

    Para envio via web, utilize o portal e-CAC ou o SPED Transmissão.
    """

    def __init__(self, diretorio_saida: str | Path = "./output"):
        self.diretorio_saida = Path(diretorio_saida)
        self.validador = ValidadorArquivoSPED()

    def preparar_efd_icms_ipi(self, caminho_arquivo: Path) -> dict:
        erros = self.validador.validar_efd(caminho_arquivo)
        hash_md5 = self.validador.calcular_hash(caminho_arquivo)
        return {
            "arquivo": str(caminho_arquivo),
            "tipo": "EFD_ICMS_IPI",
            "valido": len(erros) == 0,
            "erros": erros,
            "hash_md5": hash_md5,
            "tamanho_bytes": caminho_arquivo.stat().st_size if caminho_arquivo.exists() else 0,
            "instrucoes": [
                "1. Abra o PGE (Programa Gerador de Escriturações) da Receita Federal",
                "2. Selecione 'EFD ICMS IPI'",
                "3. Clique em 'Importar Arquivo'",
                "4. Selecione este arquivo",
                "5. Valide e gere o arquivo assinado",
                "6. Transmita pelo portal SPED (https://www.sped.fazenda.gov.br)",
            ],
        }

    def preparar_efd_contribuicoes(self, caminho_arquivo: Path) -> dict:
        erros = self.validador.validar_efd(caminho_arquivo)
        hash_md5 = self.validador.calcular_hash(caminho_arquivo)
        return {
            "arquivo": str(caminho_arquivo),
            "tipo": "EFD_CONTRIBUICOES",
            "valido": len(erros) == 0,
            "erros": erros,
            "hash_md5": hash_md5,
            "instrucoes": [
                "1. Abra o PGE - EFD Contribuições",
                "2. Selecione 'Importar Arquivo'",
                "3. Selecione este arquivo TXT",
                "4. Valide internamente",
                "5. Transmita via portal SPED ou e-CAC",
            ],
        }

    def preparar_ecd(self, caminho_arquivo: Path) -> dict:
        erros = self.validador.validar_ecd(caminho_arquivo)
        hash_md5 = self.validador.calcular_hash(caminho_arquivo)
        return {
            "arquivo": str(caminho_arquivo),
            "tipo": "ECD",
            "valido": len(erros) == 0,
            "erros": erros,
            "hash_md5": hash_md5,
            "instrucoes": [
                "1. Abra o SPED Contábil (Programa Validador e Assinador - PVA)",
                "2. Selecione 'Importar'",
                "3. Selecione este arquivo",
                "4. Assine digitalmente com certificado A1 ou A3",
                "5. Transmita pelo portal SPED",
            ],
        }


class TransmissorNFe:
    """
    Transmissão de NF-e para a SEFAZ via webservice SOAP.

    Ambientes:
    - Homologação: testes (CNPJ série 00 para NF-e)
    - Produção: ambiente real
    """

    # URLs dos webservices SEFAZ por UF (ambiente produção)
    URLS_SEFAZ: dict[str, dict[str, str]] = {
        "SP": {
            "NFeAutorizacao": "https://nfe.fazenda.sp.gov.br/ws/nfeautorizacao4.asmx",
            "NFeRetAutorizacao": "https://nfe.fazenda.sp.gov.br/ws/nferetautorizacao4.asmx",
            "NFeConsultaProtocolo": "https://nfe.fazenda.sp.gov.br/ws/nfeconsultaprotocolo4.asmx",
            "NFeInutilizacao": "https://nfe.fazenda.sp.gov.br/ws/nfeinutilizacao4.asmx",
            "NFeRecepcaoEvento": "https://nfe.fazenda.sp.gov.br/ws/nferecepcaoevento4.asmx",
            "NFeStatusServico": "https://nfe.fazenda.sp.gov.br/ws/nfestatusservico4.asmx",
        },
        "SVRS": {  # SEFAZ Virtual RS (demais estados)
            "NFeAutorizacao": "https://nfe.svrs.rs.gov.br/ws/NfeAutorizacao/NFeAutorizacao4.asmx",
            "NFeRetAutorizacao": "https://nfe.svrs.rs.gov.br/ws/NfeRetAutorizacao/NFeRetAutorizacao4.asmx",
            "NFeConsultaProtocolo": "https://nfe.svrs.rs.gov.br/ws/NfeConsulta2/NfeConsulta2.asmx",
            "NFeStatusServico": "https://nfe.svrs.rs.gov.br/ws/NfeStatusServico/NfeStatusServico4.asmx",
            "NFeRecepcaoEvento": "https://nfe.svrs.rs.gov.br/ws/recepcaoEvento/recepcaoEvento4.asmx",
        },
        "SVAN": {  # SEFAZ Virtual AN (Ambiente Nacional)
            "NFeAutorizacao": "https://www.sefazvirtual.fazenda.gov.br/NFeAutorizacao4/NFeAutorizacao4.asmx",
            "NFeRetAutorizacao": "https://www.sefazvirtual.fazenda.gov.br/NFeRetAutorizacao4/NFeRetAutorizacao4.asmx",
            "NFeStatusServico": "https://www.sefazvirtual.fazenda.gov.br/NFeStatusServico4/NFeStatusServico4.asmx",
        },
    }

    URLS_HOMOLOGACAO: dict[str, str] = {
        "NFeAutorizacao": "https://homologacao.nfe.fazenda.sp.gov.br/ws/nfeautorizacao4.asmx",
        "NFeStatusServico": "https://homologacao.nfe.fazenda.sp.gov.br/ws/nfestatusservico4.asmx",
    }

    def __init__(
        self,
        uf: str = "SP",
        ambiente: str = "2",  # 1=Produção, 2=Homologação
        certificado_path: Optional[str] = None,
        certificado_senha: Optional[str] = None,
    ):
        self.uf = uf
        self.ambiente = ambiente
        self.certificado_path = certificado_path
        self.certificado_senha = certificado_senha

    def _soap_envelope(self, body_xml: str, acao: str) -> str:
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
    xmlns:xsd="http://www.w3.org/2001/XMLSchema"
    xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">
  <soap12:Header>
    <nfeCabecMsg xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/{acao}">
      <cUF>{self._cod_uf()}</cUF>
      <versaoDados>4.00</versaoDados>
    </nfeCabecMsg>
  </soap12:Header>
  <soap12:Body>
    <nfeDadosMsg xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/{acao}">
      {body_xml}
    </nfeDadosMsg>
  </soap12:Body>
</soap12:Envelope>"""

    def _cod_uf(self) -> str:
        ufs = {
            "AC": "12", "AL": "27", "AP": "16", "AM": "13", "BA": "29",
            "CE": "23", "DF": "53", "ES": "32", "GO": "52", "MA": "21",
            "MT": "51", "MS": "50", "MG": "31", "PA": "15", "PB": "25",
            "PR": "41", "PE": "26", "PI": "22", "RJ": "33", "RN": "24",
            "RS": "43", "RO": "11", "RR": "14", "SC": "42", "SP": "35",
            "SE": "28", "TO": "17",
        }
        return ufs.get(self.uf, "35")

    def verificar_status_servico(self) -> ResultadoTransmissao:
        urls = self.URLS_SEFAZ.get(self.uf, self.URLS_SEFAZ["SVRS"])
        url = urls.get("NFeStatusServico", "")

        xml_status = f"""<consStatServ xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <tpAmb>{self.ambiente}</tpAmb>
  <cUF>{self._cod_uf()}</cUF>
  <xServ>STATUS</xServ>
</consStatServ>"""

        envelope = self._soap_envelope(xml_status, "NFeStatusServico4")

        try:
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(
                    url,
                    content=envelope.encode("utf-8"),
                    headers={
                        "Content-Type": 'application/soap+xml; charset=utf-8; action="http://www.portalfiscal.inf.br/nfe/wsdl/NFeStatusServico4/nfeStatusServicoNF"',
                    },
                )
            xml_resp = resp.text
            # Parsear resposta
            root = ET.fromstring(xml_resp)
            ns = {"nfe": "http://www.portalfiscal.inf.br/nfe"}
            cStat = root.find(".//nfe:cStat", ns)
            xMotivo = root.find(".//nfe:xMotivo", ns)
            dhRecbto = root.find(".//nfe:dhRecbto", ns)

            cod = cStat.text if cStat is not None else ""
            msg = xMotivo.text if xMotivo is not None else ""
            sucesso = cod == "107"

            return ResultadoTransmissao(
                sucesso=sucesso,
                codigo_retorno=cod,
                mensagem=msg,
                xml_resposta=xml_resp,
            )
        except Exception as e:
            return ResultadoTransmissao(
                sucesso=False,
                mensagem=f"Erro na conexão com SEFAZ: {e}",
            )

    def autorizar_nfe(self, xml_nfe_assinado: str) -> ResultadoTransmissao:
        """
        Envia NF-e assinada digitalmente para autorização na SEFAZ.
        O xml_nfe_assinado deve estar assinado com certificado digital válido.
        """
        lote_xml = f"""<enviNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <idLote>1</idLote>
  <indSinc>1</indSinc>
  {xml_nfe_assinado}
</enviNFe>"""

        urls = self.URLS_SEFAZ.get(self.uf, self.URLS_SEFAZ["SVRS"])
        url = urls.get("NFeAutorizacao", "")

        try:
            with httpx.Client(timeout=60.0) as client:
                resp = client.post(
                    url,
                    content=self._soap_envelope(lote_xml, "NFeAutorizacao4").encode("utf-8"),
                    headers={"Content-Type": "application/soap+xml; charset=utf-8"},
                )
            xml_resp = resp.text
            root = ET.fromstring(xml_resp)
            ns = {"nfe": "http://www.portalfiscal.inf.br/nfe"}
            cStat = root.find(".//nfe:cStat", ns)
            xMotivo = root.find(".//nfe:xMotivo", ns)
            nProt = root.find(".//nfe:nProt", ns)

            cod = cStat.text if cStat is not None else ""
            msg = xMotivo.text if xMotivo is not None else ""
            prot = nProt.text if nProt is not None else ""
            sucesso = cod in {"100", "150"}

            return ResultadoTransmissao(
                sucesso=sucesso,
                protocolo=prot,
                codigo_retorno=cod,
                mensagem=msg,
                xml_resposta=xml_resp,
            )
        except Exception as e:
            return ResultadoTransmissao(
                sucesso=False,
                mensagem=f"Erro ao autorizar NF-e: {e}",
            )

    def cancelar_nfe(
        self,
        chave_acesso: str,
        protocolo_autorizacao: str,
        justificativa: str,
    ) -> ResultadoTransmissao:
        if len(justificativa) < 15:
            return ResultadoTransmissao(
                sucesso=False,
                mensagem="Justificativa deve ter no mínimo 15 caracteres",
            )

        agora = datetime.now().strftime("%Y-%m-%dT%H:%M:%S-03:00")
        xml_evento = f"""<envEvento xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.00">
  <idLote>1</idLote>
  <evento versao="1.00">
    <infEvento Id="ID110111{chave_acesso}01">
      <cOrgao>{self._cod_uf()}</cOrgao>
      <tpAmb>{self.ambiente}</tpAmb>
      <CNPJ>{chave_acesso[6:20]}</CNPJ>
      <chNFe>{chave_acesso}</chNFe>
      <dhEvento>{agora}</dhEvento>
      <tpEvento>110111</tpEvento>
      <nSeqEvento>1</nSeqEvento>
      <verEvento>1.00</verEvento>
      <detEvento versao="1.00">
        <descEvento>Cancelamento</descEvento>
        <nProt>{protocolo_autorizacao}</nProt>
        <xJust>{justificativa}</xJust>
      </detEvento>
    </infEvento>
  </evento>
</envEvento>"""

        urls = self.URLS_SEFAZ.get(self.uf, self.URLS_SEFAZ["SVRS"])
        url = urls.get("NFeRecepcaoEvento", "")

        try:
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(
                    url,
                    content=self._soap_envelope(xml_evento, "NFeRecepcaoEvento4").encode("utf-8"),
                    headers={"Content-Type": "application/soap+xml; charset=utf-8"},
                )
            return ResultadoTransmissao(
                sucesso=resp.status_code == 200,
                mensagem=f"HTTP {resp.status_code}",
                xml_resposta=resp.text,
            )
        except Exception as e:
            return ResultadoTransmissao(sucesso=False, mensagem=str(e))
