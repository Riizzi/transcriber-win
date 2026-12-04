"""Geração da ata: chama o modelo de linguagem, normaliza o JSON e gera .docx e HTML."""

import html
import json
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path

import httpx

from .config import BASE_DIR, cfg

PROMPT_PATH = BASE_DIR / "prompts" / "ata.txt"
ND = "Não definido"

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]


# ------------------------------------------------------------------ LLM ---

_S = {"type": "STRING"}
_LS = {"type": "ARRAY", "items": _S}


def _obj(*keys):
    return {"type": "OBJECT", "properties": {k: _S for k in keys}, "required": list(keys)}


# Formato fixo da resposta (Gemini): impede JSON com vírgula/aspas faltando
ATA_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "titulo": _S, "assunto": _S,
        "participantes": {"type": "ARRAY", "items": _obj("nome", "vinculo", "origem")},
        "pauta": _LS, "resumo": _S,
        "discussao": {"type": "ARRAY", "items": _obj("item", "momento", "sintese")},
        "deliberacoes": _LS,
        "encaminhamentos": {"type": "ARRAY", "items": _obj("acao", "responsavel", "prazo")},
        "pendencias": _LS, "proxima_reuniao": _S, "observacoes": _S,
    },
    "required": ["titulo", "assunto", "participantes", "pauta", "resumo", "discussao",
                 "deliberacoes", "encaminhamentos", "pendencias", "proxima_reuniao", "observacoes"],
    "propertyOrdering": ["titulo", "assunto", "participantes", "pauta", "resumo", "discussao",
                         "deliberacoes", "encaminhamentos", "pendencias", "proxima_reuniao", "observacoes"],
}


class ProviderBusy(RuntimeError):
    """Provedor sobrecarregado ou limite de uso momentâneo (429/500/502/503/504)."""


def _call_llm(prompt: str) -> str:
    """Chama o modelo com novas tentativas e, se continuar sobrecarregado, o modelo reserva."""
    import time

    modelos = [cfg.get("ata", "modelo")]
    reserva = cfg.get("ata", "modelo_reserva")
    if reserva and reserva not in modelos:
        modelos.append(reserva)
    ultimo = None
    for model in modelos:
        for espera in (0, 5, 15, 30):
            if espera:
                time.sleep(espera)
            try:
                return _call_once(prompt, model)
            except ProviderBusy as exc:
                ultimo = exc
    raise RuntimeError(
        "O provedor está sobrecarregado agora (tentei de novo várias vezes"
        + (f" e também o modelo reserva {reserva}" if reserva else "")
        + "). Espere alguns minutos e clique em Gerar ata de novo. Detalhe: " + str(ultimo)[:200]
    )


def _call_once(prompt: str, model: str) -> str:
    provider = cfg.get("ata", "provedor", "gemini").lower()
    key = cfg.get("ata", "chave_api")
    base = cfg.get("ata", "url_base").rstrip("/")
    timeout = httpx.Timeout(600, connect=30)

    if provider != "openai" and not key:
        raise RuntimeError("Falta a chave_api na seção [ata] do config.ini.")

    if provider == "gemini":
        url = f"{base or 'https://generativelanguage.googleapis.com/v1beta'}/models/{model or 'gemini-3.5-flash'}:generateContent"
        # chave no cabeçalho: funciona com o formato novo (AQ.) e o antigo (AIza)
        r = httpx.post(url, headers={"x-goog-api-key": key}, timeout=timeout, json={
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": ATA_SCHEMA,
                                 "maxOutputTokens": 32768},
        })
        _raise(r)
        parts = r.json()["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts)

    if provider == "anthropic":
        r = httpx.post(f"{base or 'https://api.anthropic.com'}/v1/messages", timeout=timeout,
                       headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                       json={"model": model or "claude-sonnet-5-5", "max_tokens": 16000,
                             "temperature": 0.2,
                             "messages": [{"role": "user", "content": prompt}]})
        _raise(r)
        return "".join(b.get("text", "") for b in r.json()["content"])

    if provider == "openai":
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        r = httpx.post(f"{base or 'https://api.openai.com/v1'}/chat/completions", timeout=timeout,
                       headers=headers,
                       json={"model": model, "temperature": 0.2,
                             "response_format": {"type": "json_object"},
                             "messages": [{"role": "user", "content": prompt}]})
        _raise(r)
        return r.json()["choices"][0]["message"]["content"]

    raise RuntimeError(f"Provedor desconhecido: {provider}")


def _raise(r: httpx.Response):
    if r.status_code in (429, 500, 502, 503, 504, 529):
        raise ProviderBusy(f"Erro {r.status_code} do provedor: {r.text[:300]}")
    if r.status_code >= 400:
        raise RuntimeError(f"Erro {r.status_code} do provedor: {r.text[:500]}")


def _parse_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        i, j = text.find("{"), text.rfind("}")
        if i >= 0 and j > i:
            return json.loads(text[i : j + 1])
        raise ValueError("O modelo não devolveu um JSON válido.")


def _dados(meta: dict) -> str:
    linhas = [
        ("Título/assunto", meta.get("titulo")),
        ("Data", meta.get("data")),
        ("Horário", " às ".join(x for x in [meta.get("inicio"), meta.get("fim")] if x)),
        ("Local/modalidade", meta.get("local")),
        ("Coordenação", meta.get("coordenacao")),
        ("Participantes", meta.get("participantes")),
        ("Pauta", meta.get("pauta")),
    ]
    return "\n".join(f"- {k}: {v}" for k, v in linhas if v) or "(nenhum)"


def gerar(transcricao: str, meta: dict) -> dict:
    prompt = (PROMPT_PATH.read_text(encoding="utf-8")
              .replace("{dados}", _dados(meta))
              .replace("{instrucoes}", meta.get("instrucoes") or "(nenhuma)")
              .replace("{transcricao}", transcricao))
    erro = None
    for _ in range(3):  # se vier JSON com defeito, pede de novo
        try:
            return normalizar(_parse_json(_call_llm(prompt)))
        except (ValueError, RuntimeError) as exc:
            if "sobrecarregado" in str(exc) or "chave_api" in str(exc) or str(exc).startswith("Erro 4"):
                raise
            erro = exc
    raise RuntimeError(f"O modelo devolveu a ata com defeito 3 vezes seguidas. Tente de novo. ({erro})")


def normalizar(a: dict) -> dict:
    """Garante todos os campos com o tipo certo, mesmo se o modelo falhar em algum."""
    def lst(v):
        if isinstance(v, str):
            v = [x for x in v.split("\n")]
        return [str(x).strip() for x in (v or []) if str(x).strip()]

    def objs(v, keys):
        out = []
        for o in v or []:
            if isinstance(o, dict):
                out.append({k: str(o.get(k) or "").strip() for k in keys})
        return out

    return {
        "titulo": str(a.get("titulo") or "Reunião").strip(),
        "assunto": str(a.get("assunto") or "").strip(),
        "participantes": objs(a.get("participantes"), ["nome", "vinculo", "origem"]),
        "pauta": lst(a.get("pauta")),
        "resumo": str(a.get("resumo") or "").strip(),
        "discussao": objs(a.get("discussao"), ["item", "momento", "sintese"]),
        "deliberacoes": lst(a.get("deliberacoes")),
        "encaminhamentos": [
            {**e, "responsavel": e["responsavel"] or ND, "prazo": e["prazo"] or ND}
            for e in objs(a.get("encaminhamentos"), ["acao", "responsavel", "prazo"]) if e["acao"]
        ],
        "pendencias": lst(a.get("pendencias")),
        "proxima_reuniao": str(a.get("proxima_reuniao") or "Não definida").strip(),
        "observacoes": str(a.get("observacoes") or "").strip(),
    }


# -------------------------------------------------------------- helpers ---

def _data_obj(meta: dict) -> date:
    try:
        return datetime.strptime(meta.get("data", ""), "%Y-%m-%d").date()
    except ValueError:
        return date.today()


def data_br(meta: dict) -> str:
    return _data_obj(meta).strftime("%d/%m/%Y")


def data_extenso(meta: dict) -> str:
    d = _data_obj(meta)
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", t).strip("-").lower()[:60] or "reuniao"


def nome_base(ata: dict, meta: dict) -> str:
    return f"{_data_obj(meta).isoformat()}_{slug(ata['titulo'])}"


def subject(ata: dict, meta: dict) -> str:
    return f"Ata de reunião – {ata['titulo']} – {data_br(meta)}"


def _identificacao(ata, meta):
    horario = " às ".join(x for x in [meta.get("inicio"), meta.get("fim")] if x) or "Não informado"
    rows = [
        ("Assunto", ata["assunto"] or ata["titulo"]),
        ("Data", data_br(meta)),
        ("Horário", horario),
        ("Local / modalidade", meta.get("local") or "Não informado"),
    ]
    if meta.get("coordenacao"):
        rows.append(("Coordenação", meta["coordenacao"]))
    return rows


def _fecho(meta) -> str:
    fim = f" às {meta['fim']}" if meta.get("fim") else ""
    redator = meta.get("redator")
    quem = f", e eu, {redator}, lavrei" if redator else ", sendo lavrada"
    return (f"Nada mais havendo a tratar, a reunião foi encerrada{fim}{quem} "
            "a presente ata, que segue para conferência dos participantes.")


# ----------------------------------------------------------------- DOCX ---

def to_docx(ata: dict, meta: dict, path: Path) -> Path:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    sec = doc.sections[0]
    sec.page_height, sec.page_width = Cm(29.7), Cm(21)
    sec.top_margin, sec.left_margin = Cm(2.5), Cm(3)
    sec.bottom_margin, sec.right_margin = Cm(2), Cm(2)

    st = doc.styles["Normal"]
    st.font.name = "Arial"
    st.font.size = Pt(11)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Arial")
    st.paragraph_format.space_after = Pt(6)
    st.paragraph_format.line_spacing = 1.15

    GRAY = RGBColor(0x57, 0x53, 0x4E)

    def shade(cell, hex_color):
        tcPr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), hex_color)
        tcPr.append(shd)

    def set_widths(t, widths):
        t.autofit = False
        for i, w in enumerate(widths):
            t.columns[i].width = Cm(w)
            for cell in t.columns[i].cells:
                cell.width = Cm(w)

    def para(text="", bold=False, size=None, align=None, color=None, after=None, italic=False):
        p = doc.add_paragraph()
        r = p.add_run(text)
        r.bold, r.italic = bold, italic
        if size:
            r.font.size = Pt(size)
        if color:
            r.font.color.rgb = color
        if align is not None:
            p.alignment = align
        if after is not None:
            p.paragraph_format.space_after = Pt(after)
        return p

    n = [0]

    def secao(titulo):
        n[0] += 1
        p = para(f"{n[0]}. {titulo.upper()}", bold=True, size=11, after=4)
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.keep_with_next = True

    def bullets(items, vazio="Nenhum registro."):
        if not items:
            para(vazio, italic=True, color=GRAY)
        for it in items:
            p = doc.add_paragraph(it, style="List Bullet")
            p.paragraph_format.space_after = Pt(3)

    def tabela(header, rows, widths):
        t = doc.add_table(rows=1, cols=len(header))
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, h in enumerate(header):
            c = t.rows[0].cells[i]
            c.text = ""
            r = c.paragraphs[0].add_run(h)
            r.bold = True
            r.font.size = Pt(10)
            shade(c, "EDE7DC")
        for row in rows:
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = ""
                cells[i].paragraphs[0].add_run(str(v)).font.size = Pt(10)
        set_widths(t, widths)
        doc.add_paragraph().paragraph_format.space_after = Pt(2)
        return t

    # cabeçalho
    C = WD_ALIGN_PARAGRAPH.CENTER
    for linha, b in [(cfg.get("ata", "orgao"), True), (cfg.get("ata", "unidade"), True),
                     (cfg.get("ata", "subunidade"), False)]:
        if linha:
            para(linha, bold=b, size=10, align=C, after=0)
    para("", after=6)
    para("ATA DE REUNIÃO", bold=True, size=14, align=C, after=2)
    para(ata["titulo"], size=11, align=C, color=GRAY, after=12)

    # identificação
    t = doc.add_table(rows=0, cols=2)
    t.style = "Table Grid"
    for k, v in _identificacao(ata, meta):
        cells = t.add_row().cells
        cells[0].text, cells[1].text = "", ""
        cells[0].paragraphs[0].add_run(k).bold = True
        shade(cells[0], "F5F0E8")
        cells[1].paragraphs[0].add_run(v)
    set_widths(t, [4.5, 11.5])

    secao("Participantes")
    if ata["participantes"]:
        tabela(["Nome", "Cargo / unidade"],
               [(p["nome"], p["vinculo"] or "Não informado") for p in ata["participantes"]], [7, 9])
    else:
        para("Não informados.", italic=True, color=GRAY)

    secao("Pauta")
    if ata["pauta"]:
        for i, item in enumerate(ata["pauta"], 1):
            para(f"{i}. {item}", after=2)
    else:
        para("Não informada.", italic=True, color=GRAY)

    secao("Resumo")
    para(ata["resumo"] or "—").alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    secao("Relato da discussão")
    if not ata["discussao"]:
        para("Nenhum registro.", italic=True, color=GRAY)
    for i, d in enumerate(ata["discussao"], 1):
        p = para(f"{n[0]}.{i}. {d['item']}", bold=True, after=2)
        p.paragraph_format.keep_with_next = True
        for bloco in [b for b in d["sintese"].split("\n") if b.strip()]:
            para(bloco.strip()).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    secao("Deliberações")
    bullets(ata["deliberacoes"], "Não houve deliberações.")

    secao("Encaminhamentos")
    if ata["encaminhamentos"]:
        if meta.get("sem_prazo"):
            tabela(["Nº", "Ação", "Responsável"],
                   [(i, e["acao"], e["responsavel"]) for i, e in enumerate(ata["encaminhamentos"], 1)],
                   [1, 9.5, 5.5])
        else:
            tabela(["Nº", "Ação", "Responsável", "Prazo"],
                   [(i, e["acao"], e["responsavel"], e["prazo"]) for i, e in enumerate(ata["encaminhamentos"], 1)],
                   [1, 8.5, 3.8, 2.7])
    else:
        para("Não houve encaminhamentos.", italic=True, color=GRAY)

    secao("Pendências e pontos em aberto")
    bullets(ata["pendencias"], "Não há pendências registradas.")

    secao("Próxima reunião")
    para(ata["proxima_reuniao"])

    if ata["observacoes"]:
        secao("Observações")
        para(ata["observacoes"]).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    para("", after=6)
    para(_fecho(meta)).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    para(f"{cfg.get('ata', 'cidade', 'Belo Horizonte')}, {data_extenso(meta)}.", align=WD_ALIGN_PARAGRAPH.RIGHT, after=30)

    if meta.get("redator"):
        para("_" * 40, align=C, after=0)
        para(meta["redator"], align=C, after=0)
        para("Responsável pela redação", size=9, align=C, color=GRAY)

    foot = sec.footer.paragraphs[0]
    foot.alignment = C
    r = foot.add_run("Ata redigida a partir da transcrição automática do áudio da reunião. "
                     "Conferir antes de assinar ou divulgar.")
    r.font.size = Pt(8)
    r.font.color.rgb = GRAY

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


# ----------------------------------------------------------------- HTML ---

def to_html(ata: dict, meta: dict) -> str:
    """Versão para o corpo do e-mail (CSS inline, tabelas — compatível com Outlook)."""
    e = html.escape
    F = "font-family:Arial,Helvetica,sans-serif;"
    TXT = "color:#292524;font-size:14px;line-height:1.5;"
    MUTED = "color:#78716c;"
    TH = f"{F}font-size:12px;text-align:left;padding:6px 8px;background:#EDE7DC;border:1px solid #D6CCBC;"
    TD = f"{F}font-size:13px;padding:6px 8px;border:1px solid #E8DFD1;vertical-align:top;"
    n = [0]

    def h(t):
        n[0] += 1
        return (f'<h3 style="{F}font-size:13px;letter-spacing:.04em;color:#292524;margin:22px 0 8px;'
                f'border-bottom:1px solid #E8DFD1;padding-bottom:4px">{n[0]}. {e(t.upper())}</h3>')

    def ul(items, vazio):
        if not items:
            return f'<p style="{F}{TXT}{MUTED}font-style:italic">{e(vazio)}</p>'
        return f'<ul style="{F}{TXT}margin:0 0 0 18px;padding:0">' + "".join(
            f'<li style="margin-bottom:4px">{e(i)}</li>' for i in items) + "</ul>"

    def table(header, rows):
        return ('<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%">'
                "<tr>" + "".join(f'<th style="{TH}">{e(x)}</th>' for x in header) + "</tr>"
                + "".join("<tr>" + "".join(f'<td style="{TD}">{e(str(c))}</td>' for c in r) + "</tr>" for r in rows)
                + "</table>")

    p = lambda t, extra="": f'<p style="{F}{TXT}margin:0 0 10px;{extra}">{e(t)}</p>'  # noqa: E731

    out = [f'<div style="max-width:720px;{F}{TXT}">']
    cab = [x for x in [cfg.get("ata", "orgao"), cfg.get("ata", "unidade"), cfg.get("ata", "subunidade")] if x]
    out.append(f'<p style="{F}font-size:11px;{MUTED}text-align:center;margin:0 0 14px;letter-spacing:.03em">'
               + "<br>".join(e(c) for c in cab) + "</p>")
    out.append(f'<h2 style="{F}font-size:20px;text-align:center;margin:0">ATA DE REUNIÃO</h2>')
    out.append(f'<p style="{F}font-size:14px;{MUTED}text-align:center;margin:4px 0 18px">{e(ata["titulo"])}</p>')
    out.append('<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%">' + "".join(
        f'<tr><td style="{TD}background:#F5F0E8;font-weight:bold;width:170px">{e(k)}</td><td style="{TD}">{e(v)}</td></tr>'
        for k, v in _identificacao(ata, meta)) + "</table>")

    out.append(h("Participantes"))
    out.append(table(["Nome", "Cargo / unidade"], [(x["nome"], x["vinculo"] or "Não informado") for x in ata["participantes"]])
               if ata["participantes"] else p("Não informados.", MUTED))
    out.append(h("Pauta"))
    out.append(f'<ol style="{F}{TXT}margin:0 0 0 18px;padding:0">' + "".join(f"<li>{e(i)}</li>" for i in ata["pauta"]) + "</ol>"
               if ata["pauta"] else p("Não informada.", MUTED))
    out.append(h("Resumo"))
    out.append(p(ata["resumo"] or "—"))
    out.append(h("Relato da discussão"))
    for i, d in enumerate(ata["discussao"], 1):
        out.append(f'<p style="{F}{TXT}font-weight:bold;margin:12px 0 4px">{n[0]}.{i}. {e(d["item"])}</p>')
        for bloco in [b for b in d["sintese"].split("\n") if b.strip()]:
            out.append(p(bloco.strip(), "text-align:justify"))
    out.append(h("Deliberações"))
    out.append(ul(ata["deliberacoes"], "Não houve deliberações."))
    out.append(h("Encaminhamentos"))
    out.append(table(["Nº", "Ação", "Responsável"] + ([] if meta.get("sem_prazo") else ["Prazo"]),
                     [(i, x["acao"], x["responsavel"]) + (() if meta.get("sem_prazo") else (x["prazo"],))
                      for i, x in enumerate(ata["encaminhamentos"], 1)])
               if ata["encaminhamentos"] else p("Não houve encaminhamentos.", MUTED))
    out.append(h("Pendências e pontos em aberto"))
    out.append(ul(ata["pendencias"], "Não há pendências registradas."))
    out.append(h("Próxima reunião"))
    out.append(p(ata["proxima_reuniao"]))
    if ata["observacoes"]:
        out.append(h("Observações"))
        out.append(p(ata["observacoes"]))
    out.append(f'<p style="{F}{TXT}margin-top:22px;text-align:justify">{e(_fecho(meta))}</p>')
    out.append(f'<p style="{F}{TXT}text-align:right">{e(cfg.get("ata", "cidade", "Belo Horizonte"))}, {e(data_extenso(meta))}.</p>')
    out.append(f'<p style="{F}font-size:11px;{MUTED}border-top:1px solid #E8DFD1;padding-top:8px;margin-top:24px">'
               "Ata redigida a partir da transcrição automática do áudio da reunião. "
               "A versão em Word e a transcrição completa seguem em anexo.</p>")
    out.append("</div>")
    return "".join(out)


# ---------------------------------------------------------------- texto ---

def to_text(ata: dict, meta: dict) -> str:
    """Versão em texto puro (corpo alternativo do e-mail)."""
    L = ["ATA DE REUNIÃO", ata["titulo"], ""]
    L += [f"{k}: {v}" for k, v in _identificacao(ata, meta)]
    L += ["", "PARTICIPANTES"] + [f"- {p['nome']} ({p['vinculo'] or 'Não informado'})" for p in ata["participantes"]]
    L += ["", "PAUTA"] + [f"{i}. {x}" for i, x in enumerate(ata["pauta"], 1)]
    L += ["", "RESUMO", ata["resumo"], "", "RELATO DA DISCUSSÃO"]
    for d in ata["discussao"]:
        L += [f"* {d['item']}", d["sintese"], ""]
    L += ["DELIBERAÇÕES"] + [f"- {x}" for x in ata["deliberacoes"]]
    L += ["", "ENCAMINHAMENTOS"] + [f"{i}. {e['acao']} | {e['responsavel']}" + ("" if meta.get("sem_prazo") else f" | {e['prazo']}")
                                     for i, e in enumerate(ata["encaminhamentos"], 1)]
    L += ["", "PENDÊNCIAS"] + [f"- {x}" for x in ata["pendencias"]]
    L += ["", "PRÓXIMA REUNIÃO", ata["proxima_reuniao"]]
    if ata["observacoes"]:
        L += ["", "OBSERVAÇÕES", ata["observacoes"]]
    L += ["", _fecho(meta)]
    return "\n".join(L)
