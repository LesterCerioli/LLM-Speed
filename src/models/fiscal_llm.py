
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Optional

import torch
import torch.nn as nn
import torch.nn.functional as F


# ---------------------------------------------------------------------------
# Tokenizador simplificado (char-level) para texto fiscal em português
# ---------------------------------------------------------------------------

class TokenizadorFiscal:
    

    VOCAB_ESPECIAL = ["<PAD>", "<UNK>", "<BOS>", "<EOS>", "<SEP>", "<MASK>"]

    def __init__(self, vocab_size: int = 2048):
        self.vocab_size = vocab_size
        self._char2idx: dict[str, int] = {}
        self._idx2char: dict[int, str] = {}
        self._construir_vocab_base()

    def _construir_vocab_base(self) -> None:
        idx = 0
        for tok in self.VOCAB_ESPECIAL:
            self._char2idx[tok] = idx
            self._idx2char[idx] = tok
            idx += 1

        
        for c in range(32, 127):
            ch = chr(c)
            self._char2idx[ch] = idx
            self._idx2char[idx] = ch
            idx += 1

        
        for ch in "áéíóúâêîôûãõàèìòùäëïöüçñÁÉÍÓÚÂÊÎÔÛÃÕÀÈÌÒÙÄËÏÖÜÇÑ":
            if ch not in self._char2idx:
                self._char2idx[ch] = idx
                self._idx2char[idx] = ch
                idx += 1

        self.pad_id = self._char2idx["<PAD>"]
        self.unk_id = self._char2idx["<UNK>"]
        self.bos_id = self._char2idx["<BOS>"]
        self.eos_id = self._char2idx["<EOS>"]
        self.sep_id = self._char2idx["<SEP>"]
        self.mask_id = self._char2idx["<MASK>"]
        self._vocab_atual = idx

    def encode(self, texto: str, max_len: int = 512, add_special: bool = True) -> list[int]:
        ids = []
        if add_special:
            ids.append(self.bos_id)
        for ch in texto[:max_len - (2 if add_special else 0)]:
            ids.append(self._char2idx.get(ch, self.unk_id))
        if add_special:
            ids.append(self.eos_id)
        return ids

    def decode(self, ids: list[int]) -> str:
        chars = []
        especiais = {self.pad_id, self.bos_id, self.eos_id, self.sep_id}
        for i in ids:
            if i in especiais:
                continue
            chars.append(self._idx2char.get(i, "?"))
        return "".join(chars)

    def __len__(self) -> int:
        return self._vocab_atual


# ---------------------------------------------------------------------------
# Positional Encoding
# ---------------------------------------------------------------------------

class PositionalEncoding(nn.Module):
    def __init__(self, d_model: int, max_len: int = 1024, dropout: float = 0.1):
        super().__init__()
        self.dropout = nn.Dropout(p=dropout)
        pe = torch.zeros(max_len, d_model)
        pos = torch.arange(0, max_len, dtype=torch.float).unsqueeze(1)
        div = torch.exp(torch.arange(0, d_model, 2).float() * (-math.log(10000.0) / d_model))
        pe[:, 0::2] = torch.sin(pos * div)
        pe[:, 1::2] = torch.cos(pos * div)
        self.register_buffer("pe", pe.unsqueeze(0))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.pe[:, : x.size(1)]
        return self.dropout(x)


# ---------------------------------------------------------------------------
# Transformer Encoder para texto fiscal
# ---------------------------------------------------------------------------

class TransformerFiscal(nn.Module):
    """
    Transformer encoder compacto para análise de texto fiscal.
    Usado para: embeddings, classificação de obrigações, extração de entidades.
    """

    def __init__(
        self,
        vocab_size: int = 2048,
        d_model: int = 256,
        nhead: int = 8,
        num_layers: int = 4,
        dim_feedforward: int = 1024,
        dropout: float = 0.1,
        max_len: int = 1024,
        num_classes: int = 16,
    ):
        super().__init__()
        self.d_model = d_model
        self.embedding = nn.Embedding(vocab_size, d_model, padding_idx=0)
        self.pos_enc = PositionalEncoding(d_model, max_len, dropout)

        encoder_layer = nn.TransformerEncoderLayer(
            d_model=d_model,
            nhead=nhead,
            dim_feedforward=dim_feedforward,
            dropout=dropout,
            batch_first=True,
            norm_first=True,  # Pre-LN para estabilidade
        )
        self.encoder = nn.TransformerEncoder(encoder_layer, num_layers=num_layers)
        
        self.norm = nn.LayerNorm(d_model)
        
        self.classificador = nn.Sequential(
            nn.Linear(d_model, d_model // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(d_model // 2, num_classes),
        )

        
        self.extrator_valor = nn.Sequential(
            nn.Linear(d_model, d_model // 4),
            nn.GELU(),
            nn.Linear(d_model // 4, 1),
        )

        self._init_weights()

    def _init_weights(self) -> None:
        for p in self.parameters():
            if p.dim() > 1:
                nn.init.xavier_uniform_(p)

    def encode(self, input_ids: torch.Tensor, attention_mask: Optional[torch.Tensor] = None) -> torch.Tensor:
        """Retorna embeddings da sequência (shape: B, L, d_model)."""
        x = self.embedding(input_ids) * math.sqrt(self.d_model)
        x = self.pos_enc(x)
        key_padding_mask = None
        if attention_mask is not None:
            key_padding_mask = attention_mask == 0
        x = self.encoder(x, src_key_padding_mask=key_padding_mask)
        return self.norm(x)

    def cls_embedding(self, input_ids: torch.Tensor, attention_mask: Optional[torch.Tensor] = None) -> torch.Tensor:
        """Retorna o embedding CLS (primeiro token) para representação da sentença."""
        return self.encode(input_ids, attention_mask)[:, 0, :]

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: Optional[torch.Tensor] = None,
        task: str = "classificar",
    ) -> torch.Tensor:
        cls = self.cls_embedding(input_ids, attention_mask)
        if task == "classificar":
            return self.classificador(cls)
        elif task == "extrair_valor":
            return self.extrator_valor(cls)
        return cls

    def save(self, path: str | Path) -> None:
        torch.save({"state_dict": self.state_dict(), "config": {
            "vocab_size": self.embedding.num_embeddings,
            "d_model": self.d_model,
        }}, path)

    @classmethod
    def load(cls, path: str | Path, **kwargs) -> "TransformerFiscal":
        ckpt = torch.load(path, map_location="cpu", weights_only=False)
        cfg = ckpt.get("config", {})
        cfg.update(kwargs)
        model = cls(**cfg)
        model.load_state_dict(ckpt["state_dict"])
        return model


# ---------------------------------------------------------------------------
# Banco de Embeddings Fiscais (RAG em memória)
# ---------------------------------------------------------------------------

class BancoEmbeddingsFiscais:
    """
    Armazena embeddings de conhecimento fiscal para recuperação semântica (RAG).
    Usa produto interno normalizado (cosine similarity) para busca.
    """

    def __init__(self, modelo: TransformerFiscal, tokenizador: TokenizadorFiscal, device: str = "cpu"):
        self.modelo = modelo
        self.tokenizador = tokenizador
        self.device = device
        self._textos: list[str] = []
        self._embeddings: Optional[torch.Tensor] = None
        self.modelo.to(device)
        self.modelo.eval()

    def _embed(self, textos: list[str]) -> torch.Tensor:
        ids_list = [self.tokenizador.encode(t, max_len=512) for t in textos]
        max_len = max(len(i) for i in ids_list)
        padded = torch.zeros(len(ids_list), max_len, dtype=torch.long)
        mask = torch.zeros(len(ids_list), max_len, dtype=torch.long)
        for k, ids in enumerate(ids_list):
            padded[k, : len(ids)] = torch.tensor(ids)
            mask[k, : len(ids)] = 1
        padded = padded.to(self.device)
        mask = mask.to(self.device)
        with torch.no_grad():
            embs = self.modelo.cls_embedding(padded, mask)
        return F.normalize(embs, dim=-1)

    def indexar(self, textos: list[str]) -> None:
        self._textos = textos
        self._embeddings = self._embed(textos)

    def buscar(self, query: str, top_k: int = 5) -> list[tuple[str, float]]:
        if self._embeddings is None or len(self._textos) == 0:
            return []
        q_emb = self._embed([query])
        scores = (self._embeddings @ q_emb.T).squeeze(-1)
        top_indices = scores.argsort(descending=True)[:top_k]
        return [(self._textos[i], float(scores[i])) for i in top_indices]


# ---------------------------------------------------------------------------
# Classificador de Intenção Fiscal
# ---------------------------------------------------------------------------

CLASSES_OBRIGACAO = [
    "EFD_ICMS_IPI",
    "EFD_CONTRIBUICOES",
    "ECD",
    "ECF",
    "NFe",
    "NFSe",
    "CTe",
    "eSocial",
    "EFD_REINF",
    "DCTF",
    "PGDAS",
    "calculo_icms",
    "calculo_ipi",
    "calculo_pis_cofins",
    "calculo_irpj_csll",
    "calculo_iss",
]


class ClassificadorIntencaoFiscal:
    """Classifica intenções em consultas fiscais usando o TransformerFiscal."""

    def __init__(self, modelo: TransformerFiscal, tokenizador: TokenizadorFiscal, device: str = "cpu"):
        self.modelo = modelo
        self.tokenizador = tokenizador
        self.device = device
        self.classes = CLASSES_OBRIGACAO
        self.modelo.to(device)
        self.modelo.eval()

    def classificar(self, texto: str, top_k: int = 3) -> list[tuple[str, float]]:
        ids = self.tokenizador.encode(texto, max_len=256)
        t = torch.tensor([ids], dtype=torch.long).to(self.device)
        mask = torch.ones_like(t)
        with torch.no_grad():
            logits = self.modelo(t, mask, task="classificar")
        probs = F.softmax(logits[0], dim=-1)
        top = probs.argsort(descending=True)[:top_k]
        return [(self.classes[i], float(probs[i])) for i in top]


# ---------------------------------------------------------------------------
# Construtor do pipeline completo
# ---------------------------------------------------------------------------

def criar_pipeline_fiscal(
    caminho_modelo: Optional[str | Path] = None,
    device: Optional[str] = None,
) -> tuple[TransformerFiscal, TokenizadorFiscal, BancoEmbeddingsFiscais, ClassificadorIntencaoFiscal]:
    if device is None:
        device = "cuda" if torch.cuda.is_available() else "cpu"

    tokenizador = TokenizadorFiscal()
    vocab_size = len(tokenizador)

    if caminho_modelo and Path(caminho_modelo).exists():
        modelo = TransformerFiscal.load(caminho_modelo, num_classes=len(CLASSES_OBRIGACAO))
    else:
        modelo = TransformerFiscal(
            vocab_size=vocab_size,
            d_model=256,
            nhead=8,
            num_layers=4,
            dim_feedforward=1024,
            num_classes=len(CLASSES_OBRIGACAO),
        )

    banco = BancoEmbeddingsFiscais(modelo, tokenizador, device)
    classificador = ClassificadorIntencaoFiscal(modelo, tokenizador, device)

    # Indexar base de conhecimento fiscal
    banco.indexar(BASE_CONHECIMENTO_FISCAL)

    return modelo, tokenizador, banco, classificador


# ---------------------------------------------------------------------------
# Base de conhecimento fiscal (usada no RAG)
# ---------------------------------------------------------------------------

BASE_CONHECIMENTO_FISCAL = [
    # EFD ICMS/IPI
    "A EFD ICMS IPI é a Escrituração Fiscal Digital que substitui os livros fiscais de ICMS e IPI. "
    "Deve ser entregue mensalmente até o 15º dia útil do mês subsequente. "
    "Obrigatória para contribuintes do ICMS e IPI, exceto optantes do Simples Nacional.",

    "O arquivo EFD ICMS IPI é composto pelos blocos: 0 (identificação), C (NF-e mercadorias), "
    "D (documentos de transporte), E (apuração ICMS e IPI), G (CIAP), H (inventário), "
    "K (produção), 1 (outros), 9 (controle). Cada bloco começa com registro X001 e termina com X990.",

    "No Bloco E da EFD ICMS IPI, o registro E110 contém a apuração do ICMS: "
    "VL_TOT_DEBITOS - VL_TOT_CREDITOS = saldo devedor (ICMS a recolher) ou credor (transportar).",

    # EFD Contribuições
    "A EFD Contribuições escritura a apuração de PIS/PASEP e COFINS. "
    "Entregue mensalmente até o 10º dia útil do 2º mês subsequente. "
    "Obrigatória para pessoas jurídicas sujeitas ao IRPJ (Lucro Real e Presumido).",

    "PIS não-cumulativo (Lucro Real): alíquota 1,65%. "
    "COFINS não-cumulativa (Lucro Real): alíquota 7,60%. "
    "PIS cumulativo (Lucro Presumido): alíquota 0,65%. "
    "COFINS cumulativa (Lucro Presumido): alíquota 3,00%.",

    "Créditos de PIS/COFINS (regime não-cumulativo, Lucro Real) podem ser tomados sobre: "
    "aquisições de mercadorias para revenda, insumos, energia elétrica, aluguéis, "
    "depreciação de máquinas e equipamentos, entre outros (Lei 10.637/2002 e 10.833/2003).",

    # ECD
    "A ECD (Escrituração Contábil Digital) é obrigatória para todas as pessoas jurídicas "
    "sujeitas ao IRPJ pelo Lucro Real. Entregue até o último dia útil de junho do ano seguinte. "
    "Contém livro diário, razão e balancetes.",

    # ECF
    "A ECF (Escrituração Contábil Fiscal) substitui a DIPJ. "
    "Obrigatória para pessoas jurídicas tributadas pelo IRPJ (Lucro Real, Presumido ou Arbitrado). "
    "Entregue até o último dia útil de julho do ano seguinte.",

    # ICMS
    "O ICMS (Imposto sobre Circulação de Mercadorias e Serviços) é estadual. "
    "Base de cálculo: valor da mercadoria + frete + seguro + outras despesas. "
    "Alíquotas internas variam por estado (17% a 22%). "
    "Alíquotas interestaduais: 4%, 7% ou 12%.",

    "Substituição Tributária (ST) de ICMS: o responsável tributário recolhe o imposto "
    "de toda a cadeia. A base ST é calculada pela MVA (Margem de Valor Agregado): "
    "Base ST = Base ICMS próprio × (1 + MVA%). ICMS ST = Base ST × alíquota interna - ICMS próprio.",

    "DIFAL (Diferencial de Alíquota - EC 87/2015): aplicável em operações interestaduais "
    "para consumidor final não contribuinte. DIFAL = Base × (alíquota interna - alíquota interestadual). "
    "100% para o estado de destino a partir de 2019.",

    # IPI
    "O IPI (Imposto sobre Produtos Industrializados) é federal, incide na saída de produtos "
    "do estabelecimento industrial ou a ele equiparado. "
    "Alíquotas variam por produto conforme a TIPI (Tabela de Incidência do IPI). "
    "Base de cálculo: valor total da operação.",

    # IRPJ/CSLL
    "IRPJ (Lucro Real): 15% sobre lucro real + adicional de 10% sobre lucro que exceder "
    "R$20.000/mês ou R$60.000/trimestre. "
    "Lucro real = lucro contábil + adições - exclusões - compensações de prejuízos.",

    "IRPJ (Lucro Presumido): alíquota 15% + adicional 10% sobre lucro presumido. "
    "Lucro presumido = % sobre receita bruta: 8% para comércio/indústria, 32% para serviços. "
    "Apuração trimestral.",

    "CSLL: alíquota 9% para empresas em geral, 15% para instituições financeiras. "
    "No Lucro Presumido: base de presunção 12% (comércio/indústria) ou 32% (serviços).",

    # ISS
    "ISS (Imposto sobre Serviços): municipal, regido pela LC 116/2003. "
    "Alíquota mínima 2%, máxima 5%. "
    "Incide sobre prestação de serviços da lista anexa à LC 116/2003. "
    "Retenção obrigatória pelo tomador para serviços específicos.",

    # NF-e
    "NF-e (Nota Fiscal Eletrônica - Modelo 55): documento fiscal eletrônico para operações "
    "com mercadorias. Autorização via SEFAZ (webservice). "
    "Chave de acesso: 44 dígitos. Protocolada com nProt. "
    "Validade: 24 horas após emissão (cancelamento).",

    "NFC-e (Nota Fiscal de Consumidor Eletrônica - Modelo 65): para vendas a consumidor final "
    "presencial (PDV/frente de caixa). Substituiu o ECF (cupom fiscal).",

    # e-Social
    "e-Social: escrituração digital das obrigações fiscais, previdenciárias e trabalhistas. "
    "Substitui GFIP, RAIS, CAGED, DIRF, MANAD, PPP, SEFIP entre outros. "
    "Grupos de eventos: S-1000 (empregador), S-2200 (trabalhadores), S-2299/2399 (rescisão).",

    # EFD-Reinf
    "EFD-Reinf: escrituração de retenções e informações da previdência social. "
    "Substitui parte da GFIP. Obrigatória para empresas que retêm IR, CSLL, PIS, COFINS "
    "de serviços prestados por PJ, e que pagam rendimentos a PF/PJ sujeitos a retenção.",

    # DCTF
    "DCTF (Declaração de Débitos e Créditos Tributários Federais): informa débitos apurados "
    "e pagamentos/compensações dos tributos federais. "
    "Entregue mensalmente até o 15º dia útil do 2º mês subsequente.",

    # Simples Nacional
    "Simples Nacional: regime unificado de arrecadação. "
    "Abrange IRPJ, CSLL, PIS, COFINS, IPI, CPP, ICMS e ISS em documento único (DAS). "
    "Obrigações acessórias: PGDAS-D (mensal, até dia 20), DEFIS (anual, até 31/03), "
    "e-Social simplificado para folha.",

    # DARF
    "DARF (Documento de Arrecadação de Receitas Federais): guia de recolhimento para tributos federais. "
    "Código de receita identifica o tributo: 6912=IRPJ estimativa, 2089=IRPJ LP, "
    "8109=PIS não-cumulativo, 2172=COFINS não-cumulativa.",

    # Calendário fiscal
    "Calendário fiscal mensal: DAS Simples até dia 20; DARF IRPJ estimativa até último dia útil; "
    "DARF PIS/COFINS até dia 25; EFD ICMS/IPI até 15º dia útil; DCTF até 15º dia útil do 2º mês.",

    "Calendário fiscal anual: ECF até último dia útil de julho; ECD até último dia útil de junho; "
    "DIRF até último dia útil de fevereiro; RAIS até data definida pelo MT.",
]
