"""Captura de áudio no Windows via WASAPI (PyAudioWPatch).

- "system": loopback da saída padrão (tudo que toca no PC: Teams, Meet, Zoom, vídeos)
- "mic":    microfone padrão
- "both":   os dois, mixados

Não precisa de driver virtual (o equivalente ao BlackHole do Mac): o próprio
WASAPI do Windows entrega o áudio da saída em modo loopback.
"""

import threading
import time
import wave
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000


class Timeline:
    """Buffer alinhado pelo relógio. Se uma fonte para de mandar dados
    (o loopback do Windows fica mudo quando nada está tocando), o trecho
    fica com silêncio e as fontes continuam sincronizadas."""

    def __init__(self, t0: float):
        self.t0 = t0
        self.buf = np.zeros(SAMPLE_RATE * 120, dtype=np.int16)
        self.pos = 0
        self.lock = threading.Lock()

    def write(self, samples: np.ndarray, t_end: float):
        n = len(samples)
        end = int((t_end - self.t0) * SAMPLE_RATE)
        start = max(self.pos, end - n)
        with self.lock:
            need = start + n
            if need > len(self.buf):
                new = np.zeros(max(need, len(self.buf) * 2), dtype=np.int16)
                new[: len(self.buf)] = self.buf
                self.buf = new
            self.buf[start:need] = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
            self.pos = need

    def read(self, start: int, end: int) -> np.ndarray:
        with self.lock:
            out = np.zeros(max(0, end - start), dtype=np.float32)
            hi = min(end, len(self.buf))
            if hi > start:
                out[: hi - start] = self.buf[start:hi].astype(np.float32) / 32767
            return out


def _to_mono_16k(data: bytes, channels: int, rate: int) -> np.ndarray:
    x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768
    if channels > 1:
        x = x[: len(x) // channels * channels].reshape(-1, channels).mean(axis=1)
    if rate == SAMPLE_RATE:
        return x
    if rate % SAMPLE_RATE == 0:  # 48000 -> fator 3, média = filtro passa-baixa simples
        f = rate // SAMPLE_RATE
        return x[: len(x) // f * f].reshape(-1, f).mean(axis=1)
    n_out = int(len(x) * SAMPLE_RATE / rate)
    return np.interp(np.linspace(0, len(x) - 1, n_out), np.arange(len(x)), x).astype(np.float32)


def _pyaudio():
    try:
        import pyaudiowpatch as pyaudio
    except ImportError as exc:
        raise RuntimeError(
            "Captura de áudio indisponível: o pacote PyAudioWPatch só existe no Windows. "
            "Rode o instalar.bat novamente."
        ) from exc
    return pyaudio


def list_devices() -> dict:
    pyaudio = _pyaudio()
    p = pyaudio.PyAudio()
    try:
        wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        out = p.get_device_info_by_index(wasapi["defaultOutputDevice"])["name"]
        inp = p.get_device_info_by_index(wasapi["defaultInputDevice"])["name"]
        return {"saida": out, "microfone": inp}
    finally:
        p.terminate()


def _find_device(p, pyaudio, kind: str) -> dict:
    wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
    if kind == "mic":
        return p.get_device_info_by_index(wasapi["defaultInputDevice"])
    try:
        return p.get_default_wasapi_loopback()
    except Exception:  # noqa: BLE001 — versões antigas
        speakers = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
        for lb in p.get_loopback_device_info_generator():
            if speakers["name"] in lb["name"]:
                return lb
    raise RuntimeError("Não encontrei o dispositivo de loopback da saída de áudio padrão.")


class Recorder:
    """Grava uma ou duas fontes e expõe o áudio mixado em 16 kHz."""

    LATENCY_S = 0.4  # margem para os últimos blocos chegarem

    def __init__(self, source: str):
        self.source = source
        self.t0 = time.monotonic()
        self.timelines: list[Timeline] = []
        self._streams = []
        self._pa = None

    def start(self):
        pyaudio = _pyaudio()
        self._pa = pyaudio.PyAudio()
        kinds = {"system": ["system"], "mic": ["mic"], "both": ["system", "mic"]}[self.source]
        try:
            for kind in kinds:
                dev = _find_device(self._pa, pyaudio, kind)
                ch = max(1, int(dev["maxInputChannels"]))
                rate = int(dev["defaultSampleRate"])
                tl = Timeline(self.t0)
                self.timelines.append(tl)

                def cb(data, frames, info, status, tl=tl, ch=ch, rate=rate):
                    tl.write(_to_mono_16k(data, ch, rate), time.monotonic())
                    return (None, pyaudio.paContinue)

                stream = self._pa.open(
                    format=pyaudio.paInt16, channels=ch, rate=rate, input=True,
                    input_device_index=dev["index"], frames_per_buffer=int(rate * 0.1),
                    stream_callback=cb,
                )
                stream.start_stream()
                self._streams.append(stream)
        except Exception:
            self.stop()
            raise

    def available(self) -> int:
        """Quantas amostras já podem ser lidas com segurança."""
        return max(0, int((time.monotonic() - self.t0 - self.LATENCY_S) * SAMPLE_RATE))

    def read(self, start: int, end: int) -> np.ndarray:
        parts = [tl.read(start, end) for tl in self.timelines]
        if not parts:
            return np.zeros(0, dtype=np.float32)
        return np.clip(np.sum(parts, axis=0), -1, 1).astype(np.float32)

    def stop(self):
        for s in self._streams:
            try:
                s.stop_stream()
                s.close()
            except Exception:  # noqa: BLE001
                pass
        self._streams = []
        if self._pa:
            self._pa.terminate()
            self._pa = None

    def save_wav(self, path: Path) -> Path:
        end = max((tl.pos for tl in self.timelines), default=0)
        pcm = self.read(0, end)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes((pcm * 32767).astype(np.int16).tobytes())
        return path
