# -*- coding: utf-8 -*-
"""Fine-tune XLM-RoBERTa-Large (560M) for prompt injection detection.

Upgrades from mBERT (178M) to XLM-RoBERTa-Large (560M) for better
multilingual understanding and higher accuracy.

Usage:
    python scripts/train_xlmr_large.py
"""

import os, sys, time, json, logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset
from transformers import AutoTokenizer, AutoModel, get_linear_schedule_with_warmup
import numpy as np

from training.generate_data import generate_dataset

# Config
MODEL_NAME = "xlm-roberta-large"
OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "training")
BATCH_SIZE = 4  # Smaller batch for larger model
EPOCHS = 2
LR = 1e-5
MAX_LEN = 256
DROPOUT = 0.3
DEVICE = "cpu"

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")


class XLMRSecurityClassifier(nn.Module):
    """XLM-RoBERTa with binary classification head."""

    def __init__(self, model_name=MODEL_NAME, dropout=DROPOUT):
        super().__init__()
        self.encoder = AutoModel.from_pretrained(model_name)
        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        hidden = self.encoder.config.hidden_size  # 1024 for large
        self.classifier = nn.Sequential(
            nn.Dropout(dropout),
            nn.Linear(hidden, 512),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(512, 1),
            nn.Sigmoid(),
        )

    def forward(self, input_ids, attention_mask):
        outputs = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
        pooled = outputs.last_hidden_state[:, 0, :]  # [CLS] token
        return self.classifier(pooled).squeeze(-1)


def tokenize(texts, tokenizer, max_len=MAX_LEN):
    """Batch tokenize with padding/truncation."""
    enc = tokenizer(texts, padding=True, truncation=True, max_length=max_len, return_tensors="pt")
    return enc["input_ids"], enc["attention_mask"]


def compute_f1(y_true, y_pred):
    tp = ((y_pred == 1) & (y_true == 1)).sum()
    fp = ((y_pred == 1) & (y_true == 0)).sum()
    fn = ((y_pred == 0) & (y_true == 1)).sum()
    prec = tp / (tp + fp + 1e-9)
    rec = tp / (tp + fn + 1e-9)
    return (2 * prec * rec / (prec + rec + 1e-9)).item()


def train():
    logger.info("Loading training data...")
    train_texts, train_labels, test_texts, test_labels = generate_dataset()

    logger.info("Train: %d samples, Test: %d samples", len(train_texts), len(test_texts))
    logger.info("Attack ratio: train=%.1f%%, test=%.1f%%",
                100 * sum(train_labels) / len(train_labels),
                100 * sum(test_labels) / len(test_labels))

    logger.info("Building XLM-RoBERTa-Large model (560M params)...")
    model = XLMRSecurityClassifier(MODEL_NAME, DROPOUT).to(DEVICE)
    logger.info("Params: %.0fM", sum(p.numel() for p in model.parameters()) / 1e6)

    logger.info("Tokenizing...")
    train_ids, train_mask = tokenize(train_texts, model.tokenizer)
    test_ids, test_mask = tokenize(test_texts, model.tokenizer)
    train_labels_t = torch.tensor(train_labels, dtype=torch.float32)
    test_labels_t = torch.tensor(test_labels, dtype=torch.float32)

    train_ds = TensorDataset(train_ids, train_mask, train_labels_t)
    test_ds = TensorDataset(test_ids, test_mask, test_labels_t)
    train_dl = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True)
    test_dl = DataLoader(test_ds, batch_size=BATCH_SIZE * 2)

    optimizer = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=0.01)
    total_steps = len(train_dl) * EPOCHS
    scheduler = get_linear_schedule_with_warmup(optimizer, int(total_steps * 0.1), total_steps)
    criterion = nn.BCELoss()

    best_f1 = 0
    history = {"train_loss": [], "test_f1": [], "test_acc": []}

    for epoch in range(EPOCHS):
        model.train()
        total_loss = 0
        t0 = time.time()

        for batch_idx, (ids, mask, labels) in enumerate(train_dl):
            ids, mask, labels = ids.to(DEVICE), mask.to(DEVICE), labels.to(DEVICE)
            optimizer.zero_grad()
            preds = model(ids, mask)
            loss = criterion(preds, labels)
            loss.backward()
            optimizer.step()
            scheduler.step()
            total_loss += loss.item()

            if (batch_idx + 1) % 50 == 0:
                logger.info("  Epoch %d | Batch %d/%d | Loss: %.4f | Time: %.0fs",
                            epoch + 1, batch_idx + 1, len(train_dl),
                            loss.item(), time.time() - t0)

        avg_loss = total_loss / len(train_dl)
        history["train_loss"].append(avg_loss)

        # Evaluate
        model.eval()
        all_preds, all_labels = [], []
        with torch.no_grad():
            for ids, mask, labels in test_dl:
                ids, mask = ids.to(DEVICE), mask.to(DEVICE)
                preds = model(ids, mask)
                all_preds.extend((preds > 0.5).int().tolist())
                all_labels.extend(labels.int().tolist())

        all_preds = np.array(all_preds)
        all_labels = np.array(all_labels)
        acc = (all_preds == all_labels).mean()
        f1 = compute_f1(torch.tensor(all_labels), torch.tensor(all_preds))
        history["test_f1"].append(f1)
        history["test_acc"].append(acc)

        logger.info("Epoch %d done | Loss: %.4f | Acc: %.4f | F1: %.4f | Time: %.0fs",
                     epoch + 1, avg_loss, acc, f1, time.time() - t0)

        if f1 > best_f1:
            best_f1 = f1
            out_path = os.path.join(OUT_DIR, "best_model_xlmr_large.pt")
            torch.save({
                "state_dict": model.state_dict(),
                "model_name": MODEL_NAME,
                "dropout": DROPOUT,
                "max_len": MAX_LEN,
                "f1_score": f1,
                "accuracy": acc,
                "epoch": epoch + 1,
            }, out_path)
            logger.info("Saved best model to %s (F1=%.4f)", out_path, f1)

    # Save final results
    results = {
        "model": MODEL_NAME,
        "params": sum(p.numel() for p in model.parameters()),
        "best_f1": best_f1,
        "history": history,
    }
    with open(os.path.join(OUT_DIR, "xlmr_large_results.json"), "w") as f:
        json.dump(results, f, indent=2)

    logger.info("Training complete. Best F1: %.4f", best_f1)
    return results


if __name__ == "__main__":
    train()
