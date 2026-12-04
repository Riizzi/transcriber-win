"""Leitura do config.ini."""

import configparser
import os
from pathlib import Path
from urllib.parse import quote

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config.ini"
EXAMPLE_PATH = BASE_DIR / "config.ini.example"


class Config:
    def __init__(self):
        self.reload()

    def reload(self):
        cp = configparser.ConfigParser(inline_comment_prefixes=(";",), interpolation=None)
        cp.read(EXAMPLE_PATH, encoding="utf-8")  # valores padrão
        if CONFIG_PATH.exists():
            cp.read(CONFIG_PATH, encoding="utf-8")
        self._cp = cp

    def get(self, section: str, key: str, default: str = "") -> str:
        return self._cp.get(section, key, fallback=default).strip()

    def getbool(self, section: str, key: str, default: bool = False) -> bool:
        val = self.get(section, key, "").lower()
        if not val:
            return default
        return val in ("sim", "s", "yes", "y", "true", "1", "on")

    def getint(self, section: str, key: str, default: int = 0) -> int:
        try:
            return int(self.get(section, key, str(default)))
        except ValueError:
            return default

    def sections(self) -> dict:
        return {sec: dict(self._cp.items(sec)) for sec in self._cp.sections()}

    def save(self, values: dict):
        """Grava os valores (seção -> chave -> valor) no config.ini, mantendo o resto."""
        cp = configparser.ConfigParser(inline_comment_prefixes=(";",), interpolation=None)
        cp.read(EXAMPLE_PATH, encoding="utf-8")
        if CONFIG_PATH.exists():
            cp.read(CONFIG_PATH, encoding="utf-8")
        for sec, kv in values.items():
            if not cp.has_section(sec):
                cp.add_section(sec)
            for k, v in kv.items():
                cp.set(sec, k, str(v).replace("\n", " ").strip())
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            f.write("; Configuração do Transcritor de Atas — edite pela página Configurações do app.\n\n")
            cp.write(f)
        self.reload()
        apply_proxy()

    def output_dir(self) -> Path:
        p = Path(self.get("ata", "pasta_saida", "atas"))
        if not p.is_absolute():
            p = BASE_DIR / p
        p.mkdir(parents=True, exist_ok=True)
        return p


cfg = Config()


def _host(v: str) -> str:
    return v.replace("http://", "").replace("https://", "").strip().strip("/")


def proxy_url(host: str | None = None) -> str:
    """URL do proxy com o login do config.ini. host=None usa o proxy do config.ini."""
    host = _host(host if host is not None else cfg.get("rede", "proxy"))
    if not host:
        return ""
    user, pwd = cfg.get("rede", "proxy_usuario"), cfg.get("rede", "proxy_senha")
    auth = f"{quote(user, safe='')}:{quote(pwd, safe='')}@" if user else ""
    return f"http://{auth}{host}"


def windows_proxy() -> str:
    """Proxy configurado no Windows (registro), ignorando variáveis de ambiente."""
    try:
        from urllib.request import getproxies_registry
    except ImportError:
        return ""
    try:
        p = getproxies_registry()
    except Exception:  # noqa: BLE001
        return ""
    return _host(p.get("https") or p.get("http") or "")


# proxy que já existia no sistema (variável de ambiente definida pela TI), antes do config.ini
SYSTEM_ENV_PROXY = (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
                    or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or "")


def system_proxy() -> str:
    """Proxy do sistema: variável de ambiente original ou registro do Windows."""
    return _host(SYSTEM_ENV_PROXY.split("@")[-1]) or windows_proxy()


def apply_proxy():
    """Aplica o proxy do config.ini (download de modelos, Gemini, YouTube).
    Se o proxy for apagado, volta ao que o sistema tinha antes."""
    url = proxy_url()
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        if url:
            os.environ[var] = url
        elif SYSTEM_ENV_PROXY:
            os.environ[var] = SYSTEM_ENV_PROXY
        else:
            os.environ.pop(var, None)
    os.environ.setdefault("NO_PROXY", "localhost,127.0.0.1")


apply_proxy()
