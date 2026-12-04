"""Transcritor de Atas — versão Windows.

Transcreve reuniões (arquivo, YouTube ou ao vivo: áudio do PC e/ou microfone),
redige a ata com um modelo de linguagem e envia por e-mail.

Baseado em https://github.com/alexandre-amaral/transcriber (MIT).
Uso: python server.py   (ou iniciar.bat)
"""

import asyncio
import warnings
import json
import shutil
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

warnings.filterwarnings("ignore", category=DeprecationWarning)

from core import ata as ata_mod
from core import emailer, transcribe
from core.config import BASE_DIR, cfg

TMP_DIR = BASE_DIR / "tmp"
TMP_DIR.mkdir(exist_ok=True)
SR = transcribe.SAMPLE_RATE

app = FastAPI(title="Transcritor de Atas")


def _cleanup_tmp(max_age_h=24):
    cutoff = time.time() - max_age_h * 3600
    for f in TMP_DIR.iterdir():
        if f.name != ".gitkeep" and f.stat().st_mtime < cutoff:
            shutil.rmtree(f, ignore_errors=True) if f.is_dir() else f.unlink(missing_ok=True)


@app.on_event("startup")
async def _startup():
    _cleanup_tmp()
    threading.Thread(target=transcribe.load_main_model, daemon=True).start()


@app.get("/api/status")
async def status():
    cfg.reload()
    provider = cfg.get("ata", "provedor")
    return {
        **transcribe.state,
        "idioma": cfg.get("transcricao", "idioma_padrao", "pt"),
        "llm": {"provedor": provider, "modelo": cfg.get("ata", "modelo"),
                "configurado": bool(cfg.get("ata", "chave_api")) or provider == "openai"},
        "email": {"metodo": emailer.metodo(),
                  "destinatarios": cfg.get("email", "destinatarios"),
                  "enviar_direto": cfg.getbool("email", "enviar_direto")},
        "pasta_saida": str(cfg.output_dir()),
    }


# ------------------------------------------------------------------- jobs ---
# Transcrições longas em CPU levam minutos; rodam em segundo plano e a
# interface consulta o progresso.

JOBS: dict[str, dict] = {}
_job_lock = threading.Lock()  # uma transcrição por vez (CPU)


def _start_job(fn, *args) -> str:
    jid = uuid.uuid4().hex[:12]
    job = {"status": "fila", "progress": 0.0, "result": None, "error": None}
    JOBS[jid] = job

    def run():
        with _job_lock:
            job["status"] = "rodando"
            try:
                job["result"] = fn(job, *args)
                job["progress"] = 1.0
                job["status"] = "ok"
            except Exception as exc:  # noqa: BLE001
                job["error"] = str(exc)
                job["status"] = "erro"

    threading.Thread(target=run, daemon=True).start()
    return jid


@app.get("/api/jobs/{jid}")
async def job_status(jid: str):
    job = JOBS.get(jid)
    if not job:
        raise HTTPException(404, "Tarefa não encontrada.")
    return job


def _result(r: dict) -> dict:
    return {
        "text": r["text"],
        "language": r["language"],
        "duration": r["duration"],
        "segments": r["segments"],
        "srt": transcribe.to_srt(r["segments"]),
    }


def _job_transcribe_path(job, path: Path, language: str, delete: bool):
    try:
        if not transcribe.state["loaded"]:
            job["status"] = "carregando modelo"
            transcribe.load_main_model()
            if transcribe.state["error"]:
                raise RuntimeError(transcribe.state["error"])
        job["status"] = "rodando"
        r = transcribe.transcribe_file(str(path), language, progress=lambda p: job.update(progress=p))
        return _result(r)
    finally:
        if delete:
            shutil.rmtree(path.parent, ignore_errors=True) if path.parent != TMP_DIR else path.unlink(missing_ok=True)


@app.post("/api/transcribe/file")
async def transcribe_file(file: UploadFile = File(...), language: str = Form("auto")):
    suffix = Path(file.filename or "audio").suffix or ".bin"
    tmp = TMP_DIR / f"up-{uuid.uuid4().hex}{suffix}"
    with open(tmp, "wb") as out:
        await asyncio.to_thread(shutil.copyfileobj, file.file, out, 1024 * 1024)
    return {"job": _start_job(_job_transcribe_path, tmp, language, True)}


def _alcanca(proxy: str, timeout=4.0) -> bool:
    """Teste rápido: a rota abre conexão? ("" = direto). Evita ficar minutos pendurado
    numa rede que só ignora os pacotes (firewall do trabalho)."""
    import socket
    from urllib.parse import urlparse

    if proxy == "":
        host, port = "www.youtube.com", 443
    else:
        u = urlparse(proxy if "://" in proxy else "http://" + proxy)
        try:
            host, port = u.hostname, u.port or 8080
        except ValueError:
            return False
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


def _sem_login(url: str) -> str:
    return url.split("@")[-1].replace("http://", "")


def _job_youtube(job, url: str, language: str):
    import yt_dlp

    from core.config import proxy_url

    folder = TMP_DIR / f"yt-{uuid.uuid4().hex}"
    folder.mkdir()

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                job["progress"] = min(d.get("downloaded_bytes", 0) / total, 0.99)

    base = {"format": "bestaudio[ext=m4a]/bestaudio/best", "outtmpl": str(folder / "audio.%(ext)s"),
            "noplaylist": True, "quiet": True, "no_warnings": True, "socket_timeout": 15,
            "retries": 3, "extractor_retries": 1, "progress_hooks": [hook]}
    # 1) direta (roteador do celular)  2) proxy do config.ini com login
    # 3) proxy do Windows com o login do config.ini  4) proxy do Windows sem login
    from core.config import system_proxy

    tentativas = [("direta", "")]
    if proxy_url():
        tentativas.append(("proxy do config.ini", proxy_url()))
    wp = system_proxy()
    if wp:
        if cfg.get("rede", "proxy_usuario") and proxy_url(wp) != proxy_url():
            tentativas.append(("proxy do Windows + login", proxy_url(wp)))
        tentativas.append(("proxy do Windows", f"http://{wp}"))
    erros = []
    for nome, proxy in tentativas:
        job["status"] = f"testando conexão ({nome})"
        job["progress"] = 0.0
        alvo = "www.youtube.com" if proxy == "" else _sem_login(proxy)
        if not _alcanca(proxy):
            erros.append(f"{nome} ({alvo}): sem conexão")
            continue
        opts = dict(base)
        opts["proxy"] = proxy
        try:
            job["status"] = f"baixando áudio ({nome})"
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
            break
        except Exception as exc:  # noqa: BLE001
            erros.append(f"{nome} ({alvo}): {str(exc)[:150]}")
            for f in folder.glob("*"):
                f.unlink(missing_ok=True)
    files = list(folder.glob("audio.*"))
    if not files:
        shutil.rmtree(folder, ignore_errors=True)
        raise RuntimeError(
            "Não consegui baixar o vídeo.\n" + "\n".join(erros) + ("" if wp else "\n(nenhum proxy configurado no Windows nem no sistema)")
            + " — Alternativa: aba Ao vivo, fonte 'Só áudio do PC', e dê play no vídeo."
        )
    job["progress"] = 0.0
    return _job_transcribe_path(job, files[0], language, True)


@app.post("/api/transcribe/youtube")
async def transcribe_youtube(payload: dict):
    url = (payload.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "Link vazio.")
    return {"job": _start_job(_job_youtube, url, payload.get("language", "auto"))}


@app.post("/api/transcribe/recording")
async def transcribe_recording(payload: dict):
    """Retranscreve a gravação do modo ao vivo com o modelo preciso."""
    name = Path(payload.get("recording", "")).name
    path = cfg.output_dir() / "gravacoes" / name
    if not name or not path.exists():
        raise HTTPException(404, "Gravação não encontrada.")
    return {"job": _start_job(_job_transcribe_path, path, payload.get("language", "auto"), False)}


# ------------------------------------------------------------------- live ---

MIN_WINDOW_S = 5.0
OVERLAP_S = 0.5
POLL_S = 1.0


def _dedupe_overlap(prev_words, new_words, max_k=6):
    k = min(max_k, len(prev_words), len(new_words))
    norm = lambda ws: [w.lower().strip(".,!?;:") for w in ws]  # noqa: E731
    while k > 0:
        if norm(prev_words[-k:]) == norm(new_words[:k]):
            return new_words[k:]
        k -= 1
    return new_words


@app.get("/api/audio-devices")
async def audio_devices():
    from core import capture

    try:
        return {"ok": True, **await asyncio.to_thread(capture.list_devices)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


@app.websocket("/ws/live")
async def live_ws(ws: WebSocket):
    from core import capture

    await ws.accept()
    language = ws.query_params.get("language", "pt")
    source = ws.query_params.get("source", "system")

    rec = capture.Recorder(source)
    try:
        await asyncio.to_thread(rec.start)
    except Exception as exc:  # noqa: BLE001
        await ws.send_json({"type": "error", "text": f"Não foi possível capturar o áudio: {exc}"})
        await ws.close()
        return

    st = {"processed": 0, "words": [], "running": True, "ready": False}
    lock = asyncio.Lock()

    async def process(final=False):
        async with lock:
            total = rec.available() if not final else max((tl.pos for tl in rec.timelines), default=0)
            new = total - st["processed"]
            if new <= 0 or (new < int(MIN_WINDOW_S * SR) and not final):
                return
            start = max(0, st["processed"] - int(OVERLAP_S * SR))
            window = rec.read(start, total)
            st["processed"] = total
            if float(np.sqrt(np.mean(window**2) + 1e-12)) < 0.004:  # silêncio
                return
            prompt = " ".join(st["words"][-40:]) or None
            text = await asyncio.to_thread(transcribe.transcribe_window, window, language, prompt)
            words = _dedupe_overlap(st["words"], text.split())
            if words:
                st["words"].extend(words)
                await ws.send_json({"type": "append", "text": " ".join(words)})

    async def ticker():
        try:
            await ws.send_json({"type": "status", "text": "Carregando modelo do modo ao vivo…"})
            await asyncio.to_thread(transcribe.get_model, "live")
            st["ready"] = True
            await ws.send_json({"type": "status", "text": "Gravando"})
            while st["running"]:
                await asyncio.sleep(POLL_S)
                await process()
        except Exception as exc:  # noqa: BLE001
            if st["running"]:
                await ws.send_json({"type": "error", "text": f"Erro na transcrição: {exc}"})

    task = asyncio.create_task(ticker())
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("text") and json.loads(msg["text"]).get("type") == "stop":
                await asyncio.sleep(capture.Recorder.LATENCY_S)  # últimos blocos
                rec.stop()
                st["running"] = False
                task.cancel()
                rec_dir = cfg.output_dir() / "gravacoes"
                rec_dir.mkdir(exist_ok=True)
                name = f"gravacao_{datetime.now():%Y-%m-%d_%H%M%S}.wav"
                await asyncio.to_thread(rec.save_wav, rec_dir / name)
                await ws.send_json({"type": "status", "text": "Finalizando transcrição…"})
                if st["ready"]:
                    await process(final=True)
                await ws.send_json({"type": "done", "recording": name,
                                    "duration": max((tl.pos for tl in rec.timelines), default=0) / SR})
                break
    except WebSocketDisconnect:
        pass
    finally:
        st["running"] = False
        task.cancel()
        rec.stop()


# -------------------------------------------------------------------- ata ---

def _transcript_for_llm(payload: dict) -> str:
    segs = payload.get("segments") or []
    if segs:
        return transcribe.to_timestamped(segs)
    return (payload.get("transcricao") or "").strip()


@app.post("/api/ata/gerar")
async def ata_gerar(payload: dict):
    cfg.reload()
    texto = _transcript_for_llm(payload)
    if len(texto) < 20:
        raise HTTPException(400, "A transcrição está vazia ou curta demais.")
    try:
        ata = await asyncio.to_thread(ata_mod.gerar, texto, payload.get("meta") or {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, str(exc)) from exc
    return {"ata": ata}


def _save_all(payload: dict) -> tuple[dict, dict, Path, list[Path]]:
    ata = ata_mod.normalizar(payload.get("ata") or {})
    meta = payload.get("meta") or {}
    folder = cfg.output_dir() / ata_mod.nome_base(ata, meta)
    folder.mkdir(parents=True, exist_ok=True)
    base = ata_mod.nome_base(ata, meta)
    docx = ata_mod.to_docx(ata, meta, folder / f"Ata_{base}.docx")
    files = [docx]
    transcricao = (payload.get("transcricao") or "").strip()
    if transcricao:
        txt = folder / f"Transcricao_{base}.txt"
        segs = payload.get("segments") or []
        txt.write_text(transcribe.to_timestamped(segs) if segs else transcricao, encoding="utf-8")
        files.append(txt)
    (folder / "ata.json").write_text(json.dumps({"ata": ata, "meta": meta}, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    return ata, meta, folder, files


@app.post("/api/ata/docx")
async def ata_docx(payload: dict):
    cfg.reload()
    ata, meta, folder, files = await asyncio.to_thread(_save_all, payload)
    return FileResponse(files[0], filename=files[0].name,
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@app.post("/api/ata/preview")
async def ata_preview(payload: dict):
    cfg.reload()
    ata = ata_mod.normalizar(payload.get("ata") or {})
    meta = payload.get("meta") or {}
    return {"html": ata_mod.to_html(ata, meta), "assunto": ata_mod.subject(ata, meta)}


@app.post("/api/ata/enviar")
async def ata_enviar(payload: dict):
    """Salva a ata na pasta e, se houver e-mail configurado, tenta enviar.
    Falha no envio não é erro: a ata fica salva e volta um aviso."""
    cfg.reload()
    ata, meta, folder, files = await asyncio.to_thread(_save_all, payload)
    base = {"pasta": str(folder)}
    to = emailer.parse_recipients(payload.get("destinatarios", ""))
    if emailer.metodo() == "nenhum":
        return {**base, "estado": "salvo", "mensagem": f"Ata salva em {folder}"}
    if not to:
        return {**base, "estado": "aviso",
                "mensagem": f"Ata salva em {folder}. Nenhum destinatário válido, então não enviei e-mail."}
    try:
        msg = await asyncio.to_thread(
            emailer.send, to, ata_mod.subject(ata, meta), ata_mod.to_html(ata, meta),
            ata_mod.to_text(ata, meta), files)
    except Exception as exc:  # noqa: BLE001
        return {**base, "estado": "aviso",
                "mensagem": f"Não consegui enviar o e-mail: {exc}. A ata foi salva em {folder}"}
    return {**base, "estado": "enviado", "mensagem": f"{msg} Cópia salva em {folder}"}


@app.post("/api/abrir-pasta")
async def abrir_pasta():
    import os
    import subprocess
    import sys

    p = cfg.output_dir()
    if sys.platform == "win32":
        os.startfile(p)  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(p)])
    return {"ok": True}


# ---------------------------------------------------------- configurações ---

SEGREDOS = {("ata", "chave_api"), ("rede", "proxy_senha"), ("email", "smtp_senha")}
CAMPOS = {
    "rede": ["proxy", "proxy_usuario", "proxy_senha"],
    "transcricao": ["modelo", "modelo_ao_vivo", "dispositivo", "idioma_padrao"],
    "ata": ["provedor", "modelo", "modelo_reserva", "chave_api", "url_base", "orgao", "unidade",
            "subunidade", "cidade", "pasta_saida"],
    "email": ["metodo", "destinatarios", "enviar_direto", "smtp_servidor", "smtp_porta",
              "smtp_seguranca", "smtp_usuario", "smtp_senha", "remetente"],
}


@app.get("/api/config")
async def config_get():
    import os

    cfg.reload()
    valores, salvos = {}, {}
    for sec, keys in CAMPOS.items():
        valores[sec] = {}
        for k in keys:
            v = cfg.get(sec, k)
            if (sec, k) in SEGREDOS:
                salvos[f"{sec}.{k}"] = bool(v)
                v = ""
            valores[sec][k] = v
    return {"valores": valores, "segredos_salvos": salvos,
            "usuario_windows": os.environ.get("USERNAME", ""), "existe": (BASE_DIR / "config.ini").exists()}


@app.post("/api/config")
async def config_post(payload: dict):
    novos = {}
    for sec, keys in CAMPOS.items():
        for k in keys:
            if k not in (payload.get(sec) or {}):
                continue
            v = str(payload[sec][k]).strip()
            if (sec, k) in SEGREDOS and not v:
                continue  # campo de senha vazio = manter a que já está salva
            novos.setdefault(sec, {})[k] = v
    await asyncio.to_thread(cfg.save, novos)
    return {"ok": True}


@app.post("/api/config/detectar-proxy")
async def config_detectar_proxy():
    from core import rede

    return await asyncio.to_thread(rede.detectar_proxy)


@app.post("/api/config/testar-rede")
async def config_testar_rede(payload: dict):
    """Testa o acesso à internet com o proxy/login informados (ou os salvos)."""
    from core import rede

    proxy = (payload.get("proxy") or "").strip()
    user = (payload.get("proxy_usuario") or "").strip()
    pwd = payload.get("proxy_senha") or cfg.get("rede", "proxy_senha")
    url = rede.montar_url(proxy, user, pwd) if proxy else ""
    alvos = [("Gemini", "https://generativelanguage.googleapis.com/"),
             ("Modelos (Hugging Face)", "https://huggingface.co/api/models/Systran/faster-whisper-small"),
             ("YouTube", "https://www.youtube.com/")]

    def run():
        return [{"alvo": n, **dict(zip(("ok", "msg"), rede.testar(u, url)))} for n, u in alvos]

    return {"resultados": await asyncio.to_thread(run), "via": proxy or "conexão direta"}


@app.post("/api/config/testar-ata")
async def config_testar_ata():
    cfg.reload()
    try:
        await asyncio.to_thread(ata_mod._call_llm, "Teste de conexão. Preencha os campos com textos curtos de teste.")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "msg": str(exc)[:400]}
    return {"ok": True, "msg": f"O modelo {cfg.get('ata', 'modelo')} respondeu."}


@app.post("/api/config/testar-email")
async def config_testar_email():
    cfg.reload()
    if emailer.metodo() == "nenhum":
        return {"ok": False, "msg": "O envio de e-mail está desligado (só salvar na pasta)."}
    to = emailer.parse_recipients(cfg.get("email", "destinatarios"))
    if not to:
        return {"ok": False, "msg": "Informe pelo menos um destinatário padrão."}
    try:
        msg = await asyncio.to_thread(emailer.send, to, "Teste do Transcritor de Atas",
                                      "<p>Este é um e-mail de teste do Transcritor de Atas.</p>",
                                      "Este é um e-mail de teste do Transcritor de Atas.", [])
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "msg": str(exc)[:400]}
    return {"ok": True, "msg": msg}


@app.get("/config")
async def config_page():
    return FileResponse(BASE_DIR / "static" / "config.html")


# ----------------------------------------------------------------- static ---

@app.get("/")
async def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def main():
    import socket

    import uvicorn

    host = cfg.get("servidor", "host", "127.0.0.1")
    port = cfg.getint("servidor", "porta", 7100)
    primeira_vez = not (BASE_DIR / "config.ini").exists() or not cfg.get("ata", "chave_api")
    url = f"http://{host}:{port}" + ("/config" if primeira_vez else "")

    # já está aberto (atalho clicado duas vezes)? só abre o navegador
    with socket.socket() as sk:
        if sk.connect_ex((host, port)) == 0:
            webbrowser.open(url)
            return

    if cfg.getbool("servidor", "abrir_navegador", True):
        threading.Timer(2.0, lambda: webbrowser.open(url)).start()
    print(f"\n  Transcritor de Atas rodando em http://{host}:{port}\n  Feche esta janela para encerrar.\n")
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
