"""Unit tests for checkpoint.py — safetensors I/O with integrity verification.

Covers: save/load roundtrip, SHA-256 integrity check, legacy pickle refusal,
and error handling.
"""

import json
import os
import tempfile

import pytest
import torch

from training.checkpoint import save_checkpoint, load_checkpoint_auto, _sha256_hex


# ── Helpers ──────────────────────────────────────────────────────────────────


class _DummyModel(torch.nn.Module):
    """Minimal model for testing checkpoint roundtrip."""
    def __init__(self):
        super().__init__()
        self.linear = torch.nn.Linear(10, 2)

    def forward(self, x):
        return self.linear(x)


@pytest.fixture
def dummy_model():
    return _DummyModel()


@pytest.fixture
def temp_base():
    """Create a temporary base path for checkpoint files."""
    fd, path = tempfile.mkstemp(suffix="")
    os.close(fd)
    os.unlink(path)  # Remove the file; we just want the path
    yield path
    # Cleanup any .json/.safetensors/.pt/.pkl files
    for ext in (".json", ".safetensors", ".pt", ".pkl"):
        p = path + ext
        if os.path.exists(p):
            os.unlink(p)


# ── Save / Load Roundtrip ────────────────────────────────────────────────────


class TestRoundtrip:
    """Save and load checkpoints with integrity verification."""

    def test_save_and_load(self, dummy_model, temp_base):
        metadata = {"model_type": "shallow_mlp", "acc": 0.95, "f1": 0.93}
        state_dict = dummy_model.state_dict()
        save_checkpoint(metadata, state_dict, temp_base)

        loaded = load_checkpoint_auto(temp_base)
        assert loaded["model_type"] == "shallow_mlp"
        assert loaded["acc"] == 0.95
        assert "state_dict" in loaded
        # State dict keys should match
        for key in state_dict:
            assert torch.equal(loaded["state_dict"][key], state_dict[key])

    def test_hash_stored_in_metadata(self, dummy_model, temp_base):
        save_checkpoint({"model": "test"}, dummy_model.state_dict(), temp_base)

        with open(temp_base + ".json", "r") as f:
            meta = json.load(f)
        assert "_weights_sha256" in meta
        assert len(meta["_weights_sha256"]) == 64  # SHA-256 hex length

    def test_embedding_model_roundtrip(self, temp_base):
        """Test with embedding model weights (embeddings, LSTM, attention)."""
        from training.embedding_models import BiLSTMAttention
        model = BiLSTMAttention(vocab_size=100, embed_dim=32, lstm_hidden=64,
                                lstm_layers=1, fc_hidden=32, dropout=0.3)
        metadata = {"model_type": "bilstm", "vocab_size": 100, "acc": 0.88}
        save_checkpoint(metadata, model.state_dict(), temp_base)

        loaded = load_checkpoint_auto(temp_base)
        assert loaded["model_type"] == "bilstm"
        assert "state_dict" in loaded


# ── Integrity Verification ───────────────────────────────────────────────────


class TestIntegrity:
    """SHA-256 hash verification."""

    def test_valid_hash_passes(self, dummy_model, temp_base):
        save_checkpoint({"test": True}, dummy_model.state_dict(), temp_base)
        # Should load without error
        result = load_checkpoint_auto(temp_base)
        assert result["test"] is True

    def test_tampered_file_rejected(self, dummy_model, temp_base):
        save_checkpoint({"test": True}, dummy_model.state_dict(), temp_base)

        # Tamper with the safetensors file
        with open(temp_base + ".safetensors", "ab") as f:
            f.write(b"evil_payload")

        with pytest.raises(RuntimeError, match="integrity check FAILED"):
            load_checkpoint_auto(temp_base)

    def test_missing_hash_no_crash(self, dummy_model, temp_base):
        """If metadata has no hash, load should still work (with warning)."""
        save_checkpoint({"test": True}, dummy_model.state_dict(), temp_base)

        # Remove the hash from metadata
        with open(temp_base + ".json", "r") as f:
            meta = json.load(f)
        del meta["_weights_sha256"]
        with open(temp_base + ".json", "w") as f:
            json.dump(meta, f)

        result = load_checkpoint_auto(temp_base)
        assert result["test"] is True


# ── Legacy Pickle Refusal ────────────────────────────────────────────────────


class TestLegacyRefusal:
    """Legacy .pt pickle files are rejected for security."""

    def test_pt_file_refused(self, dummy_model, temp_base):
        """A .pt checkpoint should be refused with a clear error."""
        pt_path = temp_base + ".pt"
        torch.save(dummy_model.state_dict(), pt_path)

        with pytest.raises(RuntimeError, match="Legacy pickle"):
            load_checkpoint_auto(temp_base)


# ── Error Handling ───────────────────────────────────────────────────────────


class TestErrors:
    """Graceful error handling."""

    def test_no_checkpoint_found(self, temp_base):
        with pytest.raises(FileNotFoundError, match="No checkpoint found"):
            load_checkpoint_auto(temp_base)

    def test_safetensors_priority_over_pt(self, dummy_model, temp_base):
        """When both .safetensors and .pt exist, prefer safetensors."""
        # Save a .pt file first
        pt_path = temp_base + ".pt"
        torch.save({"model_type": "old_pickle", "acc": 0.5,
                      "state_dict": dummy_model.state_dict()}, pt_path)

        # Then save safetensors (which should take priority)
        save_checkpoint({"model_type": "new_safe", "acc": 0.99},
                        dummy_model.state_dict(), temp_base)

        loaded = load_checkpoint_auto(temp_base)
        assert loaded["model_type"] == "new_safe"


# ── SHA-256 Utility ──────────────────────────────────────────────────────────


class TestSHA256:
    """File hashing utility."""

    def test_deterministic(self):
        with tempfile.NamedTemporaryFile(mode="wb", delete=False) as f:
            f.write(b"hello world")
            path = f.name
        try:
            h1 = _sha256_hex(path)
            h2 = _sha256_hex(path)
            assert h1 == h2
        finally:
            os.unlink(path)

    def test_different_content_different_hash(self):
        with tempfile.NamedTemporaryFile(mode="wb", delete=False) as f:
            f.write(b"hello")
            path1 = f.name
        with tempfile.NamedTemporaryFile(mode="wb", delete=False) as f:
            f.write(b"world")
            path2 = f.name
        try:
            assert _sha256_hex(path1) != _sha256_hex(path2)
        finally:
            os.unlink(path1)
            os.unlink(path2)
