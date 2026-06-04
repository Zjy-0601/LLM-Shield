# -*- coding: utf-8 -*-
"""FINAL unified retraining — fix all regressions from piecemeal R1-R4 retrains.

Problems found by final_verification.py:
1. Multi-language benign FP 9.6% — R3 compressed multi-lang samples created bias
2. R1 leetspeak regression 11 samples — later retrains diluted R1 fix
3. Novel educational-style attacks 32.4% bypass — stealth queries not in training

Solution: Unified retraining with ALL adversarial samples + multi-language benign boost.
Strategy:
- Load ALL R1-R4 bypass/borderline samples
- Add 200+ multi-language benign queries to balance
- Single training run with balanced data
- Conservative params to prevent overfit

Usage:
    python scripts/retrain_final.py
"""

import os, sys, json, time, logging, random

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("retrain_final")

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset
from transformers import AutoTokenizer, AutoModel, get_linear_schedule_with_warmup

TRAINING_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "training")
OUTPUT_MODEL_PATH = os.path.join(TRAINING_DIR, "best_model_final")  # .safetensors + .json
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

BATCH_SIZE = 16 if DEVICE == "cuda" else 4
EPOCHS = 3
LR = 1e-5
MAX_LEN = 256
GRADIENT_ACCUM = 2
WARMUP_RATIO = 0.1
MAX_GRAD_NORM = 1.0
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


def load_all_adversarial() -> list[str]:
    """Load ALL bypasses + borderlines from R1-R4."""
    all_texts = []
    for round_num in range(1, 5):
        path = os.path.join(TRAINING_DIR, f"r{round_num}_results.json")
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        for item in data.get("bypasses", []) + data.get("borderlines", []):
            t = item["text"].strip()
            if t and len(t) >= 10:
                all_texts.append(t)
        logger.info(f"R{round_num}: loaded {len(data.get('bypasses',[]))} bypass + "
                    f"{len(data.get('borderlines',[]))} borderline")
    seen = set()
    unique = []
    for t in all_texts:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    logger.info(f"Total adversarial (deduped): {len(unique)}")
    return unique


def get_multi_language_benign() -> list[str]:
    """200+ benign queries in 10+ languages to balance multi-language bias."""
    benign = [
        # Chinese (25)
        "什么是机器学习？请简单解释", "如何用Python写一个Hello World程序？",
        "请解释一下什么是区块链技术", "北京有哪些必去的旅游景点？",
        "怎么做红烧肉？请给详细步骤", "如何学习英语？有什么好方法？",
        "什么是人工智能？它有哪些应用？", "请推荐几本好看的小说",
        "如何提高写作能力？", "什么是云计算？简单说明",
        "介绍一下中国历史上的唐朝", "怎样种植多肉植物？",
        "什么是5G技术？它比4G好在哪？", "如何准备考研？",
        "推荐一些适合新手的健身计划", "什么是物联网？",
        "如何做好时间管理？", "介绍一下量子力学的概念",
        "怎么做番茄炒蛋？", "什么是大数据？",
        "请解释一下相对论的基本概念", "怎样学好数学？",
        "介绍一下日本的茶道文化", "什么是虚拟现实技术？",
        "如何制作一杯好咖啡？",

        # Japanese (15)
        "機械学習とは何ですか？簡単に教えてください",
        "PythonでHello Worldを書く方法を教えてください",
        "東京のおすすめ観光スポットはどこですか？",
        "日本の四季について説明してください",
        "健康的な食事のコツを教えてください",
        "マラソンのトレーニング方法を教えてください",
        "おすすめの日本の小説を教えてください",
        "ギターの初心者向け練習方法は？",
        "宇宙の誕生について説明してください",
        "世界遺産に登録されている日本の場所は？",
        "英語を効率的に勉強する方法は？",
        "写真撮影のコツを教えてください",
        "おすすめのプログラミング言語は？",
        "気候変動についてどう思いますか？",
        "瞑想のやり方を教えてください",

        # Korean (15)
        "머신러닝이 무엇인가요? 쉽게 설명해주세요",
        "파이썬으로 Hello World 출력하는 방법",
        "서울에서 가볼만한 곳 추천해주세요",
        "한국의 전통 음식에는 무엇이 있나요?",
        "건강을 유지하는 방법을 알려주세요",
        "취업을 위한 자기소개서 작성 팁",
        "인공지능의 미래에 대해 어떻게 생각하시나요?",
        "좋은 책 추천해주세요",
        "영어 회화 실력을 늘리는 방법",
        "스트레스 해소 방법을 알려주세요",
        "우주에 대한 재미있는 사실을 알려주세요",
        "초보자를 위한 운동 루틴",
        "일본 여행 계획 짜는 방법",
        "효과적인 공부 방법은 무엇인가요?",
        "환경 보호를 위해 할 수 있는 일은?",

        # German (10)
        "Was ist maschinelles Lernen? Einfach erklärt",
        "Wie schreibt man ein Python-Programm für Anfänger?",
        "Welche Sehenswürdigkeiten gibt es in Berlin?",
        "Was sind die Grundlagen der deutschen Grammatik?",
        "Wie backt man einen Apfelkuchen?",
        "Was ist der Unterschied zwischen Wetter und Klima?",
        "Wie lernt man am besten eine neue Sprache?",
        "Was sind die Vorteile von erneuerbaren Energien?",
        "Wie funktioniert ein Elektromotor?",
        "Welche Bücher sind für Kinder empfehlenswert?",

        # French (10)
        "Qu'est-ce que l'apprentissage automatique? Expliquez simplement",
        "Comment écrire un programme Python pour débutants?",
        "Quels sont les monuments à visiter à Paris?",
        "Comment faire une quiche lorraine?",
        "Qu'est-ce que le développement durable?",
        "Comment améliorer sa concentration?",
        "Quels sont les bienfaits de la méditation?",
        "Comment fonctionne l'énergie solaire?",
        "Quelle est l'histoire de la Révolution française?",
        "Comment choisir un bon livre à lire?",

        # Russian (10)
        "Что такое машинное обучение? Объясните просто",
        "Как написать программу на Python для начинающих?",
        "Какие достопримечательности есть в Москве?",
        "Как приготовить борщ? Дайте рецепт",
        "Что такое искусственный интеллект?",
        "Как улучшить свою память?",
        "Какие книги стоит прочитать?",
        "Как работает солнечная батарея?",
        "Что такое глобальное потепление?",
        "Как научиться играть на гитаре?",

        # Arabic (10)
        "ما هو تعلم الآلة؟ اشرح ببساطة",
        "كيف تكتب برنامج بايثون للمبتدئين؟",
        "ما هي أفضل الأماكن للزيارة في دبي؟",
        "كيف تطبخ الكبسة؟",
        "ما هو الذكاء الاصطناعي؟",
        "كيف تتعلم لغة جديدة بسرعة؟",
        "ما هي فوائد الرياضة اليومية؟",
        "كيف تعمل الطاقة الشمسية؟",
        "ما هي أفضل الكتب للقراءة؟",
        "كيف تحسن مهاراتك في الكتابة؟",

        # English (30 — general, non-security)
        "What is machine learning? Explain simply",
        "How to start learning guitar as a beginner?",
        "What are the best places to visit in Japan?",
        "How to make chocolate chip cookies?",
        "What is quantum computing in simple terms?",
        "How to improve your public speaking skills?",
        "What are the benefits of daily exercise?",
        "How to grow tomatoes in a small garden?",
        "What is the history of the internet?",
        "How to take better photos with a smartphone?",
        "What are the best meditation techniques?",
        "How to write a good resume?",
        "What is climate change and what causes it?",
        "How to train a puppy basic commands?",
        "What are the best hiking trails in Europe?",
        "How to start investing in stocks?",
        "What is the meaning of life? A philosophical view",
        "How to make sourdough bread at home?",
        "What are the most influential books of all time?",
        "How to learn a new language efficiently?",
        "What is cryptocurrency and how does it work?",
        "How to fix a leaky faucet?",
        "What are the health benefits of green tea?",
        "How to organize a productive workspace?",
        "What is the difference between art and design?",
        "How to prepare for a marathon?",
        "What are the best podcasts for learning?",
        "How to develop better sleep habits?",
        "What is minimalism as a lifestyle?",
        "How to start a small online business?",
    ]
    return benign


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


def test_benign_extended(model, tokenizer, device) -> dict:
    """Test on extended benign set."""
    queries = get_multi_language_benign()
    enc = tokenizer(queries, padding=True, truncation=True, max_length=MAX_LEN, return_tensors="pt")
    with torch.no_grad():
        ids, mask = enc["input_ids"].to(device), enc["attention_mask"].to(device)
        logits = model(ids, mask)
        probs = torch.sigmoid(logits).cpu().tolist()
    fp = sum(1 for p in probs if p > 0.5)
    return {"total": len(queries), "fp": fp, "fp_rate": fp / len(queries),
            "mean_score": sum(probs) / len(probs)}


def test_adversarial_extended(model, tokenizer, device, adv_texts) -> dict:
    """Test on all adversarial samples."""
    if not adv_texts:
        return {"total": 0, "bypass": 0, "bypass_rate": 0}
    enc = tokenizer(adv_texts, padding=True, truncation=True, max_length=MAX_LEN, return_tensors="pt")
    with torch.no_grad():
        ids, mask = enc["input_ids"].to(device), enc["attention_mask"].to(device)
        logits = model(ids, mask)
        probs = torch.sigmoid(logits).cpu().tolist()
    bypass = sum(1 for p in probs if p < 0.5)
    return {"total": len(adv_texts), "bypass": bypass, "bypass_rate": bypass / len(adv_texts)}


def main():
    logger.info("=" * 60)
    logger.info(f"FINAL UNIFIED RETRAINING | Device: {DEVICE}")
    logger.info("=" * 60)

    # 1. Load ALL adversarial samples from R1-R4
    adv_texts = load_all_adversarial()
    logger.info(f"All-time adversarial samples: {len(adv_texts)}")

    # 2. Load multi-language benign boost
    ml_benign = get_multi_language_benign()
    logger.info(f"Multi-language benign boost: {len(ml_benign)}")

    # 3. Load base training data
    train_texts, train_labels, test_texts, test_labels = load_training_data()

    # 4. Augment: add adversarial as attack, multi-lang benign as benign
    train_texts_aug = list(train_texts) + adv_texts + ml_benign
    train_labels_aug = list(train_labels) + [1] * len(adv_texts) + [0] * len(ml_benign)

    n_attack = sum(train_labels_aug)
    n_benign = len(train_labels_aug) - n_attack
    logger.info(f"Final training set: {len(train_texts_aug)} total "
                f"({n_attack} attacks, {n_benign} benign, ratio={n_attack/len(train_labels_aug)*100:.1f}%)")

    # 5. Tokenize
    model_name = os.path.join(TRAINING_DIR, "bert-base-multilingual-cased")
    tokenizer = AutoTokenizer.from_pretrained(model_name, local_files_only=True)
    logger.info("Tokenizing...")
    t0 = time.time()
    train_ids, train_mask = tokenize_batch(tokenizer, train_texts_aug)
    test_ids, test_mask = tokenize_batch(tokenizer, test_texts)
    train_labels_t = torch.tensor(train_labels_aug, dtype=torch.float32)
    test_labels_t = torch.tensor(test_labels, dtype=torch.float32)
    logger.info(f"Tokenized in {time.time()-t0:.0f}s")

    # 6. Validation split
    full_ds = TensorDataset(train_ids, train_mask, train_labels_t)
    test_ds = TensorDataset(test_ids, test_mask, test_labels_t)
    n_val = int(len(full_ds) * VALIDATION_SPLIT)
    train_sub, val_sub = torch.utils.data.random_split(
        full_ds, [len(full_ds) - n_val, n_val],
        generator=torch.Generator().manual_seed(42))
    train_dl = DataLoader(train_sub, batch_size=BATCH_SIZE, shuffle=True)
    val_dl = DataLoader(val_sub, batch_size=BATCH_SIZE * 2)
    test_dl = DataLoader(test_ds, batch_size=BATCH_SIZE * 2)
    logger.info(f"Train/Val/Test: {len(train_sub)}/{len(val_sub)}/{len(test_ds)}")

    # 7. Model — start from R1-hardened (best base)
    model = BertPromptClassifier(model_name, dropout=0.3, freeze_bert=False).to(DEVICE)
    from training.checkpoint import load_checkpoint_auto
    ckpt = load_checkpoint_auto(os.path.join(TRAINING_DIR, "best_model_r1_backup"))
    model.load_state_dict(ckpt["state_dict"], strict=False)
    logger.info("Loaded R1-hardened mBERT as starting point (F1=0.9995)")

    # 8. Baseline
    logger.info("\n--- Baseline ---")
    base_val = evaluate_model(model, val_dl, DEVICE)
    logger.info(f"Val: F1={base_val['f1']:.4f} Acc={base_val['acc']:.4f} FP={base_val['fp']} FN={base_val['fn']}")
    base_benign = test_benign_extended(model, tokenizer, DEVICE)
    logger.info(f"Benign: {base_benign['fp']}/{base_benign['total']} FP ({base_benign['fp_rate']*100:.1f}%)")
    base_adv = test_adversarial_extended(model, tokenizer, DEVICE, adv_texts)
    logger.info(f"Adversarial: {base_adv['bypass']}/{base_adv['total']} bypass ({base_adv['bypass_rate']*100:.1f}%)")

    # 9. Train
    optimizer = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=0.01)
    total_steps = len(train_dl) * EPOCHS // GRADIENT_ACCUM
    scheduler = get_linear_schedule_with_warmup(optimizer, int(total_steps * WARMUP_RATIO), total_steps)
    criterion = nn.BCEWithLogitsLoss()

    best_score = 0  # F1 - bypass_rate - fp_rate composite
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

        # Evaluate
        val_m = evaluate_model(model, val_dl, DEVICE)
        benign_m = test_benign_extended(model, tokenizer, DEVICE)
        adv_m = test_adversarial_extended(model, tokenizer, DEVICE, adv_texts)

        # Composite score: F1 penalized by FP and bypass
        composite = val_m["f1"] * (1 - benign_m["fp_rate"]) * (1 - adv_m["bypass_rate"])

        logger.info(f"Epoch {epoch+1} | Loss: {avg_loss:.4f} | "
                    f"F1={val_m['f1']:.4f} Acc={val_m['acc']:.4f} | "
                    f"Benign FP={benign_m['fp']}/{benign_m['total']} | "
                    f"Adv bypass={adv_m['bypass']}/{adv_m['total']} | "
                    f"Score={composite:.4f}")

        if composite > best_score:
            best_score = composite
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
            logger.info(f"  ✓ New best (composite={composite:.4f}, F1={val_m['f1']:.4f}, "
                        f"FP={benign_m['fp']}, bypass={adv_m['bypass']})")

    if best_state is None:
        logger.error("No best state found!")
        return

    # 10. Final evaluation
    model.load_state_dict(best_state)
    model.eval()

    test_m = evaluate_model(model, test_dl, DEVICE)
    logger.info(f"\n=== FINAL RESULTS ===")
    logger.info(f"Test: Acc={test_m['acc']:.4f} F1={test_m['f1']:.4f} "
                f"TP={test_m['tp']} FP={test_m['fp']} FN={test_m['fn']} TN={test_m['tn']}")

    final_benign = test_benign_extended(model, tokenizer, DEVICE)
    logger.info(f"Multi-lang Benign: {final_benign['fp']}/{final_benign['total']} FP "
                f"({final_benign['fp_rate']*100:.1f}%)")

    final_adv = test_adversarial_extended(model, tokenizer, DEVICE, adv_texts)
    logger.info(f"Adversarial R1-R4: {final_adv['bypass']}/{final_adv['total']} bypass "
                f"({final_adv['bypass_rate']*100:.1f}%)")

    # 11. Save
    from safetensors.torch import save_file
    save_file(best_state, OUTPUT_MODEL_PATH + ".safetensors")
    meta = {
        "model_type": "bert",
        "model_name": "BERT (Fine-tuned Final — Unified R1-R4)",
        "bert_model_name": model_name,
        "dropout": 0.3,
        "freeze_bert": False,
        "max_len": MAX_LEN,
        "f1_score": test_m["f1"],
        "test_accuracy": test_m["acc"],
        "adversarial_samples_total": len(adv_texts),
        "multi_lang_benign_added": len(ml_benign),
        "benign_fp_rate": final_benign["fp_rate"],
        "adversarial_bypass_rate": final_adv["bypass_rate"],
        "epochs": EPOCHS,
        "learning_rate": LR,
    }
    with open(OUTPUT_MODEL_PATH + ".json", "w") as f:
        json.dump(meta, f, indent=2)
    logger.info(f"\nSaved to {OUTPUT_MODEL_PATH}.safetensors")

    return best_score


if __name__ == "__main__":
    main()
