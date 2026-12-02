"""Tests for classifiers."""

import importlib.util
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from soundtrackid.models import AudioChunk


class TestHuggingFaceClassifier:
    """Tests for HuggingFaceClassifier with mocked dependencies."""

    @pytest.fixture
    def mock_classifier(self):
        """Create a HuggingFaceClassifier with mocked internals."""
        from soundtrackid.classifiers import HuggingFaceClassifier

        # Create instance without calling __init__
        classifier = HuggingFaceClassifier.__new__(HuggingFaceClassifier)

        # Set up mock torch
        mock_torch = MagicMock()
        mock_torch.no_grad.return_value.__enter__ = MagicMock()
        mock_torch.no_grad.return_value.__exit__ = MagicMock()

        # Set required attributes
        classifier.model_id = "test-model"
        classifier.device = "cpu"
        classifier._torch = mock_torch

        # Mock processor
        classifier.processor = MagicMock()
        classifier.processor.sampling_rate = 16000

        # Mock model
        classifier.model = MagicMock()

        return classifier, mock_torch

    def test_classify_returns_the_probability_of_each_class(self, mock_classifier):
        """Which classes are music, and whether enough, is the run's call (its
        music labels and threshold)."""
        classifier, mock_torch = mock_classifier

        # Set up mock inputs
        mock_inputs = {"input_values": MagicMock()}
        mock_inputs["input_values"].to = MagicMock(return_value=MagicMock())
        classifier.processor.return_value = mock_inputs

        # Set up softmax to return the probabilities of three classes
        expected = np.array([0.8, 0.15, 0.05], dtype=np.float32)
        mock_probs = MagicMock()
        mock_probs.__getitem__.return_value.cpu.return_value.numpy.return_value = (
            expected
        )
        mock_torch.softmax.return_value = mock_probs

        # Mock _resample
        classifier._resample = MagicMock(side_effect=lambda a, o, t: a)

        chunk = AudioChunk(
            data=np.zeros(16000, dtype=np.float32),
            start_time=0.0,
            end_time=1.0,
            sample_rate=16000,
        )

        probs = classifier.classify(chunk)

        assert probs is expected
        mock_probs.__getitem__.assert_called_once_with(0)

    def test_resample_same_rate(self, mock_classifier):
        """Test _resample returns audio unchanged when rates match."""
        classifier, _ = mock_classifier
        audio = np.ones(1000, dtype=np.float32)

        # Call the actual _resample method from the class
        from soundtrackid.classifiers import HuggingFaceClassifier

        result = HuggingFaceClassifier._resample(classifier, audio, 16000, 16000)

        assert result is audio

    def test_resample_different_rate(self, mock_classifier):
        """Test _resample calls librosa when rates differ."""
        classifier, _ = mock_classifier
        audio = np.ones(1000, dtype=np.float32)

        with patch("librosa.resample") as mock_resample:
            mock_resample.return_value = np.ones(500, dtype=np.float32)

            from soundtrackid.classifiers import HuggingFaceClassifier

            result = HuggingFaceClassifier._resample(classifier, audio, 32000, 16000)

            mock_resample.assert_called_once_with(audio, orig_sr=32000, target_sr=16000)
            assert len(result) == 500


@pytest.mark.skipif(
    importlib.util.find_spec("torch") is None, reason="torch not installed"
)
class TestHuggingFaceClassifierIntegration:
    """Integration tests that require actual HF dependencies."""

    def test_real_model_loading(self):
        """Test loading real model (skipped in CI)."""
        from soundtrackid.classifiers import HuggingFaceClassifier

        classifier = HuggingFaceClassifier()
        assert classifier.model is not None
        assert "Music" in classifier.labels

    def test_classify_real_audio(self):
        """Test classification of 10 s of audio with the real model."""
        from soundtrackid.classifiers import HuggingFaceClassifier

        # A 440 Hz tone; the checks below don't depend on what the audio is
        sr = 16000
        t = np.arange(10 * sr) / sr
        audio = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)

        classifier = HuggingFaceClassifier()

        chunk = AudioChunk(
            data=audio,
            start_time=60.0,
            end_time=70.0,
            sample_rate=sr,
        )

        probs = classifier.classify(chunk)

        assert len(probs) == len(classifier.labels)
        assert probs.sum() == pytest.approx(1.0, abs=1e-4)


def test_the_onnx_export_is_used_unless_hf_is_asked_for_or_it_is_missing(
    tmp_path, monkeypatch
):
    """The app's and the CLI's classifier, from source."""
    from soundtrackid import classifiers, paths

    built = []
    monkeypatch.setattr(
        classifiers,
        "OnnxClassifier",
        lambda model_dir: built.append(("onnx", model_dir)),
    )
    monkeypatch.setattr(
        classifiers,
        "HuggingFaceClassifier",
        lambda: built.append(("hf",)),
    )
    monkeypatch.setattr(paths, "MODEL_DIR", tmp_path)

    classifiers.load_classifier(hf=False)
    classifiers.load_classifier(hf=True)
    monkeypatch.setattr(paths, "MODEL_DIR", tmp_path / "not exported")
    classifiers.load_classifier(hf=False)

    assert built == [("onnx", str(tmp_path)), ("hf",), ("hf",)]
