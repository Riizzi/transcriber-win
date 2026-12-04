"""Baixa os modelos do Whisper para a pasta modelos\\ (sem depender do proxy do Windows).

Tenta primeiro conexão direta (ex.: roteador do celular). Se não der, tenta pelo
proxy do config.ini / do Windows. Pode rodar de novo: continua de onde parou.
"""

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
HF = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")

REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3": "Systran/faster-whisper-large-v3",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}
SKIP = {".gitattributes", "README.md"}


def modelos_do_config() -> list[str]:
    sys.path.insert(0, str(BASE))
    try:
        from core.config import cfg
        nomes = [cfg.get("transcricao", "modelo", "large-v3-turbo"),
                 cfg.get("transcricao", "modelo_ao_vivo", "small")]
    except Exception:  # noqa: BLE001
        nomes = ["large-v3-turbo", "small"]
    return list(dict.fromkeys(n for n in nomes if n in REPOS))


def opener(direto: bool):
    if direto:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()  # usa proxy do ambiente/Windows


def mb(n):
    return f"{n / 1e6:,.0f} MB".replace(",", ".")


def baixar(op, url: str, destino: Path, tamanho: int | None):
    if destino.exists() and (tamanho is None or destino.stat().st_size == tamanho):
        print(f"   ok (já existe) {destino.name}")
        return
    parte = destino.with_suffix(destino.suffix + ".part")
    inicio = parte.stat().st_size if parte.exists() else 0
    req = urllib.request.Request(url, headers={"User-Agent": "transcritor-atas"})
    if inicio:
        req.add_header("Range", f"bytes={inicio}-")
    with op.open(req, timeout=60) as r:
        if inicio and r.status != 206:  # servidor não retomou: recomeça
            inicio = 0
        total = tamanho or (inicio + int(r.headers.get("Content-Length", 0)))
        feito, t0, ultimo = inicio, time.time(), 0
        with open(parte, "ab" if inicio else "wb") as f:
            while True:
                bloco = r.read(1024 * 1024)
                if not bloco:
                    break
                f.write(bloco)
                feito += len(bloco)
                if time.time() - ultimo > 0.5:
                    ultimo = time.time()
                    vel = (feito - inicio) / max(time.time() - t0, 0.1)
                    pct = f"{feito / total * 100:5.1f}%" if total else ""
                    print(f"\r   {destino.name}: {pct} {mb(feito)} de {mb(total)}  ({vel / 1e6:.1f} MB/s)   ",
                          end="", flush=True)
    parte.replace(destino)
    print(f"\r   ok {destino.name} ({mb(destino.stat().st_size)})" + " " * 30)


def baixar_modelo(op, nome: str):
    repo = REPOS[nome]
    pasta = BASE / "modelos" / nome
    pasta.mkdir(parents=True, exist_ok=True)
    print(f"\n== {nome}  ({repo})")
    with op.open(f"{HF}/api/models/{repo}?blobs=true", timeout=30) as r:
        info = json.load(r)
    for s in info.get("siblings", []):
        arq = s["rfilename"]
        if arq in SKIP or "/" in arq:
            continue
        baixar(op, f"{HF}/{repo}/resolve/main/{arq}", pasta / arq, s.get("size"))


def main():
    nomes = sys.argv[1:] or modelos_do_config()
    print("Modelos a baixar:", ", ".join(nomes))
    ultimo_erro = None
    for direto in (True, False):
        print("\nTentando", "conexão direta (sem proxy)..." if direto else "pelo proxy da rede...")
        if not direto:
            try:
                import core.config  # noqa: F401 — aplica o proxy do config.ini, se houver
            except Exception:  # noqa: BLE001
                pass
        op = opener(direto)
        try:
            for n in nomes:
                baixar_modelo(op, n)
            print("\nPronto! Os modelos estão na pasta 'modelos'. Pode abrir o iniciar.bat.")
            return 0
        except Exception as exc:  # noqa: BLE001
            ultimo_erro = exc
            print(f"\n   falhou: {exc}")
    print("\nNão consegui baixar. Erro:", ultimo_erro)
    print("Teste abrir https://huggingface.co no navegador desta mesma rede.")
    print("Se não abrir, a rede bloqueia o site: baixe em outra rede (casa) e copie a pasta 'modelos'.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
