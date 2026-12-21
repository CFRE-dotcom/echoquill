"""Local speech-to-text using faster-whisper (free, offline, open source).

Model sizes are the "speed settings": tiny/base are near-instant, small/medium
are more accurate, large-v3 is the most accurate with 99-language support.
Models download automatically the first time they're used, then run offline.
"""

import threading

import numpy as np


def _cuda_present() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class Transcriber:
    def __init__(self, model_size: str = "base"):
        self.model_size = model_size
        self._model = None
        self.device = "auto"   # "cuda" or "cpu" once loaded
        self._lock = threading.Lock()

    def load(self):
        """Load (or reload) the model. Called lazily on first transcription.
        Uses the NVIDIA GPU if one is present AND works; otherwise the CPU.
        The GPU is proven with a tiny warm-up run, so a missing/unusable GPU
        never breaks dictation - it just falls back to CPU."""
        from faster_whisper import WhisperModel
        with self._lock:
            if self._model is None:
                if self.device != "cpu" and _cuda_present():
                    try:
                        m = WhisperModel(
                            self.model_size, device="cuda", compute_type="int8"
                        )
                        segs, _ = m.transcribe(
                            np.zeros(16000, dtype=np.float32),
                            vad_filter=False, beam_size=1,
                        )
                        list(segs)  # forces the GPU libraries to load now
                        self._model = m
                        self.device = "cuda"
                        return self._model
                    except Exception:
                        pass  # GPU missing pieces -> CPU below
                self._model = WhisperModel(
                    self.model_size, device="cpu", compute_type="int8"
                )
                self.device = "cpu"
        return self._model

    def _run(self, fn):
        """Run fn(model). If the GPU fails mid-use, switch to CPU and retry."""
        model = self.load()
        try:
            with self._lock:
                return fn(model)
        except Exception:
            if self.device != "cuda":
                raise
            with self._lock:
                self._model = None
                self.device = "cpu"  # stay on CPU for this session
            model = self.load()
            with self._lock:
                return fn(model)

    def set_model(self, model_size: str):
        if model_size != self.model_size:
            with self._lock:
                self.model_size = model_size
                self._model = None  # reload lazily with the new size

    def transcribe_command(self, audio: np.ndarray, vocab_hint: str) -> str:
        """Tuned for short spoken commands: primes the model with the actual
        command vocabulary and uses beam search (cheap on 1-3s of audio).
        This is what makes "open chrome" land reliably."""
        if audio is None or len(audio) < 1600:
            return ""
        def go(model):
            segments, _info = model.transcribe(
                audio,
                language="en",
                initial_prompt=vocab_hint,
                beam_size=5,
                temperature=0.0,
                vad_filter=True,
                condition_on_previous_text=False,
            )
            return " ".join(seg.text.strip() for seg in segments).strip()
        return self._run(go)

    def transcribe(self, audio: np.ndarray, language: str = "auto") -> str:
        if audio is None or len(audio) < 1600:  # <0.1s of audio
            return ""
        lang = None if language in ("", "auto") else language

        def go(model):
            segments, _info = model.transcribe(
                audio,
                language=lang,
                vad_filter=True,           # skip silence for speed
                beam_size=1,               # greedy = fastest; accuracy comes from model size
                condition_on_previous_text=False,
            )
            return " ".join(seg.text.strip() for seg in segments).strip()
        return self._run(go)
