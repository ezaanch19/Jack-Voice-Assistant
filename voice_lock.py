"""
Voice lock: Jack only responds to the owner's voice.

Uses the WeSpeaker ResNet34 speaker-embedding model (assets/voxceleb_resnet34_LM.onnx, CC BY 4.0,
https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM). Each phrase becomes a 256-number
"voice print"; it is compared with the owner's saved print (cosine similarity).
"""

import json
import os
import sys

import numpy as np

SAMPLE_RATE = 16000
MODEL_FILE = "voxceleb_resnet34_LM.onnx"
MIN_SECONDS = 0.8          # shorter clips give unreliable voice prints


def _model_path():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", MODEL_FILE)


# ----------------------------------------------------------------------------- features
def _mel_banks(num_bins=80, n_fft=512, sr=SAMPLE_RATE, low=20.0, high=None):
    """Kaldi-style triangular mel filterbank, shape (num_bins, n_fft // 2)."""
    high = high or sr / 2
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)
    lo, hi = mel(low), mel(high)
    delta = (hi - lo) / (num_bins + 1)
    fft_mels = mel(np.arange(n_fft // 2) * sr / n_fft)
    banks = np.zeros((num_bins, n_fft // 2), dtype=np.float32)
    for b in range(num_bins):
        left, center, right = lo + b * delta, lo + (b + 1) * delta, lo + (b + 2) * delta
        up = (fft_mels - left) / (center - left)
        down = (right - fft_mels) / (right - center)
        banks[b] = np.maximum(0.0, np.minimum(up, down))
    return banks


_BANKS = None


def fbank(samples):
    """80-dim log mel filterbank (Kaldi defaults: 25 ms frames, 10 ms shift, povey window),
    mean-normalised over time. `samples` are int16-range floats at 16 kHz."""
    global _BANKS
    if _BANKS is None:
        _BANKS = _mel_banks()
    frame_len, shift, n_fft = 400, 160, 512
    if len(samples) < frame_len:
        return None
    n = 1 + (len(samples) - frame_len) // shift
    idx = np.arange(frame_len)[None, :] + shift * np.arange(n)[:, None]
    frames = samples[idx].astype(np.float64)
    frames -= frames.mean(axis=1, keepdims=True)                                  # remove DC
    frames = np.concatenate([frames[:, :1] * (1 - 0.97), frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1)
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame_len) / (frame_len - 1))) ** 0.85  # povey
    spectrum = np.abs(np.fft.rfft(frames * window, n=n_fft)) ** 2
    feats = np.log(np.maximum(spectrum[:, :n_fft // 2] @ _BANKS.T, np.finfo(np.float32).eps))
    feats -= feats.mean(axis=0, keepdims=True)                                     # CMN
    return feats.astype(np.float32)


# ----------------------------------------------------------------------------- voice lock
class VoiceLock:
    def __init__(self, data_dir, threshold=0.45):
        self.data_dir = data_dir
        self.profile_path = os.path.join(data_dir, "voice_profile.json")
        self.threshold = threshold
        self.session = None
        self.profile = None
        self._updates = 0
        self.load()

    @staticmethod
    def model_available():
        return os.path.isfile(_model_path())

    @property
    def trained(self):
        return self.profile is not None

    def _session(self):
        if self.session is None:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            self.session = ort.InferenceSession(_model_path(), opts, providers=["CPUExecutionProvider"])
        return self.session

    def embed_samples(self, samples):
        """Voice print (unit vector) for int16 samples at 16 kHz, or None if too short/quiet."""
        samples = np.asarray(samples, dtype=np.float32)
        if len(samples) < MIN_SECONDS * SAMPLE_RATE or np.abs(samples).max() < 300:
            return None
        feats = fbank(samples)
        if feats is None:
            return None
        s = self._session()
        emb = s.run(None, {s.get_inputs()[0].name: feats[None, :, :]})[0][0]
        norm = np.linalg.norm(emb)
        return emb / norm if norm else None

    def embed_audio(self, audio):
        """Voice print from a speech_recognition AudioData."""
        raw = audio.get_raw_data(convert_rate=SAMPLE_RATE, convert_width=2)
        return self.embed_samples(np.frombuffer(raw, dtype=np.int16))

    def score(self, emb):
        return float(np.dot(self.profile, emb)) if self.trained and emb is not None else 0.0

    def check(self, audio):
        """Returns (accepted, score). Unknown when not trained: accept everything."""
        if not self.trained:
            return True, 1.0
        emb = self.embed_audio(audio)
        if emb is None:
            return False, 0.0  # too short to tell: ignore
        sc = self.score(emb)
        ok = sc >= self.threshold
        if ok and sc >= self.threshold + 0.12:
            self._adapt(emb)   # clearly you: keep learning your voice automatically
        return ok, sc

    # ------------------------------------------------------------------ profile
    def train(self, embeddings):
        embs = [e for e in embeddings if e is not None]
        if len(embs) < 3:
            return False
        mean = np.mean(embs, axis=0)
        self.profile = mean / np.linalg.norm(mean)
        self.save()
        return True

    def _adapt(self, emb):
        mean = 0.95 * self.profile + 0.05 * emb
        self.profile = mean / np.linalg.norm(mean)
        self._updates += 1
        if self._updates % 5 == 0:
            self.save()

    def forget(self):
        self.profile = None
        try:
            os.remove(self.profile_path)
        except OSError:
            pass

    def load(self):
        try:
            with open(self.profile_path, encoding="utf-8") as f:
                self.profile = np.asarray(json.load(f)["profile"], dtype=np.float32)
        except (OSError, ValueError, KeyError):
            self.profile = None

    def save(self):
        os.makedirs(self.data_dir, exist_ok=True)
        with open(self.profile_path, "w", encoding="utf-8") as f:
            json.dump({"model": MODEL_FILE, "profile": [round(float(x), 6) for x in self.profile]}, f)
