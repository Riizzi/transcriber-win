"""Envio da ata por e-mail: Outlook instalado no PC (COM) ou SMTP."""

import mimetypes
import re
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from .config import cfg

EMAIL_RE = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")


def parse_recipients(text: str) -> list[str]:
    return list(dict.fromkeys(EMAIL_RE.findall(text or "")))


def send(to: list[str], subject: str, html_body: str, text_body: str, attachments: list[Path]) -> str:
    if not to:
        raise RuntimeError("Informe pelo menos um destinatário.")
    method = metodo()
    if method == "outlook":
        return _outlook(to, subject, html_body, attachments)
    if method == "smtp":
        try:
            return _smtp(to, subject, html_body, text_body, attachments)
        except smtplib.SMTPAuthenticationError as exc:
            raise RuntimeError("o servidor de e-mail recusou o usuário/senha (no Gmail, use uma senha de app)") from exc
        except (TimeoutError, ConnectionError, OSError) as exc:
            if isinstance(exc, smtplib.SMTPException):
                raise
            raise RuntimeError("a rede deste computador bloqueia o servidor de e-mail "
                               f"({cfg.get('email', 'smtp_servidor')}:{cfg.get('email', 'smtp_porta')})") from exc
    raise RuntimeError(f"método de e-mail desconhecido: {method}")


def metodo() -> str:
    m = cfg.get("email", "metodo", "nenhum").lower()
    return m if m in ("outlook", "smtp") else "nenhum"


def _outlook(to, subject, html_body, attachments) -> str:
    try:
        import pythoncom
        import win32com.client
    except ImportError as exc:
        raise RuntimeError("Envio pelo Outlook só funciona no Windows com o pacote pywin32.") from exc

    pythoncom.CoInitialize()
    try:
        try:
            outlook = win32com.client.Dispatch("Outlook.Application")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "Não consegui abrir o Outlook. Ele precisa ser o Outlook clássico (desktop) "
                "instalado e configurado. Se o seu PC só tem o 'novo Outlook' ou o webmail, "
                "use metodo = smtp no config.ini."
            ) from exc
        mail = outlook.CreateItem(0)
        mail.To = "; ".join(to)
        mail.Subject = subject
        mail.HTMLBody = html_body
        for a in attachments:
            mail.Attachments.Add(str(Path(a).resolve()))
        if cfg.getbool("email", "enviar_direto", False):
            mail.Send()
            return "Enviado pelo Outlook."
        mail.Display(False)
        return "Rascunho aberto no Outlook. Revise e clique em Enviar."
    finally:
        pythoncom.CoUninitialize()


def _smtp(to, subject, html_body, text_body, attachments) -> str:
    host = cfg.get("email", "smtp_servidor")
    port = cfg.getint("email", "smtp_porta", 587)
    sec = cfg.get("email", "smtp_seguranca", "tls").lower()
    user = cfg.get("email", "smtp_usuario")
    pwd = cfg.get("email", "smtp_senha")
    sender = cfg.get("email", "remetente") or user
    if not host or not sender:
        raise RuntimeError("Preencha smtp_servidor e remetente (ou smtp_usuario) no config.ini.")

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    for a in attachments:
        a = Path(a)
        ctype = mimetypes.guess_type(a.name)[0] or "application/octet-stream"
        maintype, subtype = ctype.split("/", 1)
        msg.add_attachment(a.read_bytes(), maintype=maintype, subtype=subtype, filename=a.name)

    ctx = ssl.create_default_context()
    if sec == "ssl":
        server = smtplib.SMTP_SSL(host, port, context=ctx, timeout=15)
    else:
        server = smtplib.SMTP(host, port, timeout=15)
    with server:
        if sec == "tls":
            server.starttls(context=ctx)
        if user and pwd:
            server.login(user, pwd)
        server.send_message(msg)
    return f"Enviado por SMTP para {', '.join(to)}."
