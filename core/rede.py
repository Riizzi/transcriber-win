"""Descoberta automática do proxy e testes de conexão.

Só usa a biblioteca padrão do Python: o instalador roda isto antes de instalar
os pacotes.
"""

import os
import re
import socket
import urllib.error
import urllib.request
from collections import Counter
from urllib.parse import quote

INTERNET_SETTINGS = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


def _registro() -> dict:
    """Lê as configurações de proxy do Windows (usuário atual)."""
    try:
        import winreg
    except ImportError:
        return {}
    out = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS) as k:
            for nome in ("ProxyEnable", "ProxyServer", "AutoConfigURL"):
                try:
                    out[nome] = winreg.QueryValueEx(k, nome)[0]
                except OSError:
                    pass
    except OSError:
        pass
    return out


def _baixar_direto(url: str, timeout=6) -> str:
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(url, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def proxy_do_pac(pac: str) -> str:
    """Escolhe o proxy de uso geral de um script .pac: o que mais aparece
    (regras específicas para um único site aparecem uma vez só)."""
    achados = re.findall(r"PROXY\s+([A-Za-z0-9.\-]+:\d+)", pac)
    if not achados:
        return ""
    contagem = Counter(achados)
    maior = max(contagem.values())
    # empate: o último que aparece costuma ser a regra padrão
    for p in reversed(achados):
        if contagem[p] == maior:
            return p
    return achados[-1]


def detectar_proxy() -> dict:
    """Retorna {"proxy": "host:porta" ou "", "origem": texto explicando de onde veio}."""
    reg = _registro()
    if reg.get("ProxyEnable") and reg.get("ProxyServer"):
        srv = reg["ProxyServer"]
        # formato "http=host:porta;https=host:porta" ou só "host:porta"
        m = re.search(r"https=([^;]+)", srv) or re.search(r"http=([^;]+)", srv)
        return {"proxy": (m.group(1) if m else srv.split(";")[0]).strip(), "origem": "configuração manual do Windows"}
    pacs = []
    if reg.get("AutoConfigURL"):
        pacs.append(reg["AutoConfigURL"])
    pacs += ["http://wpad/wpad.dat"]
    for url in pacs:
        try:
            p = proxy_do_pac(_baixar_direto(url))
        except Exception:  # noqa: BLE001
            continue
        if p:
            return {"proxy": p, "origem": f"script automático ({url})"}
    env = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    if env:
        return {"proxy": env.split("@")[-1].replace("http://", "").strip("/"), "origem": "variável do sistema"}
    return {"proxy": "", "origem": "nenhum proxy encontrado (a rede deve ter acesso direto)"}


def alcanca(host: str, port: int, timeout=4.0) -> bool:
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


def montar_url(proxy: str, usuario: str = "", senha: str = "") -> str:
    proxy = proxy.replace("http://", "").replace("https://", "").strip("/")
    if not proxy:
        return ""
    auth = f"{quote(usuario, safe='')}:{quote(senha, safe='')}@" if usuario else ""
    return f"http://{auth}{proxy}"


def testar(url_teste: str, proxy_url: str = "", timeout=10) -> tuple[bool, str]:
    """Tenta abrir url_teste (direto se proxy_url == ""). Retorna (ok, mensagem)."""
    handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url} if proxy_url else {})
    op = urllib.request.build_opener(handler)
    try:
        with op.open(urllib.request.Request(url_teste, method="HEAD"), timeout=timeout):
            return True, "ok"
    except urllib.error.HTTPError as e:
        if e.code == 407:
            return False, "o proxy recusou o usuário/senha (erro 407)"
        return True, f"ok (HTTP {e.code})"  # chegou no site; o código não importa
    except urllib.error.URLError as e:
        msg = str(e.reason)
        if "407" in msg:
            return False, "o proxy recusou o usuário/senha (erro 407)"
        return False, f"sem conexão ({msg[:120]})"
    except Exception as e:  # noqa: BLE001
        return False, f"sem conexão ({str(e)[:120]})"
