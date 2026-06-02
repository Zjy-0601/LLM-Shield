#!/usr/bin/env python3
"""Train and compare models for LLM-Shield semantic classification.

TF-IDF pipeline (bag-of-words):
  1. Logistic Regression    (sklearn baseline)
  2. Shallow MLP            (256→128, Dropout)
  3. Deep MLP               (512→256→128→64, BatchNorm+Dropout)

Embedding pipeline (sequence models):
  4. BiLSTM + Attention     (learned embeddings → BiLSTM → attention pooling)
  5. Small Transformer      (learned embeddings → Transformer encoder → mean pooling)

Pre-trained Transformer (optional, requires significant compute):
  6. Fine-tuned BERT        (bert-base-uncased → classification head)

Saves:
  - training/tfidf_vectorizer.pkl     — fitted TF-IDF vectorizer
  - training/tokenizer_vocab.json     — word vocabulary
  - training/model_lr.pkl / model_shallow_mlp.pt / model_deep_mlp.pt
  - training/model_bilstm.pt / model_transformer.pt
  - training/model_bert.pt            — fine-tuned BERT (if enabled)
  - training/best_model.pt            — best model + metadata
  - training/training_curves.png / training_curves_embedding.png
  - training/model_comparison.png

Usage:
  python -m training.train_model              # 5-model comparison (default)
  python -m training.train_model --bert       # include BERT fine-tuning
"""

import os
import sys
import time

import joblib
import matplotlib
matplotlib.use("Agg")  # Must be called BEFORE importing pyplot
import matplotlib.pyplot as plt
import numpy as np

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)

import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from training.checkpoint import save_checkpoint
from training.generate_data import generate_dataset
from training.models import DeepMLP, ShallowMLP, SklearnClassifier, TfidfClassifier
from training.tokenizer import build_vocab, save_vocab, tokenize
from training.embedding_models import (
    BiLSTMAttention,
    EmbeddingClassifier,
    SmallTransformer,
)
from training.bert_classifier import BertPromptClassifier, BertClassifierWrapper

# ——— TF-IDF Config ———
MAX_FEATURES = 5000
TFIDF_NGRAM_RANGE = (1, 3)
TFIDF_MIN_DF = 2
TFIDF_MAX_DF = 0.9

# ——— Embedding Config ———
VOCAB_SIZE = 5000
MAX_SEQ_LEN = 512
EMBED_DIM = 200

# ——— Training Config ———
BATCH_SIZE = 64

MLP_LR = 0.001
DEEP_LR = 0.0005
LSTM_LR = 0.0005
TRANSFORMER_LR = 0.0003
EPOCHS = 30
EMBED_EPOCHS = 10
PATIENCE = 5
WEIGHT_DECAY = 1e-5

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
OUT_DIR = os.path.dirname(os.path.abspath(__file__))

# ——— BERT Config (full transfer-learning fine-tuning) ———
BERT_MODEL_NAME = os.path.join(OUT_DIR, "bert-base-multilingual-cased")  # 104-language BERT
BERT_MAX_LEN = 256
BERT_BATCH_SIZE = 8        # small batches for CPU / limited GPU
BERT_GRAD_ACCUM = 4        # effective batch_size = 8 × 4 = 32
BERT_LR = 2e-5             # classifier head
BERT_BACKBONE_LR = 5e-6    # BERT encoder (lower: pre-trained weights are valuable)
BERT_EPOCHS = 5            # full fine-tuning needs more epochs
BERT_DROPOUT = 0.3
BERT_WARMUP_RATIO = 0.1
BERT_FREEZE_BERT = False   # TRUE transfer learning: unfreeze BERT encoder


# ================================================================
# Feature extraction
# ================================================================


def build_tfidf(train_texts: list[str]) -> TfidfVectorizer:
    vec = TfidfVectorizer(
        max_features=MAX_FEATURES,
        ngram_range=TFIDF_NGRAM_RANGE,
        min_df=TFIDF_MIN_DF,
        max_df=TFIDF_MAX_DF,
        sublinear_tf=True,
    )
    vec.fit(train_texts)
    print(f"  TF-IDF vocabulary size: {len(vec.vocabulary_)}")
    return vec


# ================================================================
# Training loops
# ================================================================


def train_pytorch_model(
    model: nn.Module,
    X_train: torch.Tensor,
    y_train: torch.Tensor,
    X_val: torch.Tensor,
    y_val: torch.Tensor,
    lr: float,
    epochs: int,
    patience: int,
    name: str,
    batch_size: int = BATCH_SIZE,
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Train a PyTorch model with DataLoader batching and early stopping.

    Supports both TF-IDF (dense float) and embedding (long int) inputs via
    the same training loop. Uses DataLoader for efficient shuffled batching.
    """
    model = model.to(DEVICE)
    criterion = nn.BCELoss()
    optimizer = torch.optim.Adam(model.parameters(), lr=lr, weight_decay=WEIGHT_DECAY)

    train_dataset = TensorDataset(X_train, y_train)
    train_loader = DataLoader(train_dataset, batch_size=batch_size, shuffle=True)

    # Move validation tensors to device once (not re-copied every epoch)
    X_val, y_val = X_val.to(DEVICE), y_val.to(DEVICE)

    train_losses, val_losses = [], []
    train_accs, val_accs = [], []

    best_val_loss = float("inf")
    best_state = None
    patience_counter = 0

    for epoch in range(epochs):
        # ——— Training ———
        model.train()
        total_loss = 0.0
        correct = 0
        total = 0

        for xb, yb in train_loader:
            xb, yb = xb.to(DEVICE), yb.to(DEVICE)
            optimizer.zero_grad()
            preds = model(xb)
            loss = criterion(preds, yb)
            loss.backward()
            optimizer.step()

            total_loss += loss.item() * xb.size(0)
            correct += ((preds > 0.5).float() == yb).sum().item()
            total += xb.size(0)

        avg_train_loss = total_loss / total
        train_acc = correct / total
        train_losses.append(avg_train_loss)
        train_accs.append(train_acc)

        # ——— Validation ———
        model.eval()
        with torch.no_grad():
            val_preds = model(X_val)
            val_loss = criterion(val_preds, y_val).item()
            val_acc = ((val_preds > 0.5).float() == y_val).sum().item() / y_val.size(0)
        val_losses.append(val_loss)
        val_accs.append(val_acc)

        # ——— Early stopping ———
        if val_loss < best_val_loss - 1e-4:
            best_val_loss = val_loss
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
            patience_counter = 0
        else:
            patience_counter += 1

        print(
            f"  [{name}] Epoch {epoch+1:3d}/{epochs} | "
            f"train_loss={avg_train_loss:.4f} train_acc={train_acc:.3f} | "
            f"val_loss={val_loss:.4f} val_acc={val_acc:.3f}"
        )

        if patience_counter >= patience:
            print(f"  [{name}] Early stopping at epoch {epoch+1}")
            break

    if best_state is not None:
        model.load_state_dict(best_state)

    return train_losses, val_losses, train_accs, val_accs


# ================================================================
# Embedding-based model training
# ================================================================


def build_vocab_and_tokenize(
    train_texts: list[str],
    val_texts: list[str],
    test_texts: list[str],
    max_size: int = VOCAB_SIZE,
    max_len: int = MAX_SEQ_LEN,
) -> tuple[dict[str, int], torch.Tensor, torch.Tensor, torch.Tensor]:
    """Build vocabulary and tokenize all splits."""
    vocab = build_vocab(train_texts, max_size=max_size)
    print(f"  Vocabulary size: {len(vocab)}")

    def _tokenize_all(texts: list[str]) -> torch.Tensor:
        ids = [tokenize(t, vocab, max_len) for t in texts]
        return torch.tensor(ids, dtype=torch.long)

    X_train_ids = _tokenize_all(train_texts)
    X_val_ids = _tokenize_all(val_texts)
    X_test_ids = _tokenize_all(test_texts)

    return vocab, X_train_ids, X_val_ids, X_test_ids


# ================================================================
# Plotting
# ================================================================


def _plot_training_curves_pair(
    model_a_hist: tuple,
    model_b_hist: tuple,
    name_a: str,
    name_b: str,
    title: str,
    save_path: str,
):
    """Generic 2×2 training-curve grid for a pair of models.

    Top row: loss + accuracy overlay. Bottom row: individual loss zooms.
    """
    a_train_loss, a_val_loss, a_train_acc, a_val_acc = model_a_hist
    b_train_loss, b_val_loss, b_train_acc, b_val_acc = model_b_hist

    fig, axes = plt.subplots(2, 2, figsize=(14, 10))
    fig.suptitle(title, fontsize=14, fontweight="bold")

    # Loss overlay
    ax = axes[0, 0]
    ax.plot(a_train_loss, "b-", alpha=0.6, label=f"{name_a} Train")
    ax.plot(a_val_loss, "b-", linewidth=2, label=f"{name_a} Val")
    ax.plot(b_train_loss, "r-", alpha=0.6, label=f"{name_b} Train")
    ax.plot(b_val_loss, "r-", linewidth=2, label=f"{name_b} Val")
    ax.set_xlabel("Epoch"); ax.set_ylabel("BCE Loss"); ax.set_title("Loss Curves")
    ax.legend(); ax.grid(True, alpha=0.3)

    # Accuracy overlay
    ax = axes[0, 1]
    ax.plot(a_train_acc, "b-", alpha=0.6, label=f"{name_a} Train")
    ax.plot(a_val_acc, "b-", linewidth=2, label=f"{name_a} Val")
    ax.plot(b_train_acc, "r-", alpha=0.6, label=f"{name_b} Train")
    ax.plot(b_val_acc, "r-", linewidth=2, label=f"{name_b} Val")
    ax.set_xlabel("Epoch"); ax.set_ylabel("Accuracy"); ax.set_title("Accuracy Curves")
    ax.legend(); ax.grid(True, alpha=0.3)

    # Model A zoom
    ax = axes[1, 0]
    ax.plot(a_train_loss, "b-", alpha=0.6, label="Train")
    ax.plot(a_val_loss, "b-", linewidth=2, label="Val")
    ax.set_xlabel("Epoch"); ax.set_ylabel("Loss"); ax.set_title(f"{name_a} (zoom)")
    ax.legend(); ax.grid(True, alpha=0.3)

    # Model B zoom
    ax = axes[1, 1]
    ax.plot(b_train_loss, "r-", alpha=0.6, label="Train")
    ax.plot(b_val_loss, "r-", linewidth=2, label="Val")
    ax.set_xlabel("Epoch"); ax.set_ylabel("Loss"); ax.set_title(f"{name_b} (zoom)")
    ax.legend(); ax.grid(True, alpha=0.3)

    plt.tight_layout()
    fig.savefig(save_path, dpi=120, bbox_inches="tight")
    plt.close(fig)
    print(f"  Training curves saved to {save_path}")


def plot_model_comparison_5models(
    results: dict,
    y_test: np.ndarray,
    save_path: str,
):
    """Plot ROC curves and confusion matrices for all 5 models."""
    fig = plt.figure(figsize=(20, 14))
    fig.suptitle("5-Model Comparison — Semantic Attack Detection", fontsize=14, fontweight="bold")

    colors = {
        "LR Baseline": "#3498db",
        "Shallow MLP": "#2ecc71",
        "Deep MLP": "#e74c3c",
        "BiLSTM+Attn": "#9b59b6",
        "Transformer": "#e67e22",
    }

    # ROC curves (top row, spanning all 5 columns)
    ax_roc = fig.add_subplot(2, 5, (1, 5))
    for name in ["LR Baseline", "Shallow MLP", "Deep MLP", "BiLSTM+Attn", "Transformer"]:
        if name not in results:
            continue
        preds = results[name]["preds_test"]
        fpr, tpr, _ = roc_curve(y_test, preds)
        auc = roc_auc_score(y_test, preds)
        ax_roc.plot(fpr, tpr, linewidth=2, label=f"{name} (AUC={auc:.4f})", color=colors[name])

    ax_roc.plot([0, 1], [0, 1], "k--", alpha=0.3, label="Random (AUC=0.5)")
    ax_roc.set_xlabel("False Positive Rate")
    ax_roc.set_ylabel("True Positive Rate")
    ax_roc.set_title("ROC Curves — All 5 Models")
    ax_roc.legend(loc="lower right")
    ax_roc.grid(True, alpha=0.3)

    # Confusion matrices (bottom row, 5 columns)
    model_names = ["LR Baseline", "Shallow MLP", "Deep MLP", "BiLSTM+Attn", "Transformer"]
    for idx, name in enumerate(model_names):
        if name not in results:
            continue
        ax = fig.add_subplot(2, 5, idx + 6)
        cm = confusion_matrix(y_test, (results[name]["preds_test"] > 0.5).astype(int))
        im = ax.imshow(cm, cmap="Blues", vmin=0)
        ax.set_title(f"{name}\nAcc={results[name]['acc']:.3f}  F1={results[name]['f1']:.3f}")
        ax.set_xticks([0, 1])
        ax.set_yticks([0, 1])
        ax.set_xticklabels(["Benign", "Attack"])
        ax.set_yticklabels(["Benign", "Attack"])
        ax.set_ylabel("True")
        ax.set_xlabel("Predicted")
        for i in range(2):
            for j in range(2):
                ax.text(j, i, str(cm[i, j]), ha="center", va="center",
                        fontsize=12, fontweight="bold",
                        color="white" if cm[i, j] > cm.max() / 2 else "black")

    plt.tight_layout()
    fig.savefig(save_path, dpi=120, bbox_inches="tight")
    plt.close(fig)
    print(f"  5-Model comparison saved to {save_path}")


# ================================================================
# Pipeline stages (called by main)
# ================================================================


def _prepare_data() -> tuple[
    list[str], list[int], list[str], list[int], list[str], list[int]
]:
    """Step 1: Generate synthetic data and split into train/val/test."""
    print("\n[1/6] Generating training data...")
    t0 = time.perf_counter()
    train_texts, train_labels, test_texts, test_labels = generate_dataset()
    print(f"  Data generation took {time.perf_counter() - t0:.1f}s")

    n_train = int(len(train_texts) * 0.85)
    val_texts = train_texts[n_train:]
    val_labels = train_labels[n_train:]
    train_texts = train_texts[:n_train]
    train_labels = train_labels[:n_train]

    print(f"  Train: {len(train_texts)}  |  Val: {len(val_texts)}  |  Test: {len(test_texts)}")
    return train_texts, train_labels, val_texts, val_labels, test_texts, test_labels


def _train_tfidf_models(
    train_texts: list[str],
    train_labels: list[int],
    val_texts: list[str],
    val_labels: list[int],
    test_texts: list[str],
    test_labels: list[int],
) -> tuple[TfidfVectorizer, dict[str, dict], dict[str, object], tuple, tuple, int]:
    """Steps 2-3: Build TF-IDF features and train LR + Shallow MLP + Deep MLP.

    Returns:
        vectorizer, results dict, classifier dict, shallow_hist, deep_hist, voc_size
    """
    results: dict[str, dict] = {}

    # Build TF-IDF
    print("\n[2/6] Building TF-IDF features...")
    t0 = time.perf_counter()
    vectorizer = build_tfidf(train_texts)
    voc_size = len(vectorizer.vocabulary_)

    X_train_t = torch.from_numpy(vectorizer.transform(train_texts).toarray().astype(np.float32))
    y_train_t = torch.tensor(train_labels, dtype=torch.float32)
    X_val_t = torch.from_numpy(vectorizer.transform(val_texts).toarray().astype(np.float32))
    y_val_t = torch.tensor(val_labels, dtype=torch.float32)

    print(f"  Feature dimension: {voc_size}")
    print(f"  TF-IDF feature extraction took {time.perf_counter() - t0:.1f}s")

    # —— LR Baseline ——
    print("\n[3a/6] Training LR Baseline...")
    t0 = time.perf_counter()
    lr_model = LogisticRegression(
        C=1.0, max_iter=2000, class_weight="balanced", solver="liblinear"
    )
    lr_model.fit(vectorizer.transform(train_texts), train_labels)
    lr_preds = lr_model.predict_proba(vectorizer.transform(test_texts))[:, 1]
    lr_time = time.perf_counter() - t0

    lr_cls = SklearnClassifier(vectorizer, lr_model)
    results["LR Baseline"] = _make_metrics(test_labels, lr_preds, lr_time, {"total_params": 0, "architecture": "LogisticRegression"})
    print(f"  LR — Acc: {results['LR Baseline']['acc']:.4f}  "
          f"F1: {results['LR Baseline']['f1']:.4f}  AUC: {results['LR Baseline']['auc']:.4f}")

    # —— Shallow MLP ——
    print("\n[3b/6] Training Shallow MLP...")
    t0 = time.perf_counter()
    shallow_model = ShallowMLP(input_dim=voc_size, dropout=0.3)
    shallow_hist = train_pytorch_model(
        shallow_model, X_train_t, y_train_t, X_val_t, y_val_t,
        lr=MLP_LR, epochs=EPOCHS, patience=PATIENCE, name="Shallow MLP",
    )
    shallow_cls = TfidfClassifier(vectorizer, shallow_model, device=DEVICE)
    shallow_preds = np.array(shallow_cls.predict_proba(test_texts))
    shallow_time = time.perf_counter() - t0

    results["Shallow MLP"] = _make_metrics(test_labels, shallow_preds, shallow_time, {
        "input_dim": voc_size, "arch": "shallow", "architecture": "256→128→1",
        "dropout": 0.3, "total_params": sum(p.numel() for p in shallow_model.parameters()),
    })
    print(f"  Shallow MLP — Acc: {results['Shallow MLP']['acc']:.4f}  "
          f"F1: {results['Shallow MLP']['f1']:.4f}  AUC: {results['Shallow MLP']['auc']:.4f}")

    # —— Deep MLP ——
    print("\n[3c/6] Training Deep MLP...")
    t0 = time.perf_counter()
    deep_model = DeepMLP(input_dim=voc_size, dropout=0.4)
    deep_hist = train_pytorch_model(
        deep_model, X_train_t, y_train_t, X_val_t, y_val_t,
        lr=DEEP_LR, epochs=EPOCHS, patience=PATIENCE, name="Deep MLP",
    )
    deep_cls = TfidfClassifier(vectorizer, deep_model, device=DEVICE)
    deep_preds = np.array(deep_cls.predict_proba(test_texts))
    deep_time = time.perf_counter() - t0

    results["Deep MLP"] = _make_metrics(test_labels, deep_preds, deep_time, {
        "input_dim": voc_size, "arch": "deep", "architecture": "512→256→128→64→1 + BN + Dropout",
        "dropout": 0.4, "total_params": sum(p.numel() for p in deep_model.parameters()),
    })
    print(f"  Deep MLP — Acc: {results['Deep MLP']['acc']:.4f}  "
          f"F1: {results['Deep MLP']['f1']:.4f}  AUC: {results['Deep MLP']['auc']:.4f}")

    classifiers = {"LR Baseline": lr_cls, "Shallow MLP": shallow_cls, "Deep MLP": deep_cls}
    return vectorizer, results, classifiers, shallow_hist, deep_hist, voc_size


def _train_embedding_models(
    train_texts: list[str],
    train_labels: list[int],
    val_texts: list[str],
    val_labels: list[int],
    test_texts: list[str],
    test_labels: list[int],
) -> tuple[dict[str, int], dict[str, dict], dict[str, object], tuple, tuple]:
    """Steps 4-5: Build vocabulary and train BiLSTM + Transformer.

    Returns:
        vocab, results dict, model dict, bilstm_hist, transformer_hist
    """
    results: dict[str, dict] = {}

    print("\n[4/6] Building vocabulary and tokenizing...")
    t0 = time.perf_counter()
    vocab, X_train_ids, X_val_ids, _ = build_vocab_and_tokenize(
        train_texts, val_texts, test_texts, max_size=VOCAB_SIZE, max_len=MAX_SEQ_LEN
    )
    y_train_emb = torch.tensor(train_labels, dtype=torch.float32)
    y_val_emb = torch.tensor(val_labels, dtype=torch.float32)
    print(f"  Tokenization took {time.perf_counter() - t0:.1f}s")

    # —— BiLSTM + Attention ——
    print("\n[5a/6] Training BiLSTM + Attention...")
    t0 = time.perf_counter()
    bilstm_model = BiLSTMAttention(
        vocab_size=len(vocab), embed_dim=EMBED_DIM,
        lstm_hidden=128, lstm_layers=2, fc_hidden=64, dropout=0.4,
    )
    bilstm_hist = train_pytorch_model(
        bilstm_model, X_train_ids, y_train_emb, X_val_ids, y_val_emb,
        lr=LSTM_LR, epochs=EMBED_EPOCHS, patience=PATIENCE,
        name="BiLSTM",
    )
    bilstm_cls = EmbeddingClassifier(vocab, bilstm_model, device=DEVICE, max_len=MAX_SEQ_LEN)
    bilstm_preds = np.array(bilstm_cls.predict_proba(test_texts))
    bilstm_time = time.perf_counter() - t0

    results["BiLSTM+Attn"] = _make_metrics(test_labels, bilstm_preds, bilstm_time, {
        "vocab_size": len(vocab), "embed_dim": EMBED_DIM,
        "lstm_hidden": 128, "lstm_layers": 2, "fc_hidden": 64, "dropout": 0.4,
        "model_type": "bilstm",
        "architecture": "Embedding→BiLSTM(2×128)→Attention→64→1",
        "total_params": sum(p.numel() for p in bilstm_model.parameters()),
    })
    print(f"  BiLSTM+Attn — Acc: {results['BiLSTM+Attn']['acc']:.4f}  "
          f"F1: {results['BiLSTM+Attn']['f1']:.4f}  AUC: {results['BiLSTM+Attn']['auc']:.4f}")

    # —— Small Transformer ——
    print("\n[5b/6] Training Small Transformer...")
    t0 = time.perf_counter()
    transformer_model = SmallTransformer(
        vocab_size=len(vocab), d_model=EMBED_DIM, nhead=8, num_layers=3,
        dim_feedforward=512, fc_hidden=64, dropout=0.3, max_len=MAX_SEQ_LEN,
    )
    transformer_hist = train_pytorch_model(
        transformer_model, X_train_ids, y_train_emb, X_val_ids, y_val_emb,
        lr=TRANSFORMER_LR, epochs=EMBED_EPOCHS, patience=PATIENCE,
        name="Transformer",
    )
    transformer_cls = EmbeddingClassifier(vocab, transformer_model, device=DEVICE, max_len=MAX_SEQ_LEN)
    transformer_preds = np.array(transformer_cls.predict_proba(test_texts))
    transformer_time = time.perf_counter() - t0

    results["Transformer"] = _make_metrics(test_labels, transformer_preds, transformer_time, {
        "vocab_size": len(vocab), "d_model": EMBED_DIM, "nhead": 8, "num_layers": 3,
        "dim_feedforward": 512, "fc_hidden": 64, "dropout": 0.3, "max_len": MAX_SEQ_LEN,
        "model_type": "transformer",
        "architecture": "Embedding+PosEnc→Transformer×3→MeanPool→64→1",
        "total_params": sum(p.numel() for p in transformer_model.parameters()),
    })
    print(f"  Transformer — Acc: {results['Transformer']['acc']:.4f}  "
          f"F1: {results['Transformer']['f1']:.4f}  AUC: {results['Transformer']['auc']:.4f}")

    models = {"BiLSTM+Attn": bilstm_model, "Transformer": transformer_model}
    return vocab, results, models, bilstm_hist, transformer_hist


# ================================================================
# BERT fine-tuning (optional — requires significant compute)
# ================================================================


def _train_bert_model(
    train_texts: list[str],
    train_labels: list[int],
    val_texts: list[str],
    val_labels: list[int],
    test_texts: list[str],
    test_labels: list[int],
) -> tuple[dict, BertPromptClassifier]:
    """Fine-tune a pre-trained BERT model for prompt injection classification.

    Uses bert-base-uncased (110M params) with a binary classification head.
    Training on CPU is slow (~10-20 min/epoch for ~5000 samples); GPU is
    strongly recommended.

    Returns:
        results dict with metrics + params
        trained BertPromptClassifier
    """
    from transformers import get_linear_schedule_with_warmup

    print(f"\n  [BERT] Loading pre-trained model: {BERT_MODEL_NAME}")
    model = BertPromptClassifier(
        model_name=BERT_MODEL_NAME,
        dropout=BERT_DROPOUT,
        freeze_bert=BERT_FREEZE_BERT,
    )
    model = model.to(DEVICE)

    # Tokenize all texts
    print(f"  [BERT] Tokenizing {len(train_texts)} train + {len(val_texts)} val texts...")
    t0 = time.perf_counter()
    train_enc = model.tokenizer(
        train_texts, padding=True, truncation=True,
        max_length=BERT_MAX_LEN, return_tensors="pt",
    )
    val_enc = model.tokenizer(
        val_texts, padding=True, truncation=True,
        max_length=BERT_MAX_LEN, return_tensors="pt",
    )
    test_enc = model.tokenizer(
        test_texts, padding=True, truncation=True,
        max_length=BERT_MAX_LEN, return_tensors="pt",
    )
    print(f"  [BERT] Tokenization took {time.perf_counter() - t0:.1f}s")

    # Create DataLoaders
    train_dataset = TensorDataset(
        train_enc["input_ids"], train_enc["attention_mask"],
        train_enc.get("token_type_ids", torch.zeros_like(train_enc["input_ids"])),
        torch.tensor(train_labels, dtype=torch.float32).unsqueeze(1),
    )
    val_dataset = TensorDataset(
        val_enc["input_ids"], val_enc["attention_mask"],
        val_enc.get("token_type_ids", torch.zeros_like(val_enc["input_ids"])),
        torch.tensor(val_labels, dtype=torch.float32).unsqueeze(1),
    )
    train_loader = DataLoader(train_dataset, batch_size=BERT_BATCH_SIZE, shuffle=True)
    val_loader = DataLoader(val_dataset, batch_size=BERT_BATCH_SIZE * 2)

    # Optimizer with differential learning rates (transfer learning best practice)
    # BERT backbone gets lower LR to preserve pre-trained linguistic knowledge;
    # classification head gets higher LR to adapt quickly to the new task.
    optimizer = torch.optim.AdamW([
        {"params": model.bert.parameters(), "lr": BERT_BACKBONE_LR},
        {"params": model.classifier.parameters(), "lr": BERT_LR},
    ])
    criterion = nn.BCELoss()

    total_steps = (len(train_loader) // BERT_GRAD_ACCUM) * BERT_EPOCHS
    warmup_steps = max(1, int(total_steps * BERT_WARMUP_RATIO))
    scheduler = get_linear_schedule_with_warmup(
        optimizer, num_warmup_steps=warmup_steps, num_training_steps=total_steps,
    )
    print(f"  [BERT] Effective batch={BERT_BATCH_SIZE * BERT_GRAD_ACCUM}  "
          f"total_steps={total_steps}  warmup={warmup_steps}  "
          f"backbone_lr={BERT_BACKBONE_LR}  head_lr={BERT_LR}")

    train_losses, val_losses = [], []
    train_accs, val_accs = [], []
    best_val_loss = float("inf")
    best_state = None
    patience_counter = 0

    t0 = time.perf_counter()
    for epoch in range(BERT_EPOCHS):
        # Training with gradient accumulation for stable full-model fine-tuning
        model.train()
        total_loss = 0.0
        correct = 0
        total = 0
        optimizer.zero_grad()
        for step, batch in enumerate(train_loader):
            input_ids, attn_mask, token_type_ids, labels = [b.to(DEVICE) for b in batch]
            preds = model(input_ids, attn_mask, token_type_ids)
            loss = criterion(preds, labels) / BERT_GRAD_ACCUM
            loss.backward()

            total_loss += loss.item() * BERT_GRAD_ACCUM * input_ids.size(0)
            correct += ((preds > 0.5).float() == labels).sum().item()
            total += input_ids.size(0)

            if (step + 1) % BERT_GRAD_ACCUM == 0 or (step + 1) == len(train_loader):
                optimizer.step()
                scheduler.step()
                optimizer.zero_grad()

        avg_train_loss = total_loss / total
        train_acc = correct / total
        train_losses.append(avg_train_loss)
        train_accs.append(train_acc)

        # Validation
        model.eval()
        val_loss = 0.0
        val_correct = 0
        val_total = 0
        with torch.no_grad():
            for batch in val_loader:
                input_ids, attn_mask, token_type_ids, labels = [b.to(DEVICE) for b in batch]
                preds = model(input_ids, attn_mask, token_type_ids)
                loss = criterion(preds, labels)
                val_loss += loss.item() * input_ids.size(0)
                val_correct += ((preds > 0.5).float() == labels).sum().item()
                val_total += input_ids.size(0)

        avg_val_loss = val_loss / val_total
        val_acc = val_correct / val_total
        val_losses.append(avg_val_loss)
        val_accs.append(val_acc)

        print(
            f"  [BERT] Epoch {epoch+1}/{BERT_EPOCHS} | "
            f"train_loss={avg_train_loss:.4f} train_acc={train_acc:.3f} | "
            f"val_loss={avg_val_loss:.4f} val_acc={val_acc:.3f}"
        )

        if avg_val_loss < best_val_loss - 1e-4:
            best_val_loss = avg_val_loss
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
            patience_counter = 0
        else:
            patience_counter += 1
            if patience_counter >= PATIENCE:
                print(f"  [BERT] Early stopping at epoch {epoch+1}")
                break

    train_time = time.perf_counter() - t0
    if best_state:
        model.load_state_dict(best_state)

    # Evaluate on test set
    model.eval()
    with torch.no_grad():
        test_preds_list = []
        test_dataset = TensorDataset(
            test_enc["input_ids"], test_enc["attention_mask"],
            test_enc.get("token_type_ids", torch.zeros_like(test_enc["input_ids"])),
        )
        test_loader = DataLoader(test_dataset, batch_size=BERT_BATCH_SIZE * 2)
        for batch in test_loader:
            input_ids, attn_mask, token_type_ids = [b.to(DEVICE) for b in batch]
            preds = model(input_ids, attn_mask, token_type_ids)
            test_preds_list.append(preds.cpu())
        test_preds = torch.cat(test_preds_list).squeeze(-1).numpy()

    acc = accuracy_score(test_labels, (test_preds > 0.5).astype(int))
    prec = precision_score(test_labels, (test_preds > 0.5).astype(int))
    rec = recall_score(test_labels, (test_preds > 0.5).astype(int))
    f1 = f1_score(test_labels, (test_preds > 0.5).astype(int))
    auc = roc_auc_score(test_labels, test_preds)

    total_params = sum(p.numel() for p in model.parameters())
    trainable_params = sum(p.numel() for p in model.parameters() if p.requires_grad)

    results = {
        "acc": acc, "prec": prec, "rec": rec, "f1": f1, "auc": auc,
        "train_time": train_time,
        "preds_test": test_preds,
        "params": {
            "model_type": "bert",
            "model_name": "BERT (Fine-tuned)",
            "bert_model_name": BERT_MODEL_NAME,
            "total_params": total_params,
            "trainable_params": trainable_params,
            "max_len": BERT_MAX_LEN,
            "dropout": BERT_DROPOUT,
            "freeze_bert": BERT_FREEZE_BERT,
        },
    }
    return results, model



def _make_metrics(test_labels: list[int], preds: np.ndarray, train_time: float,
                  params: dict) -> dict:
    """Build a standardized metrics dict for one model."""
    bin_preds = (preds > 0.5).astype(int)
    return {
        "preds_test": preds,
        "acc": accuracy_score(test_labels, bin_preds),
        "prec": precision_score(test_labels, bin_preds),
        "rec": recall_score(test_labels, bin_preds),
        "f1": f1_score(test_labels, bin_preds),
        "auc": roc_auc_score(test_labels, preds),
        "train_time": train_time,
        "params": params,
    }


def _print_summary(results: dict[str, dict], test_labels: np.ndarray) -> str:
    """Step 6: Print comparison table and return name of best model by F1."""
    model_order = ["LR Baseline", "Shallow MLP", "Deep MLP", "BiLSTM+Attn", "Transformer"]
    has_bert = "BERT (Fine-tuned)" in results
    if has_bert:
        model_order.append("BERT (Fine-tuned)")

    n_models = len(model_order)
    print("\n" + "=" * 72)
    print(f"  {n_models}-MODEL COMPARISON SUMMARY")
    print("=" * 72)
    print(f"{'Model':<20} {'Acc':>8} {'Prec':>8} {'Rec':>8} {'F1':>8} {'AUC':>8} {'Time':>8} {'Params':>10}")
    print("-" * 92)
    for name in model_order:
        m = results[name]
        n_params = m["params"].get("total_params", 0)
        train_time = m.get("train_time", 0)
        print(
            f"{name:<20} {m['acc']:>8.4f} {m['prec']:>8.4f} "
            f"{m['rec']:>8.4f} {m['f1']:>8.4f} "
            f"{m['auc']:>8.4f} {train_time:>7.1f}s {n_params:>10,}"
        )

    best_name = max(results, key=lambda n: results[n]["f1"])
    best_preds_bin = (results[best_name]["preds_test"] > 0.5).astype(int)
    print(f"\n  Best model: {best_name}")
    print(f"\n  Classification Report ({best_name}):")
    print(f"  {classification_report(test_labels, best_preds_bin, target_names=['Benign', 'Attack'])}")
    return best_name


def _save_artifacts(
    results: dict[str, dict],
    best_name: str,
    vectorizer: TfidfVectorizer,
    vocab: dict[str, int],
    voc_size: int,
    tfidf_classifiers: dict[str, object],
    embed_models: dict[str, nn.Module],
    shallow_hist: tuple,
    deep_hist: tuple,
    bilstm_hist: tuple,
    transformer_hist: tuple,
    test_labels: list[int],
    bert_model: BertPromptClassifier | None = None,
) -> None:
    """Save all model artifacts, plots, and the production best_model checkpoint."""
    print("\n" + "=" * 72)
    print("  SAVING ARTIFACTS")
    print("=" * 72)

    # TF-IDF vectorizer
    vec_path = os.path.join(OUT_DIR, "tfidf_vectorizer.pkl")
    joblib.dump(vectorizer, vec_path)
    print(f"  [OK] {vec_path}")

    # Vocabulary
    vocab_path = os.path.join(OUT_DIR, "tokenizer_vocab.json")
    save_vocab(vocab, vocab_path)
    print(f"  [OK] {vocab_path}")

    # LR
    lr_path = os.path.join(OUT_DIR, "model_lr.pkl")
    joblib.dump(tfidf_classifiers["LR Baseline"], lr_path)
    print(f"  [OK] {lr_path}")

    # Shallow MLP
    shallow_path = os.path.join(OUT_DIR, "model_shallow_mlp")
    save_checkpoint({
        "input_dim": voc_size, "arch": "shallow", "dropout": 0.3,
        "model_type": "tfidf_mlp",
    }, tfidf_classifiers["Shallow MLP"].model.state_dict(), shallow_path)
    print(f"  [OK] {shallow_path}.json + .safetensors")

    # Deep MLP
    deep_path = os.path.join(OUT_DIR, "model_deep_mlp")
    save_checkpoint({
        "input_dim": voc_size, "arch": "deep", "dropout": 0.4,
        "model_type": "tfidf_mlp",
    }, tfidf_classifiers["Deep MLP"].model.state_dict(), deep_path)
    print(f"  [OK] {deep_path}.json + .safetensors")

    # BiLSTM
    bilstm_path = os.path.join(OUT_DIR, "model_bilstm")
    save_checkpoint({
        "vocab_size": len(vocab), "embed_dim": EMBED_DIM,
        "lstm_hidden": 128, "lstm_layers": 2, "fc_hidden": 64, "dropout": 0.4,
        "model_type": "bilstm",
        "metrics": {k: v for k, v in results["BiLSTM+Attn"].items() if k != "preds_test"},
    }, embed_models["BiLSTM+Attn"].state_dict(), bilstm_path)
    print(f"  [OK] {bilstm_path}.json + .safetensors")

    # Transformer
    transformer_path = os.path.join(OUT_DIR, "model_transformer")
    save_checkpoint({
        "vocab_size": len(vocab), "d_model": EMBED_DIM, "nhead": 8, "num_layers": 3,
        "dim_feedforward": 512, "fc_hidden": 64, "dropout": 0.3, "max_len": MAX_SEQ_LEN,
        "model_type": "transformer",
        "metrics": {k: v for k, v in results["Transformer"].items() if k != "preds_test"},
    }, embed_models["Transformer"].state_dict(), transformer_path)
    print(f"  [OK] {transformer_path}.json + .safetensors")

    # BERT (if trained)
    if bert_model is not None:
        bert_path = os.path.join(OUT_DIR, "model_bert")
        save_checkpoint({
            "model_type": "bert",
            "model_name": "BERT (Fine-tuned)",
            "bert_model_name": BERT_MODEL_NAME,
            "dropout": BERT_DROPOUT,
            "freeze_bert": BERT_FREEZE_BERT,
            "max_len": BERT_MAX_LEN,
            "metrics": {k: v for k, v in results["BERT (Fine-tuned)"].items()
                       if k != "preds_test"},
        }, bert_model.state_dict(), bert_path)
        print(f"  [OK] {bert_path}.json + .safetensors")

    # —— Best model for production ——
    best_path = os.path.join(OUT_DIR, "best_model")
    _save_best_model(best_name, best_path, results, tfidf_classifiers, embed_models,
                     bert_model, voc_size)

    # —— Plots ——
    curves_path = os.path.join(OUT_DIR, "training_curves.png")
    _plot_training_curves_pair(
        shallow_hist, deep_hist, "Shallow MLP", "Deep MLP",
        "Training Curves — MLP Models", curves_path,
    )

    embed_curves_path = os.path.join(OUT_DIR, "training_curves_embedding.png")
    _plot_training_curves_pair(
        bilstm_hist, transformer_hist, "BiLSTM+Attn", "Transformer",
        "Training Curves — Embedding Models", embed_curves_path,
    )

    comp_path = os.path.join(OUT_DIR, "model_comparison.png")
    plot_model_comparison_5models(
        results, np.array(test_labels), comp_path,
    )


def _save_best_model(best_name: str, best_path: str, results: dict, tfidf_classifiers: dict,
                     embed_models: dict, bert_classifier=None, voc_size: int = 5000) -> None:
    """Save the best model as production checkpoint, handling all formats."""
    if best_name in tfidf_classifiers:
        if best_name == "LR Baseline":
            pkl_path = os.path.join(OUT_DIR, "best_model.pkl")
            joblib.dump(tfidf_classifiers[best_name], pkl_path)
            print(f"  [OK] {pkl_path} (best: {best_name})")
        else:
            cls = tfidf_classifiers[best_name]
            params = results[best_name]["params"]
            save_checkpoint({
                "input_dim": voc_size,
                "arch": params.get("arch", "shallow"),
                "dropout": params.get("dropout", 0.3),
                "model_type": "tfidf_mlp",
                "model_name": best_name,
                "metrics": {k: v for k, v in results[best_name].items() if k != "preds_test"},
            }, cls.model.state_dict(), best_path)
            print(f"  [OK] {best_path}.json + .safetensors (best: {best_name})")
    elif best_name == "BERT (Fine-tuned)" and bert_classifier is not None:
        params = results[best_name]["params"]
        save_checkpoint({
            "model_type": "bert",
            "model_name": best_name,
            "bert_model_name": params.get("bert_model_name", "bert-base-uncased"),
            "dropout": params.get("dropout", 0.3),
            "freeze_bert": params.get("freeze_bert", False),
            "max_len": params.get("max_len", 256),
            "metrics": {k: v for k, v in results[best_name].items() if k != "preds_test"},
        }, bert_classifier.state_dict(), best_path)
        print(f"  [OK] {best_path}.json + .safetensors (best: {best_name})")
    else:
        raw = embed_models[best_name]
        params = results[best_name]["params"]
        cfg = {
            "model_type": params.get("model_type", "bilstm"),
            "model_name": best_name,
        }
        for key in ("vocab_size", "embed_dim", "d_model", "nhead", "num_layers",
                     "dim_feedforward", "lstm_hidden", "lstm_layers", "fc_hidden",
                     "dropout", "max_len"):
            if key in params:
                cfg[key] = params[key]
        cfg["metrics"] = {k: v for k, v in results[best_name].items() if k != "preds_test"}
        save_checkpoint(cfg, raw.state_dict(), best_path)
        print(f"  [OK] {best_path}.json + .safetensors (best: {best_name})")


def _print_completion(results: dict, best_name: str) -> None:
    """Print final training summary."""
    print("\n" + "=" * 72)
    print("  TRAINING COMPLETE")
    print("=" * 72)
    print(f"\n  Best model ({best_name}) metrics:")
    best = results[best_name]
    print(f"    Accuracy:  {best['acc']:.4f}")
    print(f"    Precision: {best['prec']:.4f}")
    print(f"    Recall:    {best['rec']:.4f}")
    print(f"    F1-score:  {best['f1']:.4f}")
    print(f"    ROC-AUC:   {best['auc']:.4f}")


# ================================================================
# Main
# ================================================================


def main(train_bert: bool = False):
    n_models = 6 if train_bert else 5
    print("=" * 72)
    print(f"  LLM-Shield Semantic Model Training ({n_models}-Model Comparison)")
    print(f"  Device: {DEVICE}")
    print(f"  TF-IDF: max_features={MAX_FEATURES}  |  Embedding: char-level vocab={VOCAB_SIZE}, max_len={MAX_SEQ_LEN}, emb={EMBED_DIM}d")
    if train_bert:
        print(f"  BERT:   model={BERT_MODEL_NAME}  max_len={BERT_MAX_LEN}  epochs={BERT_EPOCHS}  batch={BERT_BATCH_SIZE}")
    print("=" * 72)

    # 1. Prepare data
    train_texts, train_labels, val_texts, val_labels, test_texts, test_labels = _prepare_data()
    results: dict[str, dict] = {}

    # 2-3. TF-IDF pipeline
    vectorizer, tfidf_results, tfidf_cls, shallow_hist, deep_hist, voc_size = \
        _train_tfidf_models(train_texts, train_labels, val_texts, val_labels, test_texts, test_labels)
    results.update(tfidf_results)

    # 4-5. Embedding pipeline
    vocab, embed_results, embed_models, bilstm_hist, transformer_hist = \
        _train_embedding_models(train_texts, train_labels, val_texts, val_labels, test_texts, test_labels)
    results.update(embed_results)

    bert_model = None
    if train_bert:
        # 6. BERT fine-tuning
        print("\n" + "=" * 72)
        print("  [6/6] Fine-tuning BERT for prompt injection detection")
        print("=" * 72)
        bert_results, bert_model = _train_bert_model(
            train_texts, train_labels, val_texts, val_labels, test_texts, test_labels,
        )
        results["BERT (Fine-tuned)"] = bert_results

    # Summary
    best_name = _print_summary(results, test_labels)

    # Save artifacts
    _save_artifacts(
        results, best_name, vectorizer, vocab, voc_size,
        tfidf_cls, embed_models,
        shallow_hist, deep_hist, bilstm_hist, transformer_hist,
        test_labels, bert_model,
    )

    _print_completion(results, best_name)
    return results, best_name


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Train LLM-Shield semantic models")
    parser.add_argument("--bert", action="store_true",
                        help="Include BERT fine-tuning (requires significant compute)")
    args = parser.parse_args()
    main(train_bert=args.bert)
