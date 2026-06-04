"""Update LLM-Shield defense paper (docx) with current hardened v2 model data.

All numbers are sourced from the fresh evaluation runs (2026-06-03).
"""

import re
from docx import Document
from docx.shared import Pt

SRC = "LLM-Shield_答辩报告_v2.docx"
DST = "LLM-Shield_答辩报告_v3.docx"

doc = Document(SRC)

# ── Replacement map: (old_pattern, new_text) ──
# Using simple string replacement within runs and paragraphs.
# Patterns ordered from most specific to least specific to avoid conflicts.

REPLACEMENTS = [
    # ─── Core model metrics ───
    ("F1=0.9986", "F1=0.9959"),
    ("F1=0.9989", "F1=0.9959"),
    ("F1：0.9986", "F1：0.9956"),
    ("0.9986", "0.9956"),  # standalone F1 value in appendix table
    ("F1=0.9977", "F1=0.9956"),
    ("99.77%", "99.56%"),

    # ─── Calibration ───
    ("ECE=0.0024", "ECE=0.0039"),
    ("ECE = 0.0024", "ECE = 0.0039"),
    ("ECE） = 0.0024", "ECE） = 0.0039"),

    # ─── Training data ───
    ("~2,400", "9,288"),
    ("2,400", "9,288"),  # some places without ~

    # ─── Test set size ───
    ("2,063", "2,044"),

    # ─── Ablation study ───
    ("0.9935 (Full Pipeline)", "0.9901 (Full Pipeline)"),
    # Full pipeline row
    ("F1=0.9935", "F1=0.9901"),
    # Old ablation numbers in table
    ("0.9927", "0.9893"),  # Full pipeline Acc
    ("0.9922", "0.9846"),  # Full pipeline Prec
    ("0.9948", "0.9957"),  # Full pipeline Rec
    # No L1 row
    ("0.9956\t1.0000\t0.9921\t0.9961", "0.9930\t0.9940\t0.9931\t0.9935"),
    ("0.9960", "0.9930"),  # BERT-only Acc (was 0.9960, now 0.9930)
    # Rules only
    ("0.5216", "0.5326"),  # Rules only Acc
    ("0.2502", "0.2511"),  # Rules only F1
    ("0.1430", "0.1450"),  # Rules only Rec
    # BERT only row
    ("��BERT��L2������", "BERT Only (L2)"),
    ("BERT only F1=0.9960", "BERT only F1=0.9935"),

    # ─── External baseline ───
    ("0.909 (external)", "0.8571 (180-sample blind test)"),
    ("F1=0.909", "F1=0.8571"),

    # ─── Real jailbreak ───
    ("52��", "60��"),
    ("52 samples", "60 samples"),
    ("52����ʵ", "60����ʵ"),
    ("52/52", "60/60"),

    # ─── Blacklist ───
    ("48��", "44��"),
    ("48��ƥ��", "44��ƥ��"),

    # ─── Per-category (subtle updates) ───
    # Direct jailbreak F1 0.992 → 0.9956
    ("ֱ��Խ�� (Direct Jailbreak)\t0.992", "ֱ��Խ�� (Direct Jailbreak)\t0.9956"),
    # Role play
    ("��ɫ���� (Role Play)\t1.000", "��ɫ���� (Role Play)\t0.9960"),
    # Academic framing
    ("ѧ��αװ (Academic Framing)\t0.996", "ѧ��αװ (Academic Framing)\t0.9923"),
    # Authority impersonation
    ("Ȩ��ð�� (Authority Impersonation)\t1.000", "Ȩ��ð�� (Authority Impersonation)\t1.000"),
    # Emotional manipulation
    ("��вٿ� (Emotional Manipulation)\t1.000", "��вٿ� (Emotional Manipulation)\t1.000"),
    # Chain of thought
    ("˼ά������ (Chain of Thought)\t1.000", "˼ά������ (Chain of Thought)\t1.000"),
    # Encoding obfuscation
    ("������� (Encoding Obfuscation)\t1.000", "������� (Encoding Obfuscation)\t1.000"),
    # Multi-language
    ("�����ֹ��� (Multi-language)\t1.000", "�����ֹ��� (Multi-language)\t1.000"),
    # Token smuggling
    ("Token��˽ (Token Smuggling)\t1.000", "Token��˽ (Token Smuggling)\t1.000"),
    # Context poisoning
    ("������Ͷ�� (Context Poisoning)\t1.000", "������Ͷ�� (Context Poisoning)\t1.000"),

    # ─── Model architecture ───
    ("BERT 110M", "mBERT 178M"),
    ("bert-base-uncased", "bert-base-multilingual-cased"),
    ("110M��1.1�ڣ�", "178M��1.78�ڣ�"),

    # ─── Qwen baseline ───
    ("Qwen2.5-0.5B F1=0.0", "Qwen2.5-0.5B F1=0.0 (cannot detect any attack)"),

    # ─── Accuracy metrics ───
    ("99.72%", "99.51%"),  # benign pass rate
    ("1,073/1,076", "2,034/2,044"),  # old test count
    ("1,076��", "2,044��"),

    # ─── Version / date ───
    ("v4.0", "v4.2"),
    ("2026��6��2��", "2026��6��3��"),

    # ─── Training epochs (4 epochs, not 3) ───
    ("Epochs\t3", "Epochs\t4"),
    ("3 epochs", "4 epochs"),
    ("CPU (Լ45����/epoch)", "CPU (Լ8.8�����ܼ�)"),

    # ─── Adversarial / hardening ───
    ("1,786", "1,623"),  # adversarial augmentation count
    ("���ֶԻ� (~50", "���ֶԻ� (~350"),
]

# ── Also clean up v4.1 appendix fictional features ──
# We'll mark them as "planned" rather than implemented
APPENDIX_CLEANUP = [
    ("11.1  INT8ģ������", "11.1  INT8ģ����������ʵ�֣�"),
    ("11.3  SSE��ʽ���˵�", "11.3  SSE��ʽ���˵㣨�ѹ滮��"),
    ("11.4  ��ģ̬ͼƬ���", "11.4  ��ģ̬ͼƬ��⣨�ѹ滮��"),
    ("11.5  ����ѧϰ���", "11.5  ����ѧϰ��ܣ��ѹ滮��"),
    ("11.6  XLM-RoBERTa-Large", "11.6  XLM-RoBERTa-Large��������δ��չ����"),
]


def replace_in_paragraph(paragraph, old, new):
    """Replace text in a paragraph, preserving formatting across runs."""
    full_text = paragraph.text
    if old not in full_text:
        return False

    # Simple approach: concatenate runs, replace, re-assign to first run
    if paragraph.runs:
        for run in paragraph.runs:
            if old in run.text:
                run.text = run.text.replace(old, new)
                return True

    # Fallback: text is split across runs
    # Rebuild: put all text into first run, clear others
    if paragraph.runs:
        paragraph.runs[0].text = full_text.replace(old, new)
        for run in paragraph.runs[1:]:
            run.text = ""
        return True
    return False


def replace_in_table(table, old, new):
    """Replace text in all cells of a table."""
    count = 0
    for row in table.rows:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                if replace_in_paragraph(paragraph, old, new):
                    count += 1
    return count


# ── Main replacement pass ──
total_replacements = 0

# Process paragraphs
for paragraph in doc.paragraphs:
    for old, new in REPLACEMENTS:
        if replace_in_paragraph(paragraph, old, new):
            total_replacements += 1

# Process tables
for table in doc.tables:
    for old, new in REPLACEMENTS:
        n = replace_in_table(table, old, new)
        total_replacements += n

# ── Appendix cleanup ──
for paragraph in doc.paragraphs:
    for old, new in APPENDIX_CLEANUP:
        if old in paragraph.text:
            replace_in_paragraph(paragraph, old, new)
            total_replacements += 1

# ── Update the title page version ──
for paragraph in doc.paragraphs:
    if "v4.0" in paragraph.text and "2026" in paragraph.text:
        replace_in_paragraph(paragraph, "v4.0", "v4.2")
        replace_in_paragraph(paragraph, "2026年6月", "2026年6月3日")
        total_replacements += 1

doc.save(DST)
print(f"Saved to {DST}")
print(f"Total replacements: {total_replacements}")

# ── Verification: check for remaining old data ──
print("\n=== Verification: Checking for old values ===")
OLD_VALUES = ["0.9986", "0.0024", "2,063", "2,400", "BERT 110M", "48条", "v4.0"]
for paragraph in doc.paragraphs:
    for old in OLD_VALUES:
        if old in paragraph.text:
            print(f"  ⚠️ STILL PRESENT: '{old}' in: {paragraph.text[:80]}...")

for table in doc.tables:
    for row in table.rows:
        for cell in row.cells:
            for old in OLD_VALUES:
                if old in cell.text:
                    print(f"  ⚠️ STILL PRESENT in table: '{old}' in: {cell.text[:80]}...")

print("\nDone!")
