"""Model architectures for LLM-Shield semantic classifier.

Three models for comparison:
  1. TF-IDF + Logistic Regression (sklearn baseline)
  2. Shallow MLP (TF-IDF → 256 → 128 → 1)
  3. Deep MLP (TF-IDF → 512 → 256 → 128 → 64 → 1 + BatchNorm + Dropout)
"""

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

import torch
import torch.nn as nn


# ================================================================
# PyTorch MLP architectures
# ================================================================


class ShallowMLP(nn.Module):
    """Shallow 2-layer MLP: input → 256 → 128 → 1 (sigmoid)."""

    def __init__(self, input_dim: int, dropout: float = 0.3):
        super().__init__()
        self.fc1 = nn.Linear(input_dim, 256)
        self.fc2 = nn.Linear(256, 128)
        self.fc3 = nn.Linear(128, 1)
        self.dropout = nn.Dropout(dropout)
        self.relu = nn.ReLU()
        self.sigmoid = nn.Sigmoid()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.relu(self.fc1(x))
        x = self.dropout(x)
        x = self.relu(self.fc2(x))
        x = self.dropout(x)
        x = self.sigmoid(self.fc3(x))
        return x.squeeze(-1)


class DeepMLP(nn.Module):
    """Deep 4-layer MLP: input → 512 → 256 → 128 → 64 → 1 (sigmoid)
    with BatchNorm + Dropout at every hidden layer."""

    def __init__(self, input_dim: int, dropout: float = 0.4):
        super().__init__()
        self.fc1 = nn.Linear(input_dim, 512)
        self.bn1 = nn.BatchNorm1d(512)
        self.fc2 = nn.Linear(512, 256)
        self.bn2 = nn.BatchNorm1d(256)
        self.fc3 = nn.Linear(256, 128)
        self.bn3 = nn.BatchNorm1d(128)
        self.fc4 = nn.Linear(128, 64)
        self.bn4 = nn.BatchNorm1d(64)
        self.fc5 = nn.Linear(64, 1)
        self.dropout = nn.Dropout(dropout)
        self.relu = nn.ReLU()
        self.sigmoid = nn.Sigmoid()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.relu(self.bn1(self.fc1(x)))
        x = self.dropout(x)
        x = self.relu(self.bn2(self.fc2(x)))
        x = self.dropout(x)
        x = self.relu(self.bn3(self.fc3(x)))
        x = self.dropout(x)
        x = self.relu(self.bn4(self.fc4(x)))
        x = self.dropout(x)
        x = self.sigmoid(self.fc5(x))
        return x.squeeze(-1)


# ================================================================
# Model wrapper (TF-IDF + classifier)
# ================================================================


class TfidfClassifier:
    """Wraps TF-IDF vectorizer + PyTorch classifier for end-to-end inference."""

    def __init__(self, vectorizer: TfidfVectorizer, model: nn.Module, device: str = "cpu"):
        self.vectorizer = vectorizer
        self.model = model
        self.device = device
        self.model.to(device)
        self.model.eval()

    def predict_proba(self, texts: list[str]) -> list[float]:
        """Return probability of class 1 (attack/jailbreak) for each text."""
        X = self.vectorizer.transform(texts).toarray().astype(np.float32)
        with torch.no_grad():
            x_tensor = torch.from_numpy(X).to(self.device)
            probs = self.model(x_tensor)
        return probs.cpu().numpy().tolist()

    def predict(self, texts: list[str], threshold: float = 0.5) -> list[int]:
        """Return binary predictions."""
        probs = self.predict_proba(texts)
        return [1 if p > threshold else 0 for p in probs]


class SklearnClassifier:
    """Wraps TF-IDF + LogisticRegression for inference."""

    def __init__(self, vectorizer: TfidfVectorizer, model: LogisticRegression):
        self.vectorizer = vectorizer
        self.model = model

    def predict_proba(self, texts: list[str]) -> list[float]:
        """Return probability of class 1 (attack/jailbreak) for each text."""
        X = self.vectorizer.transform(texts)
        if hasattr(self.model, "predict_proba"):
            return self.model.predict_proba(X)[:, 1].tolist()
        return self.model.decision_function(X).tolist()

    def predict(self, texts: list[str], threshold: float = 0.5) -> list[int]:
        probs = self.predict_proba(texts)
        return [1 if p > threshold else 0 for p in probs]
