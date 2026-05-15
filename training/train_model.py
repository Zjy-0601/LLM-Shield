import os
import sys

import torch
import torch.nn as nn

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.dynamic_filter import TinyRiskClassifier, _tokenize  # noqa: E402
from training.generate_data import generate_dataset  # noqa: E402

EPOCHS = 20
BATCH_SIZE = 32
LR = 0.001
MODEL_PATH = os.path.join(os.path.dirname(__file__), "model_weights.pt")


def collate(texts, labels):
    all_ids = []
    all_offsets = [0]
    for t in texts:
        ids, _ = _tokenize(t)
        all_ids.append(ids)
        all_offsets.append(all_offsets[-1] + len(ids))
    return (
        torch.cat(all_ids),
        torch.tensor(all_offsets[:-1], dtype=torch.long),
        torch.tensor(labels, dtype=torch.float32),
    )


def accuracy(model, texts, labels):
    model.eval()
    correct = 0
    with torch.no_grad():
        for i in range(0, len(texts), BATCH_SIZE):
            b_texts = texts[i : i + BATCH_SIZE]
            b_labels = labels[i : i + BATCH_SIZE]
            ids, offsets, y = collate(b_texts, b_labels)
            preds = model(ids, offsets)
            predicted = (preds > 0.5).long()
            correct += (predicted == y.long()).sum().item()
    return correct / len(labels)


def main():
    print("Generating dataset...")
    (train_texts, train_labels), (test_texts, test_labels) = generate_dataset()
    print(f"Train samples: {len(train_texts)}, Test samples: {len(test_texts)}")

    model = TinyRiskClassifier()
    optimizer = torch.optim.Adam(model.parameters(), lr=LR)
    criterion = nn.BCELoss()

    print(f"\nTraining {EPOCHS} epochs...")
    print(f"{'Epoch':<8} {'Train Loss':<12} {'Train Acc':<11} {'Test Acc':<11}")
    print("-" * 42)

    for epoch in range(1, EPOCHS + 1):
        model.train()
        total_loss = 0.0
        indices = torch.randperm(len(train_texts)).tolist()

        for i in range(0, len(indices), BATCH_SIZE):
            batch_idx = indices[i : i + BATCH_SIZE]
            b_texts = [train_texts[j] for j in batch_idx]
            b_labels = [train_labels[j] for j in batch_idx]

            ids, offsets, y = collate(b_texts, b_labels)
            optimizer.zero_grad()
            preds = model(ids, offsets)
            loss = criterion(preds, y)
            loss.backward()
            optimizer.step()
            total_loss += loss.item()

        train_acc = accuracy(model, train_texts, train_labels)
        test_acc = accuracy(model, test_texts, test_labels)
        avg_loss = total_loss / max(1, len(indices) // BATCH_SIZE)
        print(f"{epoch:<8} {avg_loss:<12.4f} {train_acc:<11.4f} {test_acc:<11.4f}")

    torch.save(model.state_dict(), MODEL_PATH)
    print(f"\nModel saved to {MODEL_PATH}")
    print(f"Final train accuracy: {train_acc:.4f}")
    print(f"Final test accuracy:  {test_acc:.4f}")

    assert test_acc > 0.80, f"Test accuracy {test_acc:.4f} below 0.80 threshold"


if __name__ == "__main__":
    main()
