"""Safe model checkpoint I/O using safetensors with integrity verification.

All weight files are checksummed with SHA-256 on save and verified on load.
Legacy pickle (.pt) checkpoints are REFUSED by default — retrain to migrate.

Format:
  <base_path>.json        — metadata dict (model_type, arch, hyperparams, metrics, _weights_sha256)
  <base_path>.safetensors — state_dict weights (safe tensor format)

Usage:
  save_checkpoint(metadata, state_dict, "training/model_bilstm")
  checkpoint = load_checkpoint_auto("training/model_bilstm")
"""

import hashlib
import json
import os
import logging

logger = logging.getLogger(__name__)


def _sha256_hex(path: str) -> str:
    """Compute SHA-256 hex digest of a file."""
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            sha.update(chunk)
    return sha.hexdigest()


def save_checkpoint(metadata: dict, state_dict: dict, base_path: str) -> None:
    """Save model checkpoint as JSON metadata + safetensors weights.

    The safetensors file is checksummed and the SHA-256 hash stored in
    metadata for integrity verification on load.

    Args:
        metadata: Dict with model configuration (model_type, arch, hyperparams, metrics).
                  Must NOT contain 'state_dict' — weights are saved separately.
        state_dict: PyTorch module state_dict (OrderedDict of tensors).
        base_path: Base file path without extension.
                   Writes to {base_path}.json and {base_path}.safetensors.
    """
    from safetensors.torch import save_file

    json_path = f"{base_path}.json"
    st_path = f"{base_path}.safetensors"

    # Convert tensor values in metadata to plain Python types for JSON
    clean_metadata = {}
    for k, v in metadata.items():
        if hasattr(v, "tolist"):
            clean_metadata[k] = v.item() if hasattr(v, "item") else v.tolist()
        elif isinstance(v, dict):
            clean_metadata[k] = {
                sk: sv.item() if hasattr(sv, "item") else sv
                for sk, sv in v.items()
            }
        else:
            clean_metadata[k] = v

    # Ensure state_dict values are contiguous CPU tensors
    cpu_state_dict = {k: v.contiguous().cpu() for k, v in state_dict.items()}

    # Write safetensors first, then compute hash
    save_file(cpu_state_dict, st_path)
    clean_metadata["_weights_sha256"] = _sha256_hex(st_path)

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(clean_metadata, f, ensure_ascii=False, indent=2)

    logger.info("Checkpoint saved: %s (.json + .safetensors, verified)", base_path)


def load_checkpoint_auto(base_path: str) -> dict:
    """Load model checkpoint with integrity verification.

    Probes for (in preference order):
      1. {base_path}.json + {base_path}.safetensors  — safetensors (safe, verified)
      2. {base_path}.pkl                               — scikit-learn / joblib

    Legacy .pt pickle checkpoints are REFUSED for security.

    Args:
        base_path: Base file path without extension.

    Returns:
        Dict with model metadata. For safetensors format includes 'state_dict'.
        For joblib format includes 'format': 'joblib' and 'path'.

    Raises:
        FileNotFoundError: If no checkpoint format is found.
        RuntimeError: If integrity check fails or legacy pickle is detected.
    """
    json_path = f"{base_path}.json"
    st_path = f"{base_path}.safetensors"
    pkl_path = f"{base_path}.pkl"
    pt_path = f"{base_path}.pt"

    # Format 1: safetensors (preferred, integrity-verified)
    if os.path.exists(json_path) and os.path.exists(st_path):
        logger.info("Loading checkpoint (safetensors): %s", base_path)
        with open(json_path, "r", encoding="utf-8") as f:
            metadata = json.load(f)

        # Verify integrity hash
        expected_hash = metadata.get("_weights_sha256")
        if expected_hash:
            actual_hash = _sha256_hex(st_path)
            if actual_hash != expected_hash:
                raise RuntimeError(
                    f"Weight file integrity check FAILED for {st_path}. "
                    f"Expected SHA-256: {expected_hash[:16]}..., got: {actual_hash[:16]}..."
                )
            logger.info("Weight file integrity verified (SHA-256).")
        else:
            logger.warning("No integrity hash in metadata — skipping verification.")

        from safetensors.torch import load_file
        metadata["state_dict"] = load_file(st_path)
        return metadata

    # Format 2: joblib (scikit-learn models)
    if os.path.exists(pkl_path):
        logger.info("Loading checkpoint (joblib): %s", pkl_path)
        return {"format": "joblib", "path": pkl_path}

    # Format 3: legacy PyTorch pickle — REFUSED
    if os.path.exists(pt_path):
        raise RuntimeError(
            f"Legacy pickle checkpoint found at {pt_path}. "
            "Pickle checkpoints are unsafe (arbitrary code execution risk). "
            "Re-train with: python -m training.train_model"
        )

    raise FileNotFoundError(
        f"No checkpoint found at {base_path} (.json+.safetensors, .pkl, or .pt). "
        "Run: python -m training.train_model"
    )
