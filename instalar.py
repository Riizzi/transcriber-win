"""Instalação guiada do Transcritor de Atas (roda pelo instalar.bat).

1. Descobre se a rede usa proxy (configuração do Windows ou script .pac)
2. Pede usuário/senha da rede só se precisar
3. Instala os pacotes Python
4. Salva a rede no config.ini
5. Baixa os modelos de transcrição
6. Cria o atalho na área de trabalho e abre o programa

Só usa a biblioteca padrão: roda antes de os pacotes existirem.
"""

import configparser
import getpass
import os
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
PY = sys.executable
sys.path.insert(0, str(BASE))

from core import rede  # noqa: E402  (só biblioteca padrão)

CINZA, NEGRITO, FIM = "\033[90m", "\033[1m", "\033[0m"
if os.name == "nt":
    os.system("")  # liga cores ANSI no console do Windows


def titulo(n, txt):
    print(f"\n{NEGRITO}[{n}/6] {txt}{FIM}")


def info(txt):
    print(f"      {txt}")


def pip_install(proxy_url: str) -> tuple[bool, str]:
    cmd = [PY, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(BASE / "requirements.txt")]
    if proxy_url:
        cmd += ["--proxy", proxy_url]
    p = subprocess.run(cmd, capture_output=True, text=True)
    out = (p.stdout or "") + (p.stderr or "")
    return p.returncode == 0, out


def salvar_rede(proxy: str, usuario: str, senha: str):
    cfgp = BASE / "config.ini"
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(BASE / "config.ini.example", encoding="utf-8")
    if cfgp.exists():
        cp.read(cfgp, encoding="utf-8")
    if not cp.has_section("rede"):
        cp.add_section("rede")
    cp.set("rede", "proxy", proxy)
    cp.set("rede", "proxy_usuario", usuario)
    cp.set("rede", "proxy_senha", senha)
    with open(cfgp, "w", encoding="utf-8") as f:
        f.write("; Configuração do Transcritor de Atas — edite pela página Configurações do app.\n\n")
        cp.write(f)


def ler_rede_salva() -> tuple[str, str, str]:
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(BASE / "config.ini", encoding="utf-8")
    g = lambda k: cp.get("rede", k, fallback="").strip()  # noqa: E731
    return g("proxy"), g("proxy_usuario"), g("proxy_senha")


def atalho():
    desktop = Path(os.path.expandvars(r"%USERPROFILE%\Desktop"))
    # OneDrive pode mover a área de trabalho
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        if out:
            desktop = Path(out)
    except Exception:  # noqa: BLE001
        pass
    lnk = desktop / "Transcritor de Atas.lnk"
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
        "$s.TargetPath='{bat}';$s.WorkingDirectory='{dir}';$s.IconLocation='{ico}';"
        "$s.WindowStyle=7;$s.Description='Transcritor de Atas';$s.Save()"
    ).format(lnk=lnk, bat=BASE / "iniciar.bat", dir=BASE, ico=BASE / "static" / "app.ico")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=30)
    return r.returncode == 0, lnk


def main():
    print(f"\n{NEGRITO}  Transcritor de Atas — instalação{FIM}")
    print(f"{CINZA}  Leva de 5 a 20 minutos (depende da internet). Não feche esta janela.{FIM}")

    # ---------------------------------------------------------------- 1
    titulo(1, "Verificando a rede")
    proxy, usuario, senha = ler_rede_salva()
    direto = rede.alcanca("pypi.org", 443)
    if direto and rede.testar("https://pypi.org/simple/")[0]:
        info("Acesso direto à internet: não precisa de proxy.")
        proxy = ""
    else:
        if not proxy:
            d = rede.detectar_proxy()
            proxy = d["proxy"]
            info(f"Proxy: {proxy or '(não encontrado)'}  {CINZA}[{d['origem']}]{FIM}")
        else:
            info(f"Proxy (já configurado): {proxy}")
        if not proxy:
            proxy = input("      Não achei o proxy. Digite endereço:porta (ou Enter para tentar sem): ").strip()

    # ---------------------------------------------------------------- 2
    titulo(2, "Login da rede")
    proxy_url = ""
    if not proxy:
        info("Não precisa.")
    else:
        padrao = usuario or os.environ.get("USERNAME", "")
        for tentativa in range(3):
            if not (usuario and senha) or tentativa:
                u = input(f"      Usuário da rede [{padrao}]: ").strip() or padrao
                s = getpass.getpass("      Senha da rede (não aparece ao digitar): ")
                usuario, senha = u, s
            proxy_url = rede.montar_url(proxy, usuario, senha)
            ok, msg = rede.testar("https://pypi.org/simple/", proxy_url)
            if ok:
                info("Login aceito.")
                break
            info(f"Não deu: {msg}")
            if "407" in msg:
                info("Dica: tente com o domínio na frente, ex.: PRODEMGE\\" + usuario.split("\\")[-1])
        else:
            info("Seguindo mesmo assim; dá para corrigir depois em Configurações.")
        salvar_rede(proxy, usuario, senha)

    # ---------------------------------------------------------------- 3
    titulo(3, "Instalando os componentes (pode demorar)")
    ok, out = pip_install(proxy_url)
    if not ok:
        print(out[-1500:])
        print("\n  A instalação dos componentes falhou. Tire um print desta janela e envie para quem te passou o programa.")
        return 1
    info("Componentes instalados.")

    # ---------------------------------------------------------------- 4
    titulo(4, "Criando a configuração")
    if not (BASE / "config.ini").exists():
        salvar_rede("", "", "")
    info("config.ini pronto (o resto se ajusta pela tela de Configurações).")

    # ---------------------------------------------------------------- 5
    titulo(5, "Baixando os modelos de transcrição (~2 GB)")
    r = subprocess.run([PY, str(BASE / "baixar_modelos.py")])
    if r.returncode != 0:
        info("Os modelos não baixaram agora. Depois rode o baixar_modelos.bat (de preferência no roteador do celular).")

    # ---------------------------------------------------------------- 6
    titulo(6, "Criando o atalho na área de trabalho")
    if os.name == "nt":
        ok, lnk = atalho()
        info(f"Atalho criado: {lnk}" if ok else "Não consegui criar o atalho; use o iniciar.bat.")

    print(f"\n{NEGRITO}  Instalação concluída.{FIM} O programa vai abrir na tela de Configurações:")
    print("  cole a chave do Gemini, escolha como quer receber as atas e clique em Salvar.\n")
    if os.name == "nt":
        subprocess.Popen(["cmd", "/c", "start", "", str(BASE / "iniciar.bat")], cwd=BASE)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(1)
