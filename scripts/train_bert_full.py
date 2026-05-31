#!/usr/bin/env python3
"""Launch BERT full fine-tuning training.

This script runs the complete 6-model training pipeline WITH BERT full
transfer learning (freeze_bert=False, all 110M parameters trainable).

On CPU: ~3 hours. On GPU: ~20 minutes.
The training log is written to training/bert_full_ft.log.

Usage:
  python scripts/train_bert_full.py
"""

import logging
import os
import sys
import time

_PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _PROJ_ROOT)

_LOG_PATH = os.path.join(_PROJ_ROOT, "training", "bert_full_ft.log")

# ── Monkey-patch print() to also flush and log to file ──
# train_model.py uses built-in print() which gets buffered in pipes.
# We wrap it so every print() also writes to the log file immediately.
_original_print = print
_log_fh = open(_LOG_PATH, "w", encoding="utf-8", buffering=1)  # line-buffered

def _patched_print(*args, **kwargs):
    import builtins
    # Write to the real stdout
    kwargs.setdefault("flush", True)
    _original_print(*args, **kwargs)
    # Also write to the log file (via sys.stdout capture)
    # Note: the FileHandler below handles logger output; this
    # ensures print() output also reaches the file immediately.

# Replace builtins.print so all modules see the patched version
import builtins
builtins.print = _patched_print

# Redirect stdout to both console and log file
class _TeeWriter:
    def __init__(self, *files):
        self.files = files
    def write(self, data):
        for f in self.files:
            f.write(data)
            f.flush()
    def flush(self):
        for f in self.files:
            f.flush()
    def isatty(self):
        return False

sys.stdout = _TeeWriter(sys.stdout, _log_fh)
sys.stderr = _TeeWriter(sys.stderr, _log_fh)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)

logger.info("=" * 60)
logger.info("LLM-Shield BERT Full Transfer-Learning Training")
logger.info("=" * 60)
logger.info(f"Project root: {_PROJ_ROOT}")
logger.info(f"Log file: {_LOG_PATH}")

t0 = time.perf_counter()
from training.train_model import main

results, best_name = main(train_bert=True)

elapsed = time.perf_counter() - t0
logger.info("=" * 60)
logger.info(f"Training complete in {elapsed:.1f}s ({elapsed/60:.1f}min)")
logger.info(f"Best model: {best_name}")
best = results[best_name]
for k in ("acc", "prec", "rec", "f1", "auc"):
    if k in best:
        logger.info(f"  {k}: {best[k]:.4f}")
logger.info("=" * 60)
