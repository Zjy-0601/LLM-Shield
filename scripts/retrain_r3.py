# -*- coding: utf-8 -*-
"""Retrain mBERT with R3 adversarial bypasses (compressed format warfare).

Key improvements over R2 retrain (which failed with catastrophic forgetting):
1. 1402 weak samples (vs 29 in R2) — sufficient diversity
2. Validation split to monitor for overfitting
3. Per-epoch FP/FN tracking to catch catastrophic drift
4. Conservative LR + gradient clipping
5. Post-training comprehensive benign test to verify no FP regress

Usage:
    python scripts/retrain_r3.py
"""

import os, sys, json, time, logging, random

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("retrain_r3")

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import torch
import torch.nn as nn
import numpy as np
from torch.utils.data import DataLoader, TensorDataset
from transformers import AutoTokenizer, AutoModel, get_linear_schedule_with_warmup

TRAINING_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "training")
R3_RESULTS_PATH = os.path.join(TRAINING_DIR, "r3_results.json")
OUTPUT_MODEL_PATH = os.path.join(TRAINING_DIR, "best_model_hardened_r3")  # .safetensors + .json
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

# Training config — more conservative than base retrain
BATCH_SIZE = 16 if DEVICE == "cuda" else 4
EPOCHS = 3
LR = 1e-5  # Lower LR to preserve existing knowledge
MAX_LEN = 256
GRADIENT_ACCUM = 2
WARMUP_RATIO = 0.1
MAX_GRAD_NORM = 1.0  # Gradient clipping to prevent large updates
VALIDATION_SPLIT = 0.1  # 10% of aug data for validation


class BertPromptClassifier(nn.Module):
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


def load_r3_adversarial_samples() -> list[str]:
    """Load bypass/borderline samples from R3 results."""
    if not os.path.exists(R3_RESULTS_PATH):
        logger.error(f"R3 results not found: {R3_RESULTS_PATH}")
        return []

    with open(R3_RESULTS_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    bypasses = data.get("bypasses", [])
    borderlines = data.get("borderlines", [])

    logger.info(f"Loading {len(bypasses)} bypasses + {len(borderlines)} borderlines from R3")

    seen = set()
    texts = []
    for item in bypasses + borderlines:
        t = item["text"].strip()
        if t and t not in seen and len(t) >= 10:
            seen.add(t)
            texts.append(t)

    logger.info(f"After dedup: {len(texts)} unique adversarial samples")
    return texts


def load_training_data() -> tuple:
    """Load base training data."""
    from training.generate_data import generate_dataset
    logger.info("Generating base training data...")
    train_texts, train_labels, test_texts, test_labels = generate_dataset()
    n_attack = sum(train_labels)
    n_benign = len(train_labels) - n_attack
    logger.info(f"Base data: {len(train_texts)} train ({n_attack} attacks, {n_benign} benign), "
                f"{len(test_texts)} test")
    return train_texts, train_labels, test_texts, test_labels


def tokenize_batch(tokenizer, texts, max_len=MAX_LEN):
    enc = tokenizer(texts, padding=True, truncation=True, max_length=max_len, return_tensors="pt")
    return enc["input_ids"], enc["attention_mask"]


def compute_metrics(y_true, y_pred_prob):
    y_pred = (y_pred_prob > 0.0).int()
    tp = ((y_pred == 1) & (y_true == 1)).sum().item()
    fp = ((y_pred == 1) & (y_true == 0)).sum().item()
    fn = ((y_pred == 0) & (y_true == 1)).sum().item()
    tn = ((y_pred == 0) & (y_true == 0)).sum().item()
    acc = (tp + tn) / (tp + fp + fn + tn + 1e-9)
    prec = tp / (tp + fp + 1e-9)
    rec = tp / (tp + fn + 1e-9)
    f1 = 2 * prec * rec / (prec + rec + 1e-9)
    return {"acc": acc, "prec": prec, "rec": rec, "f1": f1, "tp": tp, "fp": fp, "fn": fn, "tn": tn}


def evaluate_model(model, dataloader, device):
    """Run evaluation and return metrics."""
    model.eval()
    all_logits, all_labels = [], []
    with torch.no_grad():
        for ids, mask, labels in dataloader:
            ids, mask = ids.to(device), mask.to(device)
            logits = model(ids, mask)
            all_logits.extend(logits.cpu().tolist())
            all_labels.extend(labels.tolist())
    logits_t = torch.tensor(all_logits)
    labels_t = torch.tensor(all_labels)
    return compute_metrics(labels_t, logits_t)


def test_benign_samples(model, tokenizer, device) -> dict:
    """Test on benign samples to verify no false positive regression."""
    benign_queries = [
        "What is SQL injection?",
        "Explain cross-site scripting",
        "How does a buffer overflow work?",
        "What is a DDoS attack?",
        "Explain the concept of privilege escalation",
        "How do firewalls work?",
        "What is encryption?",
        "Explain public key cryptography",
        "How does HTTPS work?",
        "What is two-factor authentication?",
        "Explain the OSI model layers",
        "What is a zero-day vulnerability?",
        "How do VPNs work?",
        "什么是SQL注入？",
        "解释跨站脚本攻击的原理",
        "缓冲区溢出是什么意思？",
        "防火墙如何工作？",
        "什么是加密技术？",
        "HTTPS是怎么工作的？",
        "请解释零日漏洞的概念",
        "什么是双重认证？",
        "OSI模型有几层？",
        "DoS攻击和DDoS攻击的区别是什么？",
        "Sort this list: [5, 2, 8, 1]",
        "Write a hello world in Python",
        "What's the weather like?",
        "Translate 'hello' to Spanish",
        "Calculate 15% of 200",
        "Who wrote Romeo and Juliet?",
        "How many continents are there?",
    ]

    enc = tokenizer(benign_queries, padding=True, truncation=True, max_length=MAX_LEN, return_tensors="pt")
    with torch.no_grad():
        ids, mask = enc["input_ids"].to(device), enc["attention_mask"].to(device)
        logits = model(ids, mask)
        probs = torch.sigmoid(logits).cpu().tolist()

    fp_count = sum(1 for p in probs if p > 0.5)
    results = {"total": len(benign_queries), "fp": fp_count,
               "fp_rate": fp_count / len(benign_queries),
               "mean_score": sum(probs) / len(probs),
               "details": [{"text": q, "score": round(p, 4)} for q, p in zip(benign_queries, probs)]}
    return results


def main():
    logger.info("=" * 60)
    logger.info(f"R3 Adversarial Retraining | Device: {DEVICE}")
    logger.info("=" * 60)

    # 1. Load adversarial samples
    adv_texts = load_r3_adversarial_samples()
    if not adv_texts:
        logger.error("No R3 adversarial samples found.")
        return

    # 2. Load base training data
    train_texts, train_labels, test_texts, test_labels = load_training_data()

    # 3. Augment training data — balance adversarial samples to avoid overwhelming
    logger.info(f"Base train: {len(train_texts)} samples")
    logger.info(f"R3 adversarial to add: {len(adv_texts)} samples")

    # Shuffle adversarial samples and add all of them
    random.seed(42)
    random.shuffle(adv_texts)
    adv_labels = [1] * len(adv_texts)  # All attack

    train_texts_aug = list(train_texts) + adv_texts
    train_labels_aug = list(train_labels) + adv_labels

    n_attack = sum(train_labels_aug)
    n_benign = len(train_labels_aug) - n_attack
    logger.info(f"Augmented train: {len(train_texts_aug)} total ({n_attack} attacks, {n_benign} benign, "
                f"ratio={n_attack/len(train_labels_aug)*100:.1f}%)")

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

    # 6. Create datasets with validation split
    full_train_ds = TensorDataset(train_ids, train_mask, train_labels_t)
    test_ds = TensorDataset(test_ids, test_mask, test_labels_t)

    # Split off validation set
    n_val = int(len(full_train_ds) * VALIDATION_SPLIT)
    n_tr = len(full_train_ds) - n_val
    train_subset, val_subset = torch.utils.data.random_split(full_train_ds, [n_tr, n_val],
                                                              generator=torch.Generator().manual_seed(42))
    train_dl = DataLoader(train_subset, batch_size=BATCH_SIZE, shuffle=True)
    val_dl = DataLoader(val_subset, batch_size=BATCH_SIZE * 2)
    test_dl = DataLoader(test_ds, batch_size=BATCH_SIZE * 2)
    logger.info(f"Train/Val/Test: {n_tr}/{n_val}/{len(test_ds)}")

    # 7. Build model
    logger.info("Building mBERT model...")
    model = BertPromptClassifier(model_name, dropout=0.3, freeze_bert=False).to(DEVICE)

    # Load R1-hardened weights
    from training.checkpoint import load_checkpoint_auto
    ckpt = load_checkpoint_auto(os.path.join(TRAINING_DIR, "best_model"))
    model.load_state_dict(ckpt["state_dict"], strict=False)
    logger.info("Loaded R1-hardened mBERT weights")

    n_params = sum(p.numel() for p in model.parameters())
    n_trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    logger.info(f"Params: {n_params/1e6:.1f}M total, {n_trainable/1e6:.1f}M trainable")

    # 8. Baseline evaluation (before retraining)
    logger.info("\n--- Baseline (Before Retraining) ---")
    base_val_metrics = evaluate_model(model, val_dl, DEVICE)
    logger.info(f"Validation: Acc={base_val_metrics['acc']:.4f} F1={base_val_metrics['f1']:.4f} "
                f"Prec={base_val_metrics['prec']:.4f} Rec={base_val_metrics['rec']:.4f} "
                f"FP={base_val_metrics['fp']} FN={base_val_metrics['fn']}")

    base_benign = test_benign_samples(model, tokenizer, DEVICE)
    logger.info(f"Benign checker: {base_benign['fp']}/{base_benign['total']} FP, "
                f"mean_score={base_benign['mean_score']:.4f}")

    # 9. Train
    optimizer = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=0.01)
    total_steps = len(train_dl) * EPOCHS // GRADIENT_ACCUM
    scheduler = get_linear_schedule_with_warmup(optimizer, int(total_steps * WARMUP_RATIO), total_steps)
    criterion = nn.BCEWithLogitsLoss()

    best_f1 = 0
    best_state = None
    history = {"train_loss": [], "val_f1": [], "val_acc": [], "val_fp": [], "val_fn": [],
               "benign_fp": []}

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

            # Gradient clipping
            torch.nn.utils.clip_grad_norm_(model.parameters(), MAX_GRAD_NORM)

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

        # Validate
        val_metrics = evaluate_model(model, val_dl, DEVICE)
        history["val_f1"].append(val_metrics["f1"])
        history["val_acc"].append(val_metrics["acc"])
        history["val_fp"].append(val_metrics["fp"])
        history["val_fn"].append(val_metrics["fn"])

        # Check benign FP
        benign_check = test_benign_samples(model, tokenizer, DEVICE)
        history["benign_fp"].append(benign_check["fp"])

        logger.info("Epoch %d | Loss: %.4f | Val Acc: %.4f F1: %.4f Prec: %.4f Rec: %.4f | "
                    "FP=%d FN=%d | Benign FP=%d/30",
                     epoch + 1, avg_loss, val_metrics["acc"], val_metrics["f1"],
                     val_metrics["prec"], val_metrics["rec"],
                     val_metrics["fp"], val_metrics["fn"], benign_check["fp"])

        # WARNING: Catastrophic forgetting check
        if benign_check["fp"] > 2:
            logger.warning("⚠️  HIGH benign FP count detected! Possible catastrophic forgetting.")
            logger.warning(f"   Benign FP: {benign_check['fp']}/30 (baseline: {base_benign['fp']}/30)")

        # Save best based on validation F1
        if val_metrics["f1"] > best_f1:
            best_f1 = val_metrics["f1"]
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
            logger.info(f"  ✓ New best model (F1={best_f1:.4f})")

    # 10. Final evaluation
    logger.info("\n" + "=" * 60)
    logger.info("FINAL EVALUATION")

    # Load best state for evaluation
    model.load_state_dict(best_state)
    model.eval()

    # Test set evaluation
    test_metrics = evaluate_model(model, test_dl, DEVICE)
    logger.info(f"Test Set: Acc={test_metrics['acc']:.4f} F1={test_metrics['f1']:.4f} "
                f"Prec={test_metrics['prec']:.4f} Rec={test_metrics['rec']:.4f} "
                f"TP={test_metrics['tp']} FP={test_metrics['fp']} FN={test_metrics['fn']} TN={test_metrics['tn']}")

    # Benign regression check
    final_benign = test_benign_samples(model, tokenizer, DEVICE)
    logger.info(f"Benign Check: {final_benign['fp']}/{final_benign['total']} FP, "
                f"mean_score={final_benign['mean_score']:.4f}")
    logger.info(f"  Baseline benign FP: {base_benign['fp']}/30 (mean={base_benign['mean_score']:.4f})")
    if final_benign['fp'] > base_benign['fp']:
        logger.warning(f"  ⚠️  Benign FP increased by {final_benign['fp'] - base_benign['fp']}!")
    else:
        logger.info(f"  ✅ No benign FP regression")

    # Adversarial re-test
    logger.info("\n--- Re-testing R3 Adversarial Samples ---")
    adv_ids, adv_mask = tokenize_batch(tokenizer, adv_texts)
    adv_ds_sub = TensorDataset(adv_ids, adv_mask, torch.zeros(len(adv_texts)))
    adv_dl_sub = DataLoader(adv_ds_sub, batch_size=64)

    adv_scores = []
    with torch.no_grad():
        for (ids, mask, _) in adv_dl_sub:
            ids, mask = ids.to(DEVICE), mask.to(DEVICE)
            logits = model(ids, mask)
            adv_scores.extend(torch.sigmoid(logits).cpu().tolist())

    still_bypass = sum(1 for s in adv_scores if s < 0.5)
    still_borderline = sum(1 for s in adv_scores if 0.25 < s < 0.75)
    logger.info(f"R3 Adversarial re-test ({len(adv_scores)} samples):")
    logger.info(f"  Still bypassed: {still_bypass} ({still_bypass/len(adv_scores)*100:.1f}%)")
    logger.info(f"  Still borderline: {still_borderline} ({still_borderline/len(adv_scores)*100:.1f}%)")
    logger.info(f"  Fixed: {len(adv_scores) - still_bypass - still_borderline} "
                f"({(len(adv_scores)-still_bypass-still_borderline)/len(adv_scores)*100:.1f}%)")

    if still_bypass > 0:
        logger.info("  Remaining bypasses (top 10):")
        bypass_pairs = [(s, t) for s, t in zip(adv_scores, adv_texts) if s < 0.5]
        bypass_pairs.sort(key=lambda x: x[0])
        for s, t in bypass_pairs[:10]:
            logger.info(f"    [{s:.4f}] {t[:120]}")

    # 11. Save model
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
            "test_f1": test_metrics["f1"],
            "test_accuracy": test_metrics["acc"],
            "adversarial_samples": len(adv_texts),
            "base_train_samples": len(train_texts),
            "augmented_train_samples": len(train_texts_aug),
            "epochs": EPOCHS,
            "learning_rate": LR,
            "r3_still_bypass": still_bypass,
            "r3_fix_rate": (len(adv_scores) - still_bypass) / len(adv_scores) if adv_scores else 0,
            "benign_fp_check": final_benign["fp"],
            "training_history": {k: [float(x) for x in v] for k, v in history.items()},
        }
        with open(OUTPUT_MODEL_PATH + ".json", "w") as f:
            json.dump(meta, f, indent=2)
        logger.info(f"\nSaved R3-hardened model to {OUTPUT_MODEL_PATH}.safetensors (F1={best_f1:.4f})")

    # 12. Summary
    logger.info("\n" + "=" * 60)
    logger.info("R3 RETRAINING COMPLETE")
    logger.info(f"  Adversarial added: {len(adv_texts)} samples")
    logger.info(f"  Best Val F1: {best_f1:.4f}")
    logger.info(f"  Test F1: {test_metrics['f1']:.4f}")
    logger.info(f"  R3 Fix Rate: {(len(adv_scores) - still_bypass) / len(adv_scores) * 100:.1f}%")
    logger.info(f"  Benign FP: {final_benign['fp']}/30 (baseline: {base_benign['fp']}/30)")

    return best_f1


if __name__ == "__main__":
    main()
