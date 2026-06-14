"""CLI do Sistema LLM de Gestão de Obrigações Fiscais Brasileiras (SPED)."""
from __future__ import annotations

import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

app = typer.Typer(
    name="sped-fiscal",
    help="Sistema LLM para gestão de obrigações fiscais brasileiras (SPED)",
    add_completion=False,
)
console = Console()


def _criar_agente(saida: str = "./output"):
    from src.agent.fiscal_agent import AgenteFiscal
    return AgenteFiscal(diretorio_saida=saida)


# ---------------------------------------------------------------------------
# Comandos de cálculo de tributos
# ---------------------------------------------------------------------------

@app.command("calcular-icms")
def calcular_icms(
    valor: float = typer.Option(..., help="Valor da mercadoria (R$)"),
    aliquota: float = typer.Option(18.0, help="Alíquota ICMS (%)"),
    uf_origem: str = typer.Option("SP", help="UF de origem"),
    uf_destino: str = typer.Option("SP", help="UF de destino"),
    frete: float = typer.Option(0.0, help="Frete (R$)"),
    reducao_base: float = typer.Option(0.0, help="Redução de base de cálculo (%)"),
    cst: str = typer.Option("000", help="CST ICMS"),
    difal: bool = typer.Option(False, help="Calcular DIFAL (operação interestadual)"),
    consumidor_final: bool = typer.Option(False, help="Destinatário é consumidor final"),
):
    """Calcula o ICMS de uma operação fiscal."""
    agente = _criar_agente()
    resultado = agente.ferramentas.calcular_icms({
        "valor_mercadoria": valor,
        "aliquota": aliquota,
        "uf_origem": uf_origem,
        "uf_destino": uf_destino,
        "frete": frete,
        "reducao_base": reducao_base,
        "cst": cst,
        "calcular_difal": difal,
        "consumidor_final": consumidor_final,
    })

    tabela = Table(title="Cálculo de ICMS", show_header=True, header_style="bold green")
    tabela.add_column("Campo", style="cyan")
    tabela.add_column("Valor", justify="right", style="yellow")

    tabela.add_row("Base de cálculo", f"R$ {resultado['base_calculo']:,.2f}")
    tabela.add_row("Alíquota", f"{resultado['aliquota']:.2f}%")
    tabela.add_row("ICMS próprio", f"R$ {resultado['valor_icms']:,.2f}")
    if resultado["valor_icms_st"] > 0:
        tabela.add_row("ICMS-ST", f"R$ {resultado['valor_icms_st']:,.2f}")
    if resultado["valor_fcp"] > 0:
        tabela.add_row("FCP", f"R$ {resultado['valor_fcp']:,.2f}")
    if resultado["valor_difal"] > 0:
        tabela.add_row("DIFAL", f"R$ {resultado['valor_difal']:,.2f}")
    tabela.add_row("TOTAL ICMS", f"R$ {resultado['valor_total_icms']:,.2f}", end_section=True)

    console.print(tabela)


@app.command("calcular-pis-cofins")
def calcular_pis_cofins(
    valor: float = typer.Option(..., help="Valor da receita bruta (R$)"),
    regime: str = typer.Option("lucro_presumido", help="Regime: lucro_real ou lucro_presumido"),
):
    """Calcula PIS e COFINS sobre a receita bruta."""
    agente = _criar_agente()
    resultado = agente.ferramentas.calcular_pis_cofins({
        "valor": valor,
        "regime": regime,
    })

    tabela = Table(title=f"PIS/COFINS — {resultado['regime']}", header_style="bold blue")
    tabela.add_column("Tributo", style="cyan")
    tabela.add_column("Base", justify="right")
    tabela.add_column("Alíquota", justify="right")
    tabela.add_column("Débito", justify="right")
    tabela.add_column("Créditos", justify="right")
    tabela.add_column("A Recolher", justify="right", style="bold red")

    tabela.add_row(
        "PIS",
        f"R$ {resultado['base_pis']:,.2f}",
        f"{resultado['aliquota_pis']:.2f}%",
        f"R$ {resultado['valor_pis']:,.2f}",
        f"R$ {resultado['creditos_pis']:,.2f}",
        f"R$ {resultado['pis_a_recolher']:,.2f}",
    )
    tabela.add_row(
        "COFINS",
        f"R$ {resultado['base_cofins']:,.2f}",
        f"{resultado['aliquota_cofins']:.2f}%",
        f"R$ {resultado['valor_cofins']:,.2f}",
        f"R$ {resultado['creditos_cofins']:,.2f}",
        f"R$ {resultado['cofins_a_recolher']:,.2f}",
    )
    console.print(tabela)


@app.command("calcular-irpj-csll")
def calcular_irpj_csll(
    valor: float = typer.Option(..., help="Lucro (Lucro Real) ou Receita Bruta (Lucro Presumido) em R$"),
    regime: str = typer.Option("lucro_presumido", help="Regime: lucro_real ou lucro_presumido"),
    atividade: str = typer.Option("venda_mercadorias", help="Atividade para Lucro Presumido"),
):
    """Calcula IRPJ e CSLL."""
    agente = _criar_agente()
    resultado = agente.ferramentas.calcular_irpj_csll({
        "valor": valor,
        "regime": regime,
        "atividade": atividade,
    })

    tabela = Table(title=f"IRPJ/CSLL — {regime.replace('_', ' ').title()}", header_style="bold magenta")
    tabela.add_column("Tributo", style="cyan")
    tabela.add_column("Base", justify="right")
    tabela.add_column("Valor", justify="right")
    tabela.add_column("A Recolher", justify="right", style="bold red")

    tabela.add_row(
        "IRPJ (15%)",
        f"R$ {resultado['base_irpj']:,.2f}",
        f"R$ {resultado['valor_irpj_base']:,.2f}",
        "",
    )
    if resultado["valor_irpj_adicional"] > 0:
        tabela.add_row("IRPJ adicional (10%)", "", f"R$ {resultado['valor_irpj_adicional']:,.2f}", "")
    tabela.add_row("IRPJ TOTAL", "", f"R$ {resultado['irpj_total']:,.2f}", f"R$ {resultado['irpj_a_recolher']:,.2f}")
    tabela.add_row(
        f"CSLL ({resultado['aliquota_csll']:.0f}%)",
        f"R$ {resultado['base_csll']:,.2f}",
        f"R$ {resultado['csll_total']:,.2f}",
        f"R$ {resultado['csll_a_recolher']:,.2f}",
    )
    tabela.add_row(
        "TOTAL GERAL", "", "", f"R$ {resultado['total_impostos']:,.2f}", end_section=True
    )
    console.print(tabela)


@app.command("calcular-iss")
def calcular_iss(
    valor: float = typer.Option(..., help="Valor do serviço (R$)"),
    codigo: str = typer.Option("17", help="Código do serviço (LC 116/2003)"),
    aliquota: Optional[float] = typer.Option(None, help="Alíquota municipal específica (%)"),
    retencao: bool = typer.Option(False, help="ISS retido na fonte pelo tomador"),
):
    """Calcula o ISS de um serviço."""
    agente = _criar_agente()
    params = {"valor_servico": valor, "codigo_servico": codigo, "retencao_fonte": retencao}
    if aliquota is not None:
        params["aliquota"] = aliquota
    resultado = agente.ferramentas.calcular_iss(params)

    tabela = Table(title="Cálculo de ISS", header_style="bold cyan")
    tabela.add_column("Campo", style="cyan")
    tabela.add_column("Valor", justify="right", style="yellow")

    tabela.add_row("Base de cálculo", f"R$ {resultado['base_calculo']:,.2f}")
    tabela.add_row("Alíquota", f"{resultado['aliquota']:.2f}%")
    tabela.add_row("Valor ISS", f"R$ {resultado['valor_iss']:,.2f}")
    tabela.add_row("Retenção na fonte", "SIM" if resultado["retencao_na_fonte"] else "NÃO")
    console.print(tabela)


# ---------------------------------------------------------------------------
# Comandos de geração SPED
# ---------------------------------------------------------------------------

def _criar_periodo_demo() -> object:
    """Cria um período de apuração de demonstração."""
    from src.fiscal.entities import (
        Contato,
        Empresa,
        Endereco,
        ItemNotaFiscal,
        NotaFiscal,
        PeriodoApuracao,
        Produto,
        RegimeTributario,
        TipoEmpresa,
        UF,
    )

    endereco = Endereco(
        logradouro="Avenida Paulista",
        numero="1000",
        bairro="Bela Vista",
        municipio="São Paulo",
        uf=UF.SP,
        cep="01310100",
        cod_municipio="3550308",
    )

    empresa = Empresa(
        cnpj="11222333000181",
        razao_social="EMPRESA DEMO LTDA",
        nome_fantasia="DEMO",
        ie="111111111111",
        regime_tributario=RegimeTributario.LUCRO_PRESUMIDO,
        tipo_empresa=TipoEmpresa.COMERCIO,
        endereco=endereco,
        contato=Contato(telefone="1133334444", email="fiscal@demo.com.br"),
    )

    cliente = Empresa(
        cnpj="22333444000181",
        razao_social="CLIENTE TESTE SA",
        regime_tributario=RegimeTributario.LUCRO_PRESUMIDO,
        tipo_empresa=TipoEmpresa.COMERCIO,
        endereco=Endereco(
            logradouro="Rua das Flores",
            numero="50",
            bairro="Centro",
            municipio="Campinas",
            uf=UF.SP,
            cep="13010050",
            cod_municipio="3509502",
        ),
    )

    produto = Produto(
        codigo="PROD001",
        descricao="PRODUTO EXEMPLO",
        ncm="84713012",
        unidade="UN",
        aliq_icms=Decimal("18"),
        aliq_ipi=Decimal("5"),
        cst_icms="000",
        cst_ipi="50",
        cst_pis="01",
        cst_cofins="01",
    )

    item = ItemNotaFiscal(
        numero_item=1,
        produto=produto,
        cfop="5102",
        quantidade=Decimal("10"),
        valor_unitario=Decimal("150.00"),
    )

    nf = NotaFiscal(
        numero="000001",
        serie="001",
        data_emissao=date(2024, 1, 15),
        data_saida_entrada=date(2024, 1, 15),
        emitente=empresa,
        destinatario=cliente,
        natureza_operacao="VENDA DE MERCADORIA",
        itens=[item],
        chave_acesso="35240111222333000181550010000000011000000015",
    )

    return PeriodoApuracao(
        data_inicio=date(2024, 1, 1),
        data_fim=date(2024, 1, 31),
        empresa=empresa,
        notas_saida=[nf],
    )


@app.command("gerar-efd-icms-ipi")
def gerar_efd_icms_ipi(
    saida: str = typer.Option("./output", help="Diretório de saída"),
    demo: bool = typer.Option(True, help="Usar dados de demonstração"),
):
    """Gera o arquivo EFD ICMS/IPI para transmissão ao SPED."""
    agente = _criar_agente(saida)
    periodo = _criar_periodo_demo() if demo else None

    if periodo is None:
        console.print("[red]Forneça dados reais ou use --demo[/red]")
        raise typer.Exit(1)

    with console.status("[bold green]Gerando EFD ICMS/IPI..."):
        resultado = agente.ferramentas.gerar_efd_icms_ipi(periodo)

    _exibir_resultado_sped(resultado)


@app.command("gerar-efd-contribuicoes")
def gerar_efd_contribuicoes(
    saida: str = typer.Option("./output", help="Diretório de saída"),
):
    """Gera o arquivo EFD Contribuições (PIS/COFINS) para transmissão ao SPED."""
    agente = _criar_agente(saida)
    periodo = _criar_periodo_demo()

    with console.status("[bold blue]Gerando EFD Contribuições..."):
        resultado = agente.ferramentas.gerar_efd_contribuicoes(periodo)

    _exibir_resultado_sped(resultado)


@app.command("gerar-ecd")
def gerar_ecd(
    saida: str = typer.Option("./output", help="Diretório de saída"),
):
    """Gera o arquivo ECD (Escrituração Contábil Digital) para transmissão ao SPED."""
    agente = _criar_agente(saida)
    periodo = _criar_periodo_demo()

    with console.status("[bold yellow]Gerando ECD..."):
        resultado = agente.ferramentas.gerar_ecd(periodo)

    _exibir_resultado_sped(resultado)


@app.command("gerar-todas")
def gerar_todas(
    saida: str = typer.Option("./output", help="Diretório de saída"),
):
    """Gera todos os arquivos SPED obrigatórios para o período."""
    agente = _criar_agente(saida)
    periodo = _criar_periodo_demo()

    console.print(Panel("[bold]Processando todas as obrigações fiscais do período[/bold]"))

    with console.status("[bold green]Processando..."):
        resultados = agente.processar_periodo(periodo)

    for obrigacao, resultado in resultados.items():
        console.print(f"\n[bold cyan]{obrigacao}[/bold cyan]")
        _exibir_resultado_sped(resultado)


def _exibir_resultado_sped(resultado: dict) -> None:
    valido = resultado.get("valido", False)
    erros = resultado.get("erros", [])
    status = "[bold green]VÁLIDO[/bold green]" if valido else "[bold red]COM ERROS[/bold red]"

    console.print(f"Arquivo: {resultado.get('arquivo', 'N/A')}")
    console.print(f"Status: {status}")
    console.print(f"Hash MD5: {resultado.get('hash_md5', 'N/A')}")
    tamanho = resultado.get("tamanho_bytes", 0)
    console.print(f"Tamanho: {tamanho:,} bytes")

    if erros:
        console.print("[red]Erros encontrados:[/red]")
        for e in erros:
            console.print(f"  [red]✗ {e}[/red]")

    instrucoes = resultado.get("instrucoes", [])
    if instrucoes:
        console.print("\n[bold]Instruções para transmissão:[/bold]")
        for inst in instrucoes:
            console.print(f"  {inst}")


# ---------------------------------------------------------------------------
# Comando de calendário fiscal
# ---------------------------------------------------------------------------

@app.command("calendario")
def calendario(
    obrigacao: Optional[str] = typer.Argument(None, help="Obrigação específica (ex: EFD_ICMS_IPI)"),
):
    """Exibe o calendário de obrigações fiscais e prazos de entrega."""
    agente = _criar_agente()
    cal = agente.ferramentas.consultar_calendario(obrigacao)

    tabela = Table(title="Calendário de Obrigações Fiscais", header_style="bold green")
    tabela.add_column("Obrigação", style="cyan", no_wrap=True)
    tabela.add_column("Prazo / Periodicidade")

    for ob, prazos in cal.items():
        for prazo in prazos:
            tabela.add_row(ob, prazo)

    console.print(tabela)


# ---------------------------------------------------------------------------
# Comando de consulta ao agente
# ---------------------------------------------------------------------------

@app.command("consultar")
def consultar(
    query: str = typer.Argument(..., help="Pergunta sobre obrigações fiscais"),
    params_json: Optional[str] = typer.Option(None, "--params", help="Parâmetros JSON para cálculo"),
):
    """Consulta o agente LLM fiscal em linguagem natural."""
    agente = _criar_agente()
    params = json.loads(params_json) if params_json else None

    with console.status("[bold green]Consultando agente fiscal..."):
        resposta = agente.consultar(query, params)

    console.print(Panel(resposta.texto, title="[bold]Agente Fiscal LLM[/bold]", border_style="green"))

    if resposta.dados:
        console.print("\n[bold]Dados calculados:[/bold]")
        console.print(json.dumps(resposta.dados, indent=2, default=str, ensure_ascii=False))


# ---------------------------------------------------------------------------
# Comando de status SEFAZ
# ---------------------------------------------------------------------------

@app.command("status-sefaz")
def status_sefaz(
    uf: str = typer.Option("SP", help="UF para verificar"),
):
    """Verifica a disponibilidade dos serviços da SEFAZ."""
    agente = _criar_agente()
    with console.status(f"[bold]Verificando SEFAZ {uf}..."):
        resultado = agente.ferramentas.verificar_status_sefaz(uf)

    cor = "green" if resultado["sucesso"] else "red"
    console.print(Panel(
        f"[{cor}]UF: {resultado['uf']}[/{cor}]\n"
        f"Status: [{cor}]{resultado['mensagem']}[/{cor}]\n"
        f"Código: {resultado['codigo']}\n"
        f"Timestamp: {resultado['timestamp']}",
        title="Status SEFAZ",
    ))


# ---------------------------------------------------------------------------
# Comando interativo
# ---------------------------------------------------------------------------

@app.command("interativo")
def interativo(
    saida: str = typer.Option("./output", help="Diretório de saída para arquivos SPED"),
):
    """Inicia o modo interativo do agente fiscal LLM."""
    console.print(Panel(
        "[bold green]Sistema LLM de Obrigações Fiscais Brasileiras (SPED)[/bold green]\n"
        "Digite sua consulta fiscal ou 'sair' para encerrar.\n\n"
        "Exemplos:\n"
        "  - 'calcule o ICMS de R$10.000 com alíquota 18%'\n"
        "  - 'qual o prazo do EFD ICMS IPI?'\n"
        "  - 'calcule PIS e COFINS de R$50.000 no lucro presumido'\n"
        "  - 'gere a EFD ICMS IPI demo'",
        title="Agente Fiscal",
        border_style="green",
    ))

    agente = _criar_agente(saida)

    while True:
        try:
            query = console.input("[bold cyan]>> [/bold cyan]").strip()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Encerrando...[/yellow]")
            break

        if not query:
            continue
        if query.lower() in {"sair", "exit", "quit"}:
            break

        params = None
        if any(c.isdigit() for c in query):
            import re
            numeros = re.findall(r"\d+(?:[.,]\d+)?", query.replace(".", "").replace(",", "."))
            if numeros:
                valor = float(numeros[0].replace(",", "."))
                if "icms" in query.lower():
                    aliq = float(numeros[1]) if len(numeros) > 1 else 18.0
                    params = {"valor_mercadoria": valor, "aliquota": aliq}
                elif "pis" in query.lower() or "cofins" in query.lower():
                    params = {"valor": valor, "regime": "lucro_presumido"}
                elif "irpj" in query.lower() or "csll" in query.lower():
                    params = {"valor": valor, "regime": "lucro_presumido"}
                elif "iss" in query.lower():
                    params = {"valor_servico": valor}

        resposta = agente.consultar(query, params)
        console.print(Panel(resposta.texto, border_style="blue"))


if __name__ == "__main__":
    app()
