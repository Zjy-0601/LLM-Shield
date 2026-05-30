"""Embedding-based sequence models for semantic risk classification.

BiLSTM + Attention: Learns from token sequences with recurrent context.
SmallTransformer: Lightweight self-attention encoder for comparison.

Uses character-level tokenization (see tokenizer.py) for natural multi-language
support — CJK, Cyrillic, Arabic, and Latin scripts all map to character IDs
without information loss. Sequence length defaults to 512 chars.
"""

import math

import torch
import torch.nn as nn
import torch.nn.functional as F

from training.tokenizer import PAD_IDX, tokenize


# ── BiLSTM with Attention Pooling ──────────────────────────────────────────

class BiLSTMAttention(nn.Module):
    """BiLSTM encoder with learnable attention pooling for binary classification.

    Architecture:
        Embedding → BiLSTM(2-layer, bidirectional) → Attention pooling
        → FC(256→64) → ReLU → Dropout → FC(64→1) → Sigmoid
    """

    def __init__(
        self,
        vocab_size: int,
        embed_dim: int = 200,
        lstm_hidden: int = 128,
        lstm_layers: int = 2,
        fc_hidden: int = 64,
        dropout: float = 0.4,
        pad_idx: int = PAD_IDX,
    ):
        super().__init__()
        self.embedding = nn.Embedding(vocab_size, embed_dim, padding_idx=pad_idx)
        self.lstm = nn.LSTM(
            embed_dim,
            lstm_hidden,
            num_layers=lstm_layers,
            bidirectional=True,
            batch_first=True,
            dropout=dropout if lstm_layers > 1 else 0.0,
        )
        lstm_out = lstm_hidden * 2  # bidirectional concat
        self.attn_query = nn.Linear(lstm_out, lstm_out, bias=False)
        self.attn_v = nn.Parameter(torch.randn(lstm_out))
        self.fc1 = nn.Linear(lstm_out, fc_hidden)
        self.fc2 = nn.Linear(fc_hidden, 1)
        self.dropout = nn.Dropout(dropout)

        self._init_weights()

    def _init_weights(self):
        for name, param in self.lstm.named_parameters():
            if "weight" in name:
                nn.init.orthogonal_(param)
            elif "bias" in name:
                nn.init.constant_(param, 0.0)
                n = param.size(0)
                start, end = n // 4, n // 2
                param.data[start:end].fill_(1.0)  # forget gate bias
        nn.init.xavier_uniform_(self.fc1.weight)
        nn.init.zeros_(self.fc1.bias)
        nn.init.xavier_uniform_(self.fc2.weight)
        nn.init.zeros_(self.fc2.bias)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, seq_len)
        mask = (x != PAD_IDX).float()  # (batch, seq_len)
        emb = self.embedding(x)  # (batch, seq_len, embed_dim)
        lstm_out, _ = self.lstm(emb)  # (batch, seq_len, lstm_hidden*2)

        # Attention pooling
        u = torch.tanh(self.attn_query(lstm_out))  # (batch, seq_len, hidden*2)
        scores = torch.matmul(u, self.attn_v)  # (batch, seq_len)
        scores = scores.masked_fill(mask == 0, -1e9)
        attn_weights = F.softmax(scores, dim=1)  # (batch, seq_len)
        pooled = torch.sum(lstm_out * attn_weights.unsqueeze(-1), dim=1)  # (batch, hidden*2)

        out = self.dropout(F.relu(self.fc1(pooled)))
        out = self.fc2(out)
        return torch.sigmoid(out).squeeze(-1)


# ── Small Transformer Encoder ──────────────────────────────────────────────


class PositionalEncoding(nn.Module):
    """Sinusoidal positional encoding (same as 'Attention Is All You Need')."""

    def __init__(self, d_model: int, max_len: int = 512, dropout: float = 0.1):
        super().__init__()
        self.dropout = nn.Dropout(p=dropout)

        pe = torch.zeros(max_len, d_model)
        position = torch.arange(0, max_len, dtype=torch.float).unsqueeze(1)
        div_term = torch.exp(
            torch.arange(0, d_model, 2, dtype=torch.float) * (-math.log(10000.0) / d_model)
        )
        pe[:, 0::2] = torch.sin(position * div_term)
        pe[:, 1::2] = torch.cos(position * div_term)
        self.register_buffer("pe", pe.unsqueeze(0))  # (1, max_len, d_model)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, seq_len, d_model)
        x = x + self.pe[:, : x.size(1), :]
        return self.dropout(x)


class SmallTransformer(nn.Module):
    """Lightweight Transformer encoder for binary text classification.

    Architecture:
        Embedding + PositionalEncoding
        → TransformerEncoderLayer(d_model=200, nhead=8) × 3
        → Mean pooling (masked) → FC(200→64) → ReLU → Dropout → FC(64→1) → Sigmoid
    """

    def __init__(
        self,
        vocab_size: int,
        d_model: int = 200,
        nhead: int = 8,
        num_layers: int = 3,
        dim_feedforward: int = 512,
        fc_hidden: int = 64,
        dropout: float = 0.3,
        pad_idx: int = PAD_IDX,
        max_len: int = 512,
    ):
        super().__init__()
        self.embedding = nn.Embedding(vocab_size, d_model, padding_idx=pad_idx)
        self.pos_encoder = PositionalEncoding(d_model, max_len=max_len, dropout=dropout)

        encoder_layer = nn.TransformerEncoderLayer(
            d_model=d_model,
            nhead=nhead,
            dim_feedforward=dim_feedforward,
            dropout=dropout,
            activation="relu",
            batch_first=True,
        )
        self.transformer = nn.TransformerEncoder(encoder_layer, num_layers=num_layers)
        self.fc1 = nn.Linear(d_model, fc_hidden)
        self.fc2 = nn.Linear(fc_hidden, 1)
        self.dropout = nn.Dropout(dropout)

        self._init_weights()

    def _init_weights(self):
        nn.init.xavier_uniform_(self.fc1.weight)
        nn.init.zeros_(self.fc1.bias)
        nn.init.xavier_uniform_(self.fc2.weight)
        nn.init.zeros_(self.fc2.bias)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, seq_len)
        pad_mask = (x == PAD_IDX)  # (batch, seq_len), True where pad
        emb = self.embedding(x) * math.sqrt(self.embedding.embedding_dim)
        emb = self.pos_encoder(emb)

        # Bidirectional attention (no causal mask — classification benefits from full context)
        encoded = self.transformer(
            emb, src_key_padding_mask=pad_mask
        )  # (batch, seq_len, d_model)

        # Mean pooling over non-padded tokens
        valid_mask = (~pad_mask).float().unsqueeze(-1)  # (batch, seq_len, 1)
        pooled = (encoded * valid_mask).sum(dim=1) / valid_mask.sum(dim=1).clamp(min=1)

        out = self.dropout(F.relu(self.fc1(pooled)))
        out = self.fc2(out)
        return torch.sigmoid(out).squeeze(-1)


# ── Inference Wrapper ──────────────────────────────────────────────────────


class EmbeddingClassifier:
    """Production inference wrapper for embedding-based models.

    Parallels TfidfClassifier: same predict_proba / predict interface.
    """

    def __init__(
        self,
        vocab: dict[str, int],
        model: nn.Module,
        device: str = "cpu",
        max_len: int = 512,
    ):
        self.vocab = vocab
        self.model = model.to(device)
        self.model.eval()
        self.device = device
        self.max_len = max_len

    def predict_proba(self, texts: list[str]) -> list[float]:
        token_ids = [tokenize(t, self.vocab, self.max_len) for t in texts]
        batch = torch.tensor(token_ids, dtype=torch.long, device=self.device)

        with torch.no_grad():
            probs = self.model(batch)

        return [float(p) for p in probs.cpu()]
