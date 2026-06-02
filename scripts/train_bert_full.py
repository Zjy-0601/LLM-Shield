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

# ── Redirect all output to log file ──
# Background processes lose their console connection, causing writes to the
# original stdout/stderr to block or fail silently.  We redirect everything
# to a line-buffered log file to avoid this deadlock.
_log_fh = open(_LOG_PATH, "w", encoding="utf-8", buffering=1)

class _FileAndConsole:
    """Write to both the log file and (if available) the console.
    If the console fd is broken (background process), writes to it are
    silently discarded rather than blocking. """
    def __init__(self, console, log_fh):
        self._console = console
        self._log_fh = log_fh
        self._console_ok = True
    def write(self, data):
        self._log_fh.write(data)
        self._log_fh.flush()
        if self._console_ok:
            try:
                self._console.write(data)
                self._console.flush()
            except (OSError, ValueError, BlockingIOError):
                self._console_ok = False  # console is gone, stop trying
    def flush(self):
        self._log_fh.flush()
    def isatty(self):
        return False

sys.stdout = _FileAndConsole(sys.stdout, _log_fh)
sys.stderr = _FileAndConsole(sys.stderr, _log_fh)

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
