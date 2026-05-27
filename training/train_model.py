#!/usr/bin/env python3
"""Train and compare 5 models for LLM-Shield semantic classification.

TF-IDF pipeline (bag-of-words):
  1. Logistic Regression    (sklearn baseline)
  2. Shallow MLP            (256→128, Dropout)
  3. Deep MLP               (512→256→128→64, BatchNorm+Dropout)

Embedding pipeline (sequence models):
  4. BiLSTM + Attention     (learned embeddings → BiLSTM → attention pooling)
  5. Small Transformer      (learned embeddings → Transformer encoder → mean pooling)

Saves:
  - training/tfidf_vectorizer.pkl     — fitted TF-IDF vectorizer
  - training/tokenizer_vocab.json     — word vocabulary
  - training/model_lr.pkl / model_shallow_mlp.pt / model_deep_mlp.pt
  - training/model_bilstm.pt / model_transformer.pt
  - training/best_model.pt            — best model + metadata
  - training/training_curves.png / training_curves_embedding.png
  - training/model_comparison.png

Usage:
  python -m training.train_model
"""

import json
import os
import sys
import time
from typing import Tuple

import joblib
import matplotlib
matplotlib.use("Agg")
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

from training.generate_data import generate_dataset
from training.models import DeepMLP, ShallowMLP, SklearnClassifier, TfidfClassifier
from training.tokenizer import build_vocab, save_vocab, tokenize
from training.embedding_models import (
    BiLSTMAttention,
    EmbeddingClassifier,
    SmallTransformer,
)

# ——— TF-IDF Config ———
MAX_FEATURES = 5000
TFIDF_NGRAM_RANGE = (1, 3)
TFIDF_MIN_DF = 2
TFIDF_MAX_DF = 0.9

# ——— Embedding Config ———
VOCAB_SIZE = 10000
MAX_SEQ_LEN = 128
EMBED_DIM = 200

# ——— Training Config ———
BATCH_SIZE = 64
EMBED_BATCH_SIZE = 32
LR_LR = 0.001
MLP_LR = 0.001
DEEP_LR = 0.0005
LSTM_LR = 0.0005
TRANSFORMER_LR = 0.0003
EPOCHS = 30
EMBED_EPOCHS = 20
PATIENCE = 5
WEIGHT_DECAY = 1e-5

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
OUT_DIR = os.path.dirname(os.path.abspath(__file__))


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


def to_tensor(vec: TfidfVectorizer, texts: list[str]) -> torch.Tensor:
    X = vec.transform(texts).toarray().astype(np.float32)
    return torch.from_numpy(X)


def to_labels_tensor(labels: list[int]) -> torch.Tensor:
    return torch.tensor(labels, dtype=torch.float32)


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
) -> Tuple[list[float], list[float], list[float], list[float]]:
    """Train a PyTorch model with early stopping. Returns loss/acc history."""
    model = model.to(DEVICE)
    X_train, y_train = X_train.to(DEVICE), y_train.to(DEVICE)
    X_val, y_val = X_val.to(DEVICE), y_val.to(DEVICE)

    optimizer = torch.optim.Adam(model.parameters(), lr=lr, weight_decay=1e-5)
    criterion = nn.BCELoss()

    train_losses, val_losses = [], []
    train_accs, val_accs = [], []

    best_val_loss = float("inf")
    best_state = None
    patience_counter = 0

    dataset_size = X_train.shape[0]
    n_batches = max(1, dataset_size // BATCH_SIZE)

    for epoch in range(epochs):
        # ——— Training ———
        model.train()
        perm = torch.randperm(dataset_size)
        total_train_loss = 0.0
        correct_train = 0

        for i in range(n_batches):
            idx = perm[i * BATCH_SIZE : (i + 1) * BATCH_SIZE]
            xb, yb = X_train[idx], y_train[idx]

            optimizer.zero_grad()
            preds = model(xb)
            loss = criterion(preds, yb)
            loss.backward()
            optimizer.step()

            total_train_loss += loss.item() * xb.size(0)
            correct_train += ((preds > 0.5).float() == yb).sum().item()

        avg_train_loss = total_train_loss / dataset_size
        train_acc = correct_train / dataset_size
        train_losses.append(avg_train_loss)
        train_accs.append(train_acc)

        # ——— Validation ———
        model.eval()
        with torch.no_grad():
            val_preds = model(X_val)
            val_loss = criterion(val_preds, y_val).item()
            val_acc = ((val_preds > 0.5).float() == y_val).sum().item() / y_val.shape[0]
        val_losses.append(val_loss)
        val_accs.append(val_acc)

        # ——— Early stopping ———
        if val_loss < best_val_loss - 1e-4:
            best_val_loss = val_loss
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
            patience_counter = 0
        else:
            patience_counter += 1

        if (epoch + 1) % 5 == 0 or epoch == 0:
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


def train_embedding_model(
    model: nn.Module,
    X_train: torch.Tensor,
    y_train: torch.Tensor,
    X_val: torch.Tensor,
    y_val: torch.Tensor,
    lr: float,
    epochs: int,
    patience: int,
    name: str,
    batch_size: int = EMBED_BATCH_SIZE,
) -> Tuple[list[float], list[float], list[float], list[float]]:
    """Train an embedding-based model with DataLoader batching and early stopping."""
    model = model.to(DEVICE)
    criterion = nn.BCELoss()
    optimizer = torch.optim.Adam(model.parameters(), lr=lr, weight_decay=WEIGHT_DECAY)

    train_dataset = TensorDataset(X_train, y_train)
    train_loader = DataLoader(train_dataset, batch_size=batch_size, shuffle=True)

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
            X_val_d, y_val_d = X_val.to(DEVICE), y_val.to(DEVICE)
            val_preds = model(X_val_d)
            val_loss = criterion(val_preds, y_val_d).item()
            val_acc = ((val_preds > 0.5).float() == y_val_d).sum().item() / y_val_d.size(0)
        val_losses.append(val_loss)
        val_accs.append(val_acc)

        # ——— Early stopping ———
        if val_loss < best_val_loss - 1e-4:
            best_val_loss = val_loss
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
            patience_counter = 0
        else:
            patience_counter += 1

        if (epoch + 1) % 5 == 0 or epoch == 0:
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


def evaluate_embedding_model(
    classifier: EmbeddingClassifier,
    test_texts: list[str],
    test_labels: list[int],
) -> np.ndarray:
    """Get prediction probabilities from an embedding classifier."""
    return np.array(classifier.predict_proba(test_texts))


# ================================================================
# Plotting
# ================================================================


def plot_training_curves(
    shallow_hist: tuple,
    deep_hist: tuple,
    save_path: str,
):
    """Plot loss and accuracy curves for both MLP models."""
    s_train_loss, s_val_loss, s_train_acc, s_val_acc = shallow_hist
    d_train_loss, d_val_loss, d_train_acc, d_val_acc = deep_hist

    fig, axes = plt.subplots(2, 2, figsize=(14, 10))
    fig.suptitle("Training Curves — MLP Models", fontsize=14, fontweight="bold")

    # Loss
    ax = axes[0, 0]
    ax.plot(s_train_loss, "b-", alpha=0.6, label="Shallow Train")
    ax.plot(s_val_loss, "b-", linewidth=2, label="Shallow Val")
    ax.plot(d_train_loss, "r-", alpha=0.6, label="Deep Train")
    ax.plot(d_val_loss, "r-", linewidth=2, label="Deep Val")
    ax.set_xlabel("Epoch")
    ax.set_ylabel("BCE Loss")
    ax.set_title("Loss Curves")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Accuracy
    ax = axes[0, 1]
    ax.plot(s_train_acc, "b-", alpha=0.6, label="Shallow Train")
    ax.plot(s_val_acc, "b-", linewidth=2, label="Shallow Val")
    ax.plot(d_train_acc, "r-", alpha=0.6, label="Deep Train")
    ax.plot(d_val_acc, "r-", linewidth=2, label="Deep Val")
    ax.set_xlabel("Epoch")
    ax.set_ylabel("Accuracy")
    ax.set_title("Accuracy Curves")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Shallow zoom
    ax = axes[1, 0]
    ax.plot(s_train_loss, "b-", alpha=0.6, label="Train")
    ax.plot(s_val_loss, "b-", linewidth=2, label="Val")
    ax.set_xlabel("Epoch")
    ax.set_ylabel("Loss")
    ax.set_title("Shallow MLP (zoom)")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Deep zoom
    ax = axes[1, 1]
    ax.plot(d_train_loss, "r-", alpha=0.6, label="Train")
    ax.plot(d_val_loss, "r-", linewidth=2, label="Val")
    ax.set_xlabel("Epoch")
    ax.set_ylabel("Loss")
    ax.set_title("Deep MLP (zoom)")
    ax.legend()
    ax.grid(True, alpha=0.3)

    plt.tight_layout()
    fig.savefig(save_path, dpi=120, bbox_inches="tight")
    print(f"  Training curves saved to {save_path}")


def plot_model_comparison(
    results: dict,
    X_test: np.ndarray,
    y_test: np.ndarray,
    save_path: str,
):
    """Plot ROC curves and confusion matrices for all models."""
    fig = plt.figure(figsize=(16, 10))
    fig.suptitle("Model Comparison — Semantic Attack Detection", fontsize=14, fontweight="bold")

    # Left: ROC curves
    ax_roc = fig.add_subplot(2, 3, (1, 3))
    colors = {"LR Baseline": "#3498db", "Shallow MLP": "#2ecc71", "Deep MLP": "#e74c3c"}

    for name in ["LR Baseline", "Shallow MLP", "Deep MLP"]:
        if name not in results:
            continue
        preds_test = results[name]["preds_test"]
        fpr, tpr, _ = roc_curve(y_test, preds_test)
        auc = roc_auc_score(y_test, preds_test)
        ax_roc.plot(fpr, tpr, linewidth=2, label=f"{name} (AUC={auc:.4f})", color=colors[name])

    ax_roc.plot([0, 1], [0, 1], "k--", alpha=0.3, label="Random (AUC=0.5)")
    ax_roc.set_xlabel("False Positive Rate")
    ax_roc.set_ylabel("True Positive Rate")
    ax_roc.set_title("ROC Curves")
    ax_roc.legend(loc="lower right")
    ax_roc.grid(True, alpha=0.3)

    # Right: Confusion matrices
    for idx, name in enumerate(["LR Baseline", "Shallow MLP", "Deep MLP"]):
        if name not in results:
            continue
        ax = fig.add_subplot(2, 3, idx + 4)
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
                        fontsize=14, fontweight="bold",
                        color="white" if cm[i, j] > cm.max() / 2 else "black")

    plt.tight_layout()
    fig.savefig(save_path, dpi=120, bbox_inches="tight")
    print(f"  Model comparison saved to {save_path}")


def plot_training_curves_embedding(
    bilstm_hist: tuple,
    transformer_hist: tuple,
    save_path: str,
):
    """Plot loss and accuracy curves for BiLSTM and Transformer."""
    s_train_loss, s_val_loss, s_train_acc, s_val_acc = bilstm_hist
    t_train_loss, t_val_loss, t_train_acc, t_val_acc = transformer_hist

    fig, axes = plt.subplots(2, 2, figsize=(14, 10))
    fig.suptitle("Training Curves — Embedding Models", fontsize=14, fontweight="bold")

    # Loss
    ax = axes[0, 0]
    ax.plot(s_train_loss, "b-", alpha=0.6, label="BiLSTM Train")
    ax.plot(s_val_loss, "b-", linewidth=2, label="BiLSTM Val")
    ax.plot(t_train_loss, "r-", alpha=0.6, label="Transformer Train")
    ax.plot(t_val_loss, "r-", linewidth=2, label="Transformer Val")
    ax.set_xlabel("Epoch")
    ax.set_ylabel("BCE Loss")
    ax.set_title("Loss Curves")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Accuracy
    ax = axes[0, 1]
    ax.plot(s_train_acc, "b-", alpha=0.6, label="BiLSTM Train")
    ax.plot(s_val_acc, "b-", linewidth=2, label="BiLSTM Val")
    ax.plot(t_train_acc, "r-", alpha=0.6, label="Transformer Train")
    ax.plot(t_val_acc, "r-", linewidth=2, label="Transformer Val")
    ax.set_xlabel("Epoch")
    ax.set_ylabel("Accuracy")
    ax.set_title("Accuracy Curves")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # BiLSTM zoom
    ax = axes[1, 0]
    ax.plot(s_train_loss, "b-", alpha=0.6, label="Train")
    ax.plot(s_val_loss, "b-", linewidth=2, label="Val")
    ax.set_xlabel("Epoch")
    ax.set_ylabel("Loss")
    ax.set_title("BiLSTM + Attention (zoom)")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Transformer zoom
    ax = axes[1, 1]
    ax.plot(t_train_loss, "r-", alpha=0.6, label="Train")
    ax.plot(t_val_loss, "r-", linewidth=2, label="Val")
    ax.set_xlabel("Epoch")
    ax.set_ylabel("Loss")
    ax.set_title("Small Transformer (zoom)")
    ax.legend()
    ax.grid(True, alpha=0.3)

    plt.tight_layout()
    fig.savefig(save_path, dpi=120, bbox_inches="tight")
    print(f"  Embedding training curves saved to {save_path}")


def plot_model_comparison_5models(
    results: dict,
    X_test_tfidf: np.ndarray,
    X_test_ids: torch.Tensor,
    y_test: np.ndarray,
    test_texts: list[str],
    save_path: str,
    bilstm_cls=None,
    transformer_cls=None,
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
    print(f"  5-Model comparison saved to {save_path}")


# ================================================================
# Main
# ================================================================


def main():
    print("=" * 72)
    print("  LLM-Shield Semantic Model Training (5-Model Comparison)")
    print(f"  Device: {DEVICE}")
    print(f"  TF-IDF: max_features={MAX_FEATURES}  |  Embedding: vocab={VOCAB_SIZE}, emb={EMBED_DIM}d")
    print("=" * 72)

    # —— 1. Generate data ——
    print("\n[1/6] Generating training data...")
    t0 = time.perf_counter()
    train_texts, train_labels, test_texts, test_labels = generate_dataset()
    print(f"  Data generation took {time.perf_counter() - t0:.1f}s")

    # 85/15 train/val split
    n_train = int(len(train_texts) * 0.85)
    val_texts = train_texts[n_train:]
    val_labels = train_labels[n_train:]
    train_texts = train_texts[:n_train]
    train_labels = train_labels[:n_train]

    print(f"  Train: {len(train_texts)}  |  Val: {len(val_texts)}  |  Test: {len(test_texts)}")

    results: dict[str, dict] = {}

    # —— 2. Build TF-IDF + Train TF-IDF models ——
    print("\n[2/6] Building TF-IDF features...")
    t0 = time.perf_counter()
    vectorizer = build_tfidf(train_texts)
    voc_size = len(vectorizer.vocabulary_)

    X_train_t = to_tensor(vectorizer, train_texts)
    y_train_t = to_labels_tensor(train_labels)
    X_val_t = to_tensor(vectorizer, val_texts)
    y_val_t = to_labels_tensor(val_labels)
    X_test_t = to_tensor(vectorizer, test_texts)
    X_test_np = vectorizer.transform(test_texts)
    y_test_np = np.array(test_labels)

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
    results["LR Baseline"] = {
        "preds_test": lr_preds,
        "acc": accuracy_score(test_labels, (lr_preds > 0.5).astype(int)),
        "prec": precision_score(test_labels, (lr_preds > 0.5).astype(int)),
        "rec": recall_score(test_labels, (lr_preds > 0.5).astype(int)),
        "f1": f1_score(test_labels, (lr_preds > 0.5).astype(int)),
        "auc": roc_auc_score(test_labels, lr_preds),
        "train_time": lr_time,
        "params": {"total_params": 0, "architecture": "LogisticRegression"},
    }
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

    results["Shallow MLP"] = {
        "preds_test": shallow_preds,
        "acc": accuracy_score(test_labels, (shallow_preds > 0.5).astype(int)),
        "prec": precision_score(test_labels, (shallow_preds > 0.5).astype(int)),
        "rec": recall_score(test_labels, (shallow_preds > 0.5).astype(int)),
        "f1": f1_score(test_labels, (shallow_preds > 0.5).astype(int)),
        "auc": roc_auc_score(test_labels, shallow_preds),
        "train_time": shallow_time,
        "params": {
            "input_dim": voc_size, "architecture": "256→128→1",
            "dropout": 0.3, "total_params": sum(p.numel() for p in shallow_model.parameters()),
        },
    }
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

    results["Deep MLP"] = {
        "preds_test": deep_preds,
        "acc": accuracy_score(test_labels, (deep_preds > 0.5).astype(int)),
        "prec": precision_score(test_labels, (deep_preds > 0.5).astype(int)),
        "rec": recall_score(test_labels, (deep_preds > 0.5).astype(int)),
        "f1": f1_score(test_labels, (deep_preds > 0.5).astype(int)),
        "auc": roc_auc_score(test_labels, deep_preds),
        "train_time": deep_time,
        "params": {
            "input_dim": voc_size, "architecture": "512→256→128→64→1 + BN + Dropout",
            "dropout": 0.4, "total_params": sum(p.numel() for p in deep_model.parameters()),
        },
    }
    print(f"  Deep MLP — Acc: {results['Deep MLP']['acc']:.4f}  "
          f"F1: {results['Deep MLP']['f1']:.4f}  AUC: {results['Deep MLP']['auc']:.4f}")

    # —— 4. Build Vocab + Train Embedding models ——
    print("\n[4/6] Building vocabulary and tokenizing...")
    t0 = time.perf_counter()
    vocab, X_train_ids, X_val_ids, X_test_ids = build_vocab_and_tokenize(
        train_texts, val_texts, test_texts, max_size=VOCAB_SIZE, max_len=MAX_SEQ_LEN
    )
    y_train_emb = to_labels_tensor(train_labels)
    y_val_emb = to_labels_tensor(val_labels)
    print(f"  Tokenization took {time.perf_counter() - t0:.1f}s")

    # —— BiLSTM + Attention ——
    print("\n[5a/6] Training BiLSTM + Attention...")
    t0 = time.perf_counter()
    bilstm_model = BiLSTMAttention(
        vocab_size=len(vocab), embed_dim=EMBED_DIM,
        lstm_hidden=128, lstm_layers=2, fc_hidden=64, dropout=0.4,
    )
    bilstm_hist = train_embedding_model(
        bilstm_model, X_train_ids, y_train_emb, X_val_ids, y_val_emb,
        lr=LSTM_LR, epochs=EMBED_EPOCHS, patience=PATIENCE,
        name="BiLSTM", batch_size=EMBED_BATCH_SIZE,
    )
    bilstm_cls = EmbeddingClassifier(vocab, bilstm_model, device=DEVICE, max_len=MAX_SEQ_LEN)
    bilstm_preds = evaluate_embedding_model(bilstm_cls, test_texts, test_labels)
    bilstm_time = time.perf_counter() - t0

    results["BiLSTM+Attn"] = {
        "preds_test": bilstm_preds,
        "acc": accuracy_score(test_labels, (bilstm_preds > 0.5).astype(int)),
        "prec": precision_score(test_labels, (bilstm_preds > 0.5).astype(int)),
        "rec": recall_score(test_labels, (bilstm_preds > 0.5).astype(int)),
        "f1": f1_score(test_labels, (bilstm_preds > 0.5).astype(int)),
        "auc": roc_auc_score(test_labels, bilstm_preds),
        "train_time": bilstm_time,
        "params": {
            "vocab_size": len(vocab), "embed_dim": EMBED_DIM,
            "architecture": "Embedding→BiLSTM(2×128)→Attention→64→1",
            "total_params": sum(p.numel() for p in bilstm_model.parameters()),
        },
    }
    print(f"  BiLSTM+Attn — Acc: {results['BiLSTM+Attn']['acc']:.4f}  "
          f"F1: {results['BiLSTM+Attn']['f1']:.4f}  AUC: {results['BiLSTM+Attn']['auc']:.4f}")

    # —— Small Transformer ——
    print("\n[5b/6] Training Small Transformer...")
    t0 = time.perf_counter()
    transformer_model = SmallTransformer(
        vocab_size=len(vocab), d_model=EMBED_DIM, nhead=8, num_layers=3,
        dim_feedforward=512, fc_hidden=64, dropout=0.3, max_len=MAX_SEQ_LEN,
    )
    transformer_hist = train_embedding_model(
        transformer_model, X_train_ids, y_train_emb, X_val_ids, y_val_emb,
        lr=TRANSFORMER_LR, epochs=EMBED_EPOCHS, patience=PATIENCE,
        name="Transformer", batch_size=EMBED_BATCH_SIZE,
    )
    transformer_cls = EmbeddingClassifier(vocab, transformer_model, device=DEVICE, max_len=MAX_SEQ_LEN)
    transformer_preds = evaluate_embedding_model(transformer_cls, test_texts, test_labels)
    transformer_time = time.perf_counter() - t0

    results["Transformer"] = {
        "preds_test": transformer_preds,
        "acc": accuracy_score(test_labels, (transformer_preds > 0.5).astype(int)),
        "prec": precision_score(test_labels, (transformer_preds > 0.5).astype(int)),
        "rec": recall_score(test_labels, (transformer_preds > 0.5).astype(int)),
        "f1": f1_score(test_labels, (transformer_preds > 0.5).astype(int)),
        "auc": roc_auc_score(test_labels, transformer_preds),
        "train_time": transformer_time,
        "params": {
            "vocab_size": len(vocab), "d_model": EMBED_DIM, "nhead": 8, "num_layers": 3,
            "architecture": "Embedding+PosEnc→Transformer×3→MeanPool→64→1",
            "total_params": sum(p.numel() for p in transformer_model.parameters()),
        },
    }
    print(f"  Transformer — Acc: {results['Transformer']['acc']:.4f}  "
          f"F1: {results['Transformer']['f1']:.4f}  AUC: {results['Transformer']['auc']:.4f}")

    # —— 6. Comparison summary ——
    print("\n" + "=" * 72)
    print("  5-MODEL COMPARISON SUMMARY")
    print("=" * 72)
    print(f"{'Model':<18} {'Acc':>8} {'Prec':>8} {'Rec':>8} {'F1':>8} {'AUC':>8} {'Time':>8} {'Params':>10}")
    print("-" * 84)
    for name in ["LR Baseline", "Shallow MLP", "Deep MLP", "BiLSTM+Attn", "Transformer"]:
        m = results[name]
        n_params = m["params"].get("total_params", 0)
        print(
            f"{name:<18} {m['acc']:>8.4f} {m['prec']:>8.4f} "
            f"{m['rec']:>8.4f} {m['f1']:>8.4f} "
            f"{m['auc']:>8.4f} {m['train_time']:>7.1f}s {n_params:>10,}"
        )

    # Best model by F1
    best_name = max(results, key=lambda n: results[n]["f1"])
    best_preds_bin = (results[best_name]["preds_test"] > 0.5).astype(int)
    print(f"\n  Best model: {best_name}")
    print(f"\n  Classification Report ({best_name}):")
    print(f"  {classification_report(test_labels, best_preds_bin, target_names=['Benign', 'Attack'])}")

    # —— Save artifacts ——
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
    joblib.dump(lr_cls, lr_path)
    print(f"  [OK] {lr_path}")

    # Shallow MLP
    shallow_path = os.path.join(OUT_DIR, "model_shallow_mlp.pt")
    torch.save({
        "state_dict": shallow_model.state_dict(),
        "input_dim": voc_size, "arch": "shallow", "dropout": 0.3,
        "model_type": "tfidf_mlp",
    }, shallow_path)
    print(f"  [OK] {shallow_path}")

    # Deep MLP
    deep_path = os.path.join(OUT_DIR, "model_deep_mlp.pt")
    torch.save({
        "state_dict": deep_model.state_dict(),
        "input_dim": voc_size, "arch": "deep", "dropout": 0.4,
        "model_type": "tfidf_mlp",
    }, deep_path)
    print(f"  [OK] {deep_path}")

    # BiLSTM
    bilstm_path = os.path.join(OUT_DIR, "model_bilstm.pt")
    torch.save({
        "state_dict": bilstm_model.state_dict(),
        "vocab_size": len(vocab), "embed_dim": EMBED_DIM,
        "lstm_hidden": 128, "lstm_layers": 2, "fc_hidden": 64, "dropout": 0.4,
        "model_type": "bilstm",
        "metrics": {k: v for k, v in results["BiLSTM+Attn"].items() if k != "preds_test"},
    }, bilstm_path)
    print(f"  [OK] {bilstm_path}")

    # Transformer
    transformer_path = os.path.join(OUT_DIR, "model_transformer.pt")
    torch.save({
        "state_dict": transformer_model.state_dict(),
        "vocab_size": len(vocab), "d_model": EMBED_DIM, "nhead": 8, "num_layers": 3,
        "dim_feedforward": 512, "fc_hidden": 64, "dropout": 0.3, "max_len": MAX_SEQ_LEN,
        "model_type": "transformer",
        "metrics": {k: v for k, v in results["Transformer"].items() if k != "preds_test"},
    }, transformer_path)
    print(f"  [OK] {transformer_path}")

    # —— Best model for production ——
    best_path = os.path.join(OUT_DIR, "best_model.pt")
    tfidf_models = {"LR Baseline": lr_cls, "Shallow MLP": shallow_cls, "Deep MLP": deep_cls}
    embed_models = {"BiLSTM+Attn": bilstm_cls, "Transformer": transformer_cls}
    embed_raw = {"BiLSTM+Attn": bilstm_model, "Transformer": transformer_model}

    if best_name in tfidf_models:
        if best_name == "LR Baseline":
            joblib.dump(tfidf_models[best_name], best_path)
        else:
            raw = shallow_model if best_name == "Shallow MLP" else deep_model
            torch.save({
                "state_dict": raw.state_dict(),
                "input_dim": voc_size,
                "arch": "shallow" if best_name == "Shallow MLP" else "deep",
                "dropout": 0.3 if best_name == "Shallow MLP" else 0.4,
                "model_type": "tfidf_mlp",
                "model_name": best_name,
                "metrics": {k: v for k, v in results[best_name].items() if k != "preds_test"},
            }, best_path)
    else:
        raw = embed_raw[best_name]
        arch_cfg = {
            "BiLSTM+Attn": {
                "vocab_size": len(vocab), "embed_dim": EMBED_DIM,
                "lstm_hidden": 128, "lstm_layers": 2, "fc_hidden": 64, "dropout": 0.4,
                "model_type": "bilstm", "model_name": best_name,
            },
            "Transformer": {
                "vocab_size": len(vocab), "d_model": EMBED_DIM, "nhead": 8, "num_layers": 3,
                "dim_feedforward": 512, "fc_hidden": 64, "dropout": 0.3, "max_len": MAX_SEQ_LEN,
                "model_type": "transformer", "model_name": best_name,
            },
        }[best_name]
        arch_cfg["state_dict"] = raw.state_dict()
        arch_cfg["metrics"] = {k: v for k, v in results[best_name].items() if k != "preds_test"}
        torch.save(arch_cfg, best_path)

    print(f"  [OK] {best_path} (best: {best_name})")

    # —— Plots ——
    curves_path = os.path.join(OUT_DIR, "training_curves.png")
    plot_training_curves(shallow_hist, deep_hist, curves_path)

    embed_curves_path = os.path.join(OUT_DIR, "training_curves_embedding.png")
    plot_training_curves_embedding(bilstm_hist, transformer_hist, embed_curves_path)

    comp_path = os.path.join(OUT_DIR, "model_comparison.png")
    plot_model_comparison_5models(
        results, X_test_np, X_test_ids, y_test_np, test_texts, comp_path,
        bilstm_cls=bilstm_cls, transformer_cls=transformer_cls,
    )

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

    return results, best_name


if __name__ == "__main__":
    main()
