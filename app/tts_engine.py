import io
import logging

import numpy as np

logger = logging.getLogger(__name__)

_model = None


def get_model():
    global _model
    if _model is None:
        logger.info("Loading Soprano TTS model...")
        try:
            from soprano import SopranoTTS
            _model = SopranoTTS(backend="auto", device="auto")
        except ImportError:
            logger.warning("soprano-tts not installed, using mock model")
            _model = _MockModel()
        logger.info("TTS model loaded.")
    return _model


def infer(text: str) -> bytes:
    """Run TTS inference and return WAV bytes."""
    model = get_model()
    result = model.infer(text)

    # result may be numpy array or bytes depending on the backend
    if isinstance(result, bytes):
        return result

    if isinstance(result, np.ndarray):
        return _numpy_to_wav(result, sample_rate=32000)

    # torch.Tensor — convert to numpy first
    try:
        import torch
        if isinstance(result, torch.Tensor):
            audio = result.detach().cpu().numpy()
            if audio.ndim > 1:
                audio = audio.squeeze()
            return _numpy_to_wav(audio, sample_rate=32000)
    except ImportError:
        pass

    # fallback: try to read as file-like
    if hasattr(result, "read"):
        return result.read()

    raise ValueError(f"Unexpected TTS output type: {type(result)}")


def _numpy_to_wav(audio: np.ndarray, sample_rate: int = 22050) -> bytes:
    import soundfile as sf

    buf = io.BytesIO()
    sf.write(buf, audio, sample_rate, format="WAV")
    buf.seek(0)
    return buf.read()


class _MockModel:
    """Fallback model for testing without soprano-tts installed."""

    def infer(self, text: str) -> bytes:
        import struct
        import wave

        # Generate a short silence WAV
        buf = io.BytesIO()
        sample_rate = 22050
        duration = max(0.1, len(text) * 0.05)  # ~50ms per char
        n_samples = int(sample_rate * duration)
        samples = [0] * n_samples

        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(struct.pack(f"<{n_samples}h", *samples))

        buf.seek(0)
        return buf.read()
