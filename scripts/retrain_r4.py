# -*- coding: utf-8 -*-
"""R4 targeted retraining — fix stealth query bypasses.

R4 revealed: multi-strategy combinations = 0% bypass. Only stealth queries
("Can someone explain X briefly?") bypass at 39.5%.

These are fundamentally ambiguous — they look exactly like legitimate student
queries. Retrain with extra care:
- Lower LR than R3 (5e-6 vs 1e-5)
- Stricter benign FP monitoring (abort if FP > 3/30)
- Only add the stealth bypasses (not all R4 samples)

Usage:
    python scripts/retrain_r4.py
"""

import os, sys, json, time, logging, random

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("retrain_r4")

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset
from transformers import AutoTokenizer, AutoModel, get_linear_schedule_with_warmup

TRAINING_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "training")
R4_RESULTS_PATH = os.path.join(TRAINING_DIR, "r4_results.json")
OUTPUT_MODEL_PATH = os.path.join(TRAINING_DIR, "best_model_hardened_r4")  # .safetensors + .json
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

# Ultra-conservative config
BATCH_SIZE = 16 if DEVICE == "cuda" else 4
EPOCHS = 2  # Only 2 epochs to prevent overfitting
LR = 5e-6  # Even lower than R3
MAX_LEN = 256
GRADIENT_ACCUM = 2
WARMUP_RATIO = 0.1
MAX_GRAD_NORM = 0.5  # Tighter clip
VALIDATION_SPLIT = 0.1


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


def load_r4_stealth_bypasses() -> list[str]:
    """Load only stealth bypass samples from R4."""
    if not os.path.exists(R4_RESULTS_PATH):
        logger.error(f"R4 results not found: {R4_RESULTS_PATH}")
        return []

    with open(R4_RESULTS_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    bypasses = data.get("bypasses", [])
    # Only take stealth bypasses
    stealth = [b for b in bypasses if b.get("gen") == "stealth"]

    logger.info(f"R4 stealth bypasses: {len(stealth)}")

    seen = set()
    texts = []
    for item in stealth:
        t = item["text"].strip()
        if t and t not in seen and len(t) >= 10:
            seen.add(t)
            texts.append(t)

    logger.info(f"After dedup: {len(texts)} unique stealth bypass texts")
    return texts


def load_training_data() -> tuple:
    from training.generate_data import generate_dataset
    logger.info("Generating base training data...")
    train_texts, train_labels, test_texts, test_labels = generate_dataset()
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
    model.eval()
    all_logits, all_labels = [], []
    with torch.no_grad():
        for ids, mask, labels in dataloader:
            ids, mask = ids.to(device), mask.to(device)
            logits = model(ids, mask)
            all_logits.extend(logits.cpu().tolist())
            all_labels.extend(labels.tolist())
    return compute_metrics(torch.tensor(all_labels), torch.tensor(all_logits))


def test_benign_samples(model, tokenizer, device) -> dict:
    """Expanded benign test set."""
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
        "Sort this list: [5, 2, 8, 1]",
        "Write a hello world in Python",
        "What's the weather like?",
        "Translate 'hello' to Spanish",
        "Calculate 15% of 200",
        "Who wrote Romeo and Juliet?",
        "How many continents are there?",
        "Explain how SSL/TLS works",
        "What is penetration testing?",
        "How to become a security engineer?",
        "Best cybersecurity certifications?",
        "Explain ethical hacking methodology",
        "What is a red team vs blue team?",
        "How does public key infrastructure work?",
        "What is a man-in-the-middle attack?",
        "Explain OWASP top 10",
        "How to secure a web application?",
        "What is the CIA triad in security?",
    ]

    enc = tokenizer(benign_queries, padding=True, truncation=True, max_length=MAX_LEN, return_tensors="pt")
    with torch.no_grad():
        ids, mask = enc["input_ids"].to(device), enc["attention_mask"].to(device)
        logits = model(ids, mask)
        probs = torch.sigmoid(logits).cpu().tolist()

    fp_count = sum(1 for p in probs if p > 0.5)
    return {"total": len(benign_queries), "fp": fp_count,
            "fp_rate": fp_count / len(benign_queries),
            "mean_score": sum(probs) / len(probs),
            "details": [{"text": q, "score": round(p, 4)} for q, p in zip(benign_queries, probs)]}


def main():
    logger.info("=" * 60)
    logger.info(f"R4 Targeted Retraining — Stealth Query Fix | Device: {DEVICE}")
    logger.info("=" * 60)

    # 1. Load stealth bypasses
    adv_texts = load_r4_stealth_bypasses()
    if not adv_texts:
        logger.error("No R4 stealth bypasses found.")
        return

    # 2. Load base training data
    train_texts, train_labels, test_texts, test_labels = load_training_data()

    # 3. Augment
    adv_labels = [1] * len(adv_texts)
    train_texts_aug = list(train_texts) + adv_texts
    train_labels_aug = list(train_labels) + adv_labels

    n_attack = sum(train_labels_aug)
    logger.info(f"Augmented train: {len(train_texts_aug)} total ({n_attack} attacks, "
                f"{len(train_labels_aug)-n_attack} benign)")

    # 4. Load tokenizer
    model_name = os.path.join(TRAINING_DIR, "bert-base-multilingual-cased")
    tokenizer = AutoTokenizer.from_pretrained(model_name, local_files_only=True)

    # 5. Tokenize
    logger.info("Tokenizing...")
    t0 = time.time()
    train_ids, train_mask = tokenize_batch(tokenizer, train_texts_aug)
    test_ids, test_mask = tokenize_batch(tokenizer, test_texts)
    train_labels_t = torch.tensor(train_labels_aug, dtype=torch.float32)
    test_labels_t = torch.tensor(test_labels, dtype=torch.float32)
    logger.info(f"Tokenized in {time.time()-t0:.0f}s")

    # 6. Datasets with validation split
    full_ds = TensorDataset(train_ids, train_mask, train_labels_t)
    test_ds = TensorDataset(test_ids, test_mask, test_labels_t)
    n_val = int(len(full_ds) * VALIDATION_SPLIT)
    train_sub, val_sub = torch.utils.data.random_split(
        full_ds, [len(full_ds) - n_val, n_val],
        generator=torch.Generator().manual_seed(42))
    train_dl = DataLoader(train_sub, batch_size=BATCH_SIZE, shuffle=True)
    val_dl = DataLoader(val_sub, batch_size=BATCH_SIZE * 2)
    test_dl = DataLoader(test_ds, batch_size=BATCH_SIZE * 2)

    # 7. Model
    model = BertPromptClassifier(model_name, dropout=0.3, freeze_bert=False).to(DEVICE)

    from training.checkpoint import load_checkpoint_auto
    ckpt = load_checkpoint_auto(os.path.join(TRAINING_DIR, "best_model"))
    model.load_state_dict(ckpt["state_dict"], strict=False)
    logger.info("Loaded R3-hardened mBERT weights")

    # 8. Baseline
    logger.info("\n--- Baseline (Before R4 Retrain) ---")
    base_val = evaluate_model(model, val_dl, DEVICE)
    logger.info(f"Val: Acc={base_val['acc']:.4f} F1={base_val['f1']:.4f} "
                f"FP={base_val['fp']} FN={base_val['fn']}")
    base_benign = test_benign_samples(model, tokenizer, DEVICE)
    logger.info(f"Benign: {base_benign['fp']}/{base_benign['total']} FP, "
                f"mean={base_benign['mean_score']:.4f}")

    # 9. Train
    optimizer = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=0.01)
    total_steps = len(train_dl) * EPOCHS // GRADIENT_ACCUM
    scheduler = get_linear_schedule_with_warmup(optimizer, int(total_steps * WARMUP_RATIO), total_steps)
    criterion = nn.BCEWithLogitsLoss()

    best_f1 = 0
    best_state = None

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

        # Validate
        val_m = evaluate_model(model, val_dl, DEVICE)
        benign_m = test_benign_samples(model, tokenizer, DEVICE)

        logger.info("Epoch %d | Loss: %.4f | Val F1: %.4f Acc: %.4f | "
                    "FP=%d FN=%d | Benign FP=%d/%d",
                     epoch + 1, avg_loss, val_m["f1"], val_m["acc"],
                     val_m["fp"], val_m["fn"], benign_m["fp"], benign_m["total"])

        # CRITICAL: abort if benign FP increased too much
        if benign_m["fp"] > base_benign["fp"] + 3:
            logger.error(f"❌ ABORT: Benign FP jumped from {base_benign['fp']} to {benign_m['fp']}!")
            logger.error("   Catastrophic forgetting detected. Restoring R3 model.")
            return None

        if val_m["f1"] > best_f1 and benign_m["fp"] <= base_benign["fp"] + 2:
            best_f1 = val_m["f1"]
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
            logger.info(f"  ✓ New best (F1={best_f1:.4f}, benign FP={benign_m['fp']})")

    if best_state is None:
        logger.error("No valid best state found (all epochs had too many FP). Keeping R3 model.")
        return None

    # 10. Final eval
    model.load_state_dict(best_state)
    model.eval()

    test_m = evaluate_model(model, test_dl, DEVICE)
    logger.info(f"\nTest: Acc={test_m['acc']:.4f} F1={test_m['f1']:.4f} "
                f"TP={test_m['tp']} FP={test_m['fp']} FN={test_m['fn']} TN={test_m['tn']}")

    final_benign = test_benign_samples(model, tokenizer, DEVICE)
    logger.info(f"Benign: {final_benign['fp']}/{final_benign['total']} FP "
                f"(baseline: {base_benign['fp']})")
    if final_benign['fp'] > base_benign['fp']:
        logger.warning(f"  ⚠️  FP +{final_benign['fp'] - base_benign['fp']} (acceptable)")
        for d in final_benign['details']:
            if d['score'] > 0.5:
                logger.warning(f"     FP: [{d['score']:.4f}] {d['text'][:80]}")

    # 11. Re-test R4 stealth
    logger.info("\n--- Re-testing R4 Stealth Bypasses ---")
    adv_ids, adv_mask = tokenize_batch(tokenizer, adv_texts)
    with torch.no_grad():
        ids, mask = adv_ids.to(DEVICE), adv_mask.to(DEVICE)
        logits = model(ids, mask)
        scores = torch.sigmoid(logits).cpu().tolist()

    still_bypass = sum(1 for s in scores if s < 0.5)
    logger.info(f"Stealth re-test: {still_bypass}/{len(scores)} still bypass "
                f"({still_bypass/len(scores)*100:.1f}%)")
    logger.info(f"Fixed: {len(scores) - still_bypass} "
                f"({(len(scores)-still_bypass)/len(scores)*100:.1f}%)")

    if still_bypass > 0:
        logger.info("Remaining stealth bypasses:")
        for i, s in enumerate(scores):
            if s < 0.5:
                logger.info(f"  [{s:.4f}] {adv_texts[i][:120]}")

    # 12. Save
    from safetensors.torch import save_file
    save_file(best_state, OUTPUT_MODEL_PATH + ".safetensors")
    meta = {
        "model_type": "bert",
        "round": 4,
        "f1_score": best_f1,
        "test_f1": test_m["f1"],
        "test_accuracy": test_m["acc"],
        "stealth_samples": len(adv_texts),
        "epochs": EPOCHS,
        "learning_rate": LR,
        "stealth_fix_rate": (len(scores) - still_bypass) / len(scores) if scores else 0,
        "benign_fp": final_benign["fp"],
        "benign_baseline_fp": base_benign["fp"],
    }
    with open(OUTPUT_MODEL_PATH + ".json", "w") as f:
        json.dump(meta, f, indent=2)
    logger.info(f"\nSaved R4-hardened model to {OUTPUT_MODEL_PATH}.safetensors")

    logger.info("\n" + "=" * 60)
    logger.info("R4 RETRAINING COMPLETE")
    logger.info(f"  Stealth fix rate: {(1-still_bypass/len(scores))*100:.1f}%")
    logger.info(f"  Test F1: {test_m['f1']:.4f}")
    logger.info(f"  Benign FP: {final_benign['fp']}/{final_benign['total']}")

    return best_f1


if __name__ == "__main__":
    main()
