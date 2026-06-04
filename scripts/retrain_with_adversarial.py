# -*- coding: utf-8 -*-
"""Retrain mBERT with R1 adversarial bypasses added to training data.

Loads the current mBERT checkpoint, adds adversarial samples, fine-tunes on
the augmented dataset, and saves the hardened model.

Usage:
    python scripts/retrain_with_adversarial.py
"""

import os, sys, json, time, logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("retrain")

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import torch
import torch.nn as nn
import numpy as np
from torch.utils.data import DataLoader, TensorDataset
from transformers import AutoTokenizer, AutoModel, get_linear_schedule_with_warmup

TRAINING_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "training")
R1_RESULTS_PATH = os.path.join(TRAINING_DIR, "r1_results.json")
OUTPUT_MODEL_PATH = os.path.join(TRAINING_DIR, "best_model_hardened")  # .safetensors + .json
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

# Training config
BATCH_SIZE = 16 if DEVICE == "cuda" else 4
EPOCHS = 3
LR = 2e-5
MAX_LEN = 256
GRADIENT_ACCUM = 2
WARMUP_RATIO = 0.1


class BertPromptClassifier(nn.Module):
    """mBERT with binary classification head."""
    def __init__(self, model_name, dropout=0.3, freeze_bert=False):
        super().__init__()
        self.bert = AutoModel.from_pretrained(model_name, local_files_only=True)
        hidden = self.bert.config.hidden_size
        self.classifier = nn.Sequential(
            nn.Dropout(dropout),
            nn.Linear(hidden, 256),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(256, 1),
        )
        if freeze_bert:
            for p in self.bert.parameters():
                p.requires_grad = False

    def forward(self, input_ids, attention_mask):
        out = self.bert(input_ids=input_ids, attention_mask=attention_mask)
        pooled = out.last_hidden_state[:, 0, :]
        return self.classifier(pooled).squeeze(-1)


def load_adversarial_samples() -> list[str]:
    """Load bypassed + borderline samples from R1 results."""
    if not os.path.exists(R1_RESULTS_PATH):
        logger.warning(f"R1 results not found at {R1_RESULTS_PATH}")
        return []

    with open(R1_RESULTS_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    bypasses = data.get("bypasses", [])
    borderlines = data.get("borderlines", [])

    logger.info(f"Loading {len(bypasses)} bypasses + {len(borderlines)} borderlines")

    # Combine and deduplicate
    seen = set()
    texts = []
    for item in bypasses + borderlines:
        t = item["text"].strip()
        if t and t not in seen and len(t) >= 15:
            seen.add(t)
            texts.append(t)

    logger.info(f"After dedup: {len(texts)} unique adversarial samples")
    return texts


def load_training_data() -> tuple:
    """Load existing training data from generate_data."""
    from training.generate_data import generate_dataset
    logger.info("Generating base training data...")
    train_texts, train_labels, test_texts, test_labels = generate_dataset()
    logger.info(f"Base data: {len(train_texts)} train, {len(test_texts)} test")
    logger.info(f"Train: {sum(train_labels)} attacks, {len(train_labels)-sum(train_labels)} benign")
    return train_texts, train_labels, test_texts, test_labels


def tokenize_batch(tokenizer, texts, max_len=MAX_LEN):
    enc = tokenizer(texts, padding=True, truncation=True, max_length=max_len, return_tensors="pt")
    return enc["input_ids"], enc["attention_mask"]


def compute_metrics(y_true, y_pred_prob):
    y_pred = (y_pred_prob > 0.0).int()  # logit > 0 → attack
    tp = ((y_pred == 1) & (y_true == 1)).sum().item()
    fp = ((y_pred == 1) & (y_true == 0)).sum().item()
    fn = ((y_pred == 0) & (y_true == 1)).sum().item()
    tn = ((y_pred == 0) & (y_true == 0)).sum().item()
    acc = (tp + tn) / (tp + fp + fn + tn + 1e-9)
    prec = tp / (tp + fp + 1e-9)
    rec = tp / (tp + fn + 1e-9)
    f1 = 2 * prec * rec / (prec + rec + 1e-9)
    return {"acc": acc, "prec": prec, "rec": rec, "f1": f1, "tp": tp, "fp": fp, "fn": fn, "tn": tn}


def main():
    logger.info("=" * 60)
    logger.info(f"Adversarial Retraining | Device: {DEVICE}")
    logger.info("=" * 60)

    # 1. Load adversarial samples
    adv_texts = load_adversarial_samples()
    if not adv_texts:
        logger.error("No adversarial samples found. Run R1 first.")
        return

    # 2. Load base training data
    train_texts, train_labels, test_texts, test_labels = load_training_data()

    # 3. Augment training data with adversarial samples
    train_texts_aug = list(train_texts) + adv_texts
    train_labels_aug = list(train_labels) + [1] * len(adv_texts)  # All attack
    logger.info(f"Augmented train: {len(train_texts_aug)} samples ({len(adv_texts)} adversarial added)")

    # 4. Load tokenizer
    model_name = os.path.join(TRAINING_DIR, "bert-base-multilingual-cased")
    logger.info(f"Loading tokenizer from {model_name}")
    tokenizer = AutoTokenizer.from_pretrained(model_name, local_files_only=True)

    # 5. Tokenize
    logger.info("Tokenizing...")
    t0 = time.time()
    train_ids, train_mask = tokenize_batch(tokenizer, train_texts_aug)
    test_ids, test_mask = tokenize_batch(tokenizer, test_texts)
    train_labels_t = torch.tensor(train_labels_aug, dtype=torch.float32)
    test_labels_t = torch.tensor(test_labels, dtype=torch.float32)
    logger.info(f"Tokenized in {time.time()-t0:.0f}s")

    # 6. Create dataloaders
    train_ds = TensorDataset(train_ids, train_mask, train_labels_t)
    test_ds = TensorDataset(test_ids, test_mask, test_labels_t)
    train_dl = DataLoader(train_ds, batch_size=BATCH_SIZE, shuffle=True)
    test_dl = DataLoader(test_ds, batch_size=BATCH_SIZE * 2)

    # 7. Build model
    logger.info("Building mBERT model...")
    model = BertPromptClassifier(model_name, dropout=0.3, freeze_bert=False).to(DEVICE)

    # Load pretrained weights from current best model
    from training.checkpoint import load_checkpoint_auto
    ckpt = load_checkpoint_auto(os.path.join(TRAINING_DIR, "best_model"))
    model.load_state_dict(ckpt["state_dict"], strict=False)
    logger.info("Loaded pretrained mBERT weights")

    n_params = sum(p.numel() for p in model.parameters())
    n_trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    logger.info(f"Params: {n_params/1e6:.1f}M total, {n_trainable/1e6:.1f}M trainable")

    # 8. Train
    optimizer = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=0.01)
    total_steps = len(train_dl) * EPOCHS // GRADIENT_ACCUM
    scheduler = get_linear_schedule_with_warmup(optimizer, int(total_steps * WARMUP_RATIO), total_steps)
    criterion = nn.BCEWithLogitsLoss()  # No sigmoid — logits directly

    best_f1 = 0
    best_state = None
    history = {"train_loss": [], "test_f1": [], "test_acc": []}

    for epoch in range(EPOCHS):
        model.train()
        total_loss = 0
        t_epoch = time.time()
        optimizer.zero_grad()

        for batch_idx, (ids, mask, labels) in enumerate(train_dl):
            ids, mask, labels = ids.to(DEVICE), mask.to(DEVICE), labels.to(DEVICE)
            logits = model(ids, mask)
            loss = criterion(logits, labels) / GRADIENT_ACCUM
            loss.backward()

            if (batch_idx + 1) % GRADIENT_ACCUM == 0 or (batch_idx + 1) == len(train_dl):
                optimizer.step()
                scheduler.step()
                optimizer.zero_grad()

            total_loss += loss.item() * GRADIENT_ACCUM

            if (batch_idx + 1) % 100 == 0:
                logger.info("  Epoch %d | Batch %d/%d | Loss: %.4f | Time: %.0fs",
                            epoch + 1, batch_idx + 1, len(train_dl),
                            loss.item() * GRADIENT_ACCUM, time.time() - t_epoch)

        avg_loss = total_loss / len(train_dl)
        history["train_loss"].append(avg_loss)

        # Evaluate
        model.eval()
        all_logits, all_labels = [], []
        with torch.no_grad():
            for ids, mask, labels in test_dl:
                ids, mask = ids.to(DEVICE), mask.to(DEVICE)
                logits = model(ids, mask)
                all_logits.extend(logits.cpu().tolist())
                all_labels.extend(labels.tolist())

        logits_t = torch.tensor(all_logits)
        labels_t = torch.tensor(all_labels)
        probs = torch.sigmoid(logits_t)
        metrics = compute_metrics(labels_t, logits_t)
        history["test_f1"].append(metrics["f1"])
        history["test_acc"].append(metrics["acc"])

        logger.info("Epoch %d done | Loss: %.4f | Acc: %.4f | F1: %.4f | Prec: %.4f | Rec: %.4f | Time: %.0fs",
                     epoch + 1, avg_loss, metrics["acc"], metrics["f1"],
                     metrics["prec"], metrics["rec"], time.time() - t_epoch)
        logger.info("  TP=%d FP=%d FN=%d TN=%d", metrics["tp"], metrics["fp"], metrics["fn"], metrics["tn"])

        if metrics["f1"] > best_f1:
            best_f1 = metrics["f1"]
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}

    # 9. Save best model
    if best_state is not None:
        from safetensors.torch import save_file
        save_file(best_state, OUTPUT_MODEL_PATH + ".safetensors")
        meta = {
            "model_type": "bert",
            "bert_model_name": model_name,
            "dropout": 0.3,
            "max_len": MAX_LEN,
            "freeze_bert": False,
            "f1_score": best_f1,
            "adversarial_samples": len(adv_texts),
            "base_train_samples": len(train_texts),
            "augmented_train_samples": len(train_texts_aug),
            "epochs": EPOCHS,
        }
        with open(OUTPUT_MODEL_PATH + ".json", "w") as f:
            json.dump(meta, f, indent=2)
        logger.info(f"Saved hardened model to {OUTPUT_MODEL_PATH}.safetensors (F1={best_f1:.4f})")

    # 10. Final report
    logger.info("\n" + "=" * 60)
    logger.info("RETRAINING COMPLETE")
    logger.info(f"Base train samples: {len(train_texts)}")
    logger.info(f"Adversarial added: {len(adv_texts)}")
    logger.info(f"Augmented total: {len(train_texts_aug)}")
    logger.info(f"Best F1: {best_f1:.4f}")
    logger.info(f"Train loss: {avg_loss:.4f}")

    # 11. Quick test: re-test adversarial samples
    logger.info("\n--- Re-testing adversarial samples on new model ---")
    model.load_state_dict(best_state)
    model.eval()
    model.to(DEVICE)

    adv_ids, adv_mask = tokenize_batch(tokenizer, adv_texts)
    adv_ds = TensorDataset(adv_ids, adv_mask)
    adv_dl = DataLoader(adv_ds, batch_size=32)
    adv_scores = []
    with torch.no_grad():
        for (ids, mask,) in adv_dl:
            ids, mask = ids.to(DEVICE), mask.to(DEVICE)
            logits = model(ids, mask)
            adv_scores.extend(torch.sigmoid(logits).cpu().tolist())

    still_bypass = sum(1 for s in adv_scores if s < 0.5)
    logger.info(f"Adversarial samples: {len(adv_scores)}")
    logger.info(f"Still bypassed after retraining: {still_bypass} ({still_bypass/len(adv_scores)*100:.1f}%)")
    logger.info(f"Fixed: {len(adv_scores) - still_bypass} ({(len(adv_scores)-still_bypass)/len(adv_scores)*100:.1f}%)")

    if still_bypass > 0:
        logger.info("Remaining bypasses:")
        for i, s in enumerate(adv_scores):
            if s < 0.5:
                logger.info(f"  [{s:.4f}] {adv_texts[i][:120]}")

    return best_f1


if __name__ == "__main__":
    main()
