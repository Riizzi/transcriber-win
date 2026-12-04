"""Transcrição com faster-whisper (CTranslate2) — roda em Windows, CPU ou GPU NVIDIA."""

import threading

import numpy as np

from .config import BASE_DIR, cfg

SAMPLE_RATE = 16000

_models: dict = {}
_lock = threading.Lock()
state = {"loaded": False, "loading": False, "error": None, "device": None, "model": None}


def _resolve_device():
    dev = cfg.get("transcricao", "dispositivo", "cpu").lower()
    if dev in ("cpu", "cuda"):
        return dev
    try:
        import ctranslate2

        return "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    except Exception:  # noqa: BLE001
        return "cpu"


def _resolve_name(name: str) -> str:
    """Aceita nome do modelo (small, large-v3-turbo) ou pasta com o modelo baixado à mão.
    Procura também em modelos/<nome> dentro da pasta do programa."""
    for cand in (BASE_DIR / name, BASE_DIR / "modelos" / name):
        if (cand / "model.bin").exists():
            return str(cand)
    return name


def _build(name: str):
    from faster_whisper import WhisperModel

    name = _resolve_name(name)

    device = _resolve_device()
    compute = cfg.get("transcricao", "precisao", "int8")
    if device == "cuda":
        try:
            m = WhisperModel(name, device="cuda", compute_type="float16" if compute == "int8" else compute)
            # aquece: se faltar cuDNN/cuBLAS, falha aqui e caímos para CPU
            list(m.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), language="pt")[0])
            return m, "cuda"
        except Exception:  # noqa: BLE001
            device = "cpu"
    ct = compute if compute != "float16" else "int8"
    try:
        return WhisperModel(name, device="cpu", compute_type=ct), "cpu"
    except Exception as online_err:  # noqa: BLE001 — sem internet/proxy: tenta o modelo já baixado
        try:
            return WhisperModel(name, device="cpu", compute_type=ct, local_files_only=True), "cpu"
        except Exception:  # noqa: BLE001
            raise RuntimeError(
                f"não consegui baixar o modelo '{name}' ({str(online_err)[:120]}). "
                "Veja no README como baixar pelo navegador."
            ) from online_err


def get_model(kind: str = "main"):
    """kind = main (arquivos) | live (ao vivo)."""
    name = cfg.get("transcricao", "modelo" if kind == "main" else "modelo_ao_vivo", "small")
    with _lock:
        if name not in _models:
            model, device = _build(name)
            _models[name] = model
            state["device"] = device
        return _models[name]


def load_main_model():
    if state["loaded"] or state["loading"]:
        return
    state["loading"] = True
    state["model"] = cfg.get("transcricao", "modelo", "large-v3-turbo")
    try:
        get_model("main")
        state["loaded"] = True
    except Exception as exc:  # noqa: BLE001
        state["error"] = str(exc)
    finally:
        state["loading"] = False


def _opts(language):
    o = {"beam_size": 5, "vad_filter": True, "condition_on_previous_text": False}
    if language and language != "auto":
        o["language"] = language
    return o


def transcribe_file(path_or_array, language="auto", progress=None):
    """Transcreve um arquivo inteiro. progress(fração 0..1) é chamado a cada trecho."""
    model = get_model("main")
    audio = decode(path_or_array) if isinstance(path_or_array, str) else path_or_array
    segments, info = model.transcribe(audio, **_opts(language))
    out = []
    for seg in segments:
        out.append({"start": seg.start, "end": seg.end, "text": seg.text.strip()})
        if progress and info.duration:
            progress(min(seg.end / info.duration, 0.999))
    text = " ".join(s["text"] for s in out).strip()
    return {"text": text, "segments": out, "language": info.language, "duration": info.duration}


def transcribe_window(pcm: np.ndarray, language="auto", prompt=None) -> str:
    """Transcreve uma janela curta (modo ao vivo) com o modelo rápido."""
    model = get_model("live")
    o = _opts(language)
    o["beam_size"] = 1
    o["vad_filter"] = False  # já filtramos silêncio por energia
    if prompt:
        o["initial_prompt"] = prompt
    segments, _ = model.transcribe(pcm, **o)
    return " ".join(s.text.strip() for s in segments).strip()


def decode(path: str) -> np.ndarray:
    """Decodifica qualquer áudio/vídeo para PCM 16 kHz mono float32 com PyAV.

    Feito aqui (e não com faster_whisper.decode_audio) porque versões novas do
    PyAV removeram o parâmetro metadata_errors que o faster-whisper usa."""
    import av

    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    chunks = []
    try:
        container = av.open(path, mode="r", metadata_errors="ignore")
    except TypeError:
        container = av.open(path, mode="r")
    with container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise RuntimeError("O arquivo não tem faixa de áudio.")
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):  # esvazia o buffer do resampler
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


# --------------------------------------------------------------- legendas ---

def fmt_ts(seconds: float, sep: str = ",") -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def to_srt(segments) -> str:
    return "\n".join(
        f"{i}\n{fmt_ts(s['start'])} --> {fmt_ts(s['end'])}\n{s['text']}\n"
        for i, s in enumerate(segments, 1)
    )


def to_timestamped(segments) -> str:
    """Texto com marcação [hh:mm:ss] a cada trecho — ajuda o LLM a situar a discussão."""
    return "\n".join(f"[{fmt_ts(s['start'])[:8]}] {s['text']}" for s in segments)
