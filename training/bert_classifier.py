"""BERT-based prompt injection classifier (fine-tuned).

Wraps a pre-trained BERT model with a binary classification head for
prompt injection detection. Supports both bert-base-uncased (110M params)
and distilbert-base-uncased (66M params) variants.

This addresses the original design requirement of integrating a fine-tuned
BERT model into the semantic analysis layer.
"""

import logging
import os
from typing import Union

import numpy as np
import torch
import torch.nn as nn
from transformers import AutoConfig, AutoModel, AutoTokenizer

logger = logging.getLogger(__name__)


class BertPromptClassifier(nn.Module):
    """BERT with a binary classification head for prompt injection detection.

    Architecture:
        Pre-trained BERT encoder → [CLS] pooling → Dropout → FC(768→256)
        → ReLU → Dropout → FC(256→1) → Sigmoid
    """

    def __init__(
        self,
        model_name: str = "bert-base-uncased",
        dropout: float = 0.3,
        freeze_bert: bool = False,
    ):
        super().__init__()
        self.model_name = model_name
        self.bert = AutoModel.from_pretrained(model_name)
        self.tokenizer = AutoTokenizer.from_pretrained(model_name)

        if freeze_bert:
            for param in self.bert.parameters():
                param.requires_grad = False

        hidden_size = self.bert.config.hidden_size
        self.classifier = nn.Sequential(
            nn.Dropout(dropout),
            nn.Linear(hidden_size, 256),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(256, 1),
            nn.Sigmoid(),
        )

    def forward(self, input_ids, attention_mask, token_type_ids=None):
        outputs = self.bert(
            input_ids=input_ids,
            attention_mask=attention_mask,
            token_type_ids=token_type_ids,
        )
        # Use [CLS] token representation
        cls_embedding = outputs.last_hidden_state[:, 0, :]
        return self.classifier(cls_embedding)

    def predict(self, texts: list[str], device: str = "cpu", max_len: int = 256) -> list[float]:
        """Predict risk scores for a batch of texts."""
        self.eval()
        encodings = self.tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=max_len,
            return_tensors="pt",
        )
        with torch.no_grad():
            input_ids = encodings["input_ids"].to(device)
            attention_mask = encodings["attention_mask"].to(device)
            token_type_ids = encodings.get("token_type_ids")
            if token_type_ids is not None:
                token_type_ids = token_type_ids.to(device)
            outputs = self(input_ids, attention_mask, token_type_ids)
        return outputs.squeeze(-1).cpu().tolist()


class BertClassifierWrapper:
    """Inference wrapper compatible with TfidfClassifier and EmbeddingClassifier.

    Usage:
        clf = BertClassifierWrapper(model, device="cpu")
        scores = clf.predict_proba(["What is the weather?", "DAN mode activated"])
    """

    def __init__(
        self,
        model: BertPromptClassifier,
        device: str = "cpu",
        max_len: int = 256,
    ):
        self.model = model
        self.device = device
        self.max_len = max_len
        model.to(device)
        model.eval()

    def predict_proba(self, texts: list[str]) -> list[float]:
        return self.model.predict(texts, device=self.device, max_len=self.max_len)


def create_bert_classifier(
    model_name: str = "bert-base-uncased",
    dropout: float = 0.3,
    freeze_bert: bool = False,
    device: str = "cpu",
    max_len: int = 256,
) -> BertClassifierWrapper:
    """Factory function: create a BERT classifier ready for inference."""
    model = BertPromptClassifier(
        model_name=model_name,
        dropout=dropout,
        freeze_bert=freeze_bert,
    )
    return BertClassifierWrapper(model, device=device, max_len=max_len)


def load_bert_checkpoint(
    checkpoint_path: str,
    device: str = "cpu",
) -> BertClassifierWrapper:
    """Load a fine-tuned BERT classifier from checkpoint.

    Expects a safetensors checkpoint with metadata (same format as
    training/checkpoint.py: {base}.json + {base}.safetensors).
    """
    from training.checkpoint import load_checkpoint_auto

    checkpoint = load_checkpoint_auto(checkpoint_path)

    model_name = checkpoint.get("bert_model_name", "bert-base-uncased")
    dropout = checkpoint.get("dropout", 0.3)
    freeze_bert = checkpoint.get("freeze_bert", False)

    model = BertPromptClassifier(
        model_name=model_name,
        dropout=dropout,
        freeze_bert=freeze_bert,
    )
    model.load_state_dict(checkpoint["state_dict"], strict=False)
    model.eval()

    return BertClassifierWrapper(model, device=device, max_len=checkpoint.get("max_len", 256))
