"""Gera o arquivo Word (.docx) a partir da mesma lista de seções da tela e do Drive."""
from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from . import guardar, notas
from .transcrever import hms

AZUL = RGBColor(0x30, 0x56, 0xD3)
CINZA = RGBColor(0x5F, 0x66, 0x73)
ORIGENS = {"gravacao": "Gravação", "arquivo": "Arquivo", "youtube": "YouTube"}


class ArquivoEmUso(Exception):
    pass


def _link(paragrafo, url: str, texto: str, negrito: bool = False):
    """python-docx não tem hiperlink pronto: monta o XML à mão."""
    rid = paragrafo.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    hl = OxmlElement("w:hyperlink")
    hl.set(qn("r:id"), rid)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    cor = OxmlElement("w:color")
    cor.set(qn("w:val"), "3056D3")
    props.append(cor)
    sub = OxmlElement("w:u")
    sub.set(qn("w:val"), "single")
    props.append(sub)
    if negrito:
        props.append(OxmlElement("w:b"))
    run.append(props)
    t = OxmlElement("w:t")
    t.text = texto
    t.set(qn("xml:space"), "preserve")
    run.append(t)
    hl.append(run)
    paragrafo._p.append(hl)


def _tempo(paragrafo, dados: dict, segundos: int, rotulo: str | None = None):
    rotulo = rotulo or hms(segundos)
    url = notas.link_tempo(dados, segundos)
    if url:
        _link(paragrafo, url, rotulo)
    else:
        r = paragrafo.add_run(rotulo)
        r.font.color.rgb = AZUL


def documento(dados: dict) -> Document:
    doc = Document()
    estilo = doc.styles["Normal"]
    estilo.font.name = "Calibri"
    estilo.font.size = Pt(11)

    titulo = (dados.get("notas") or {}).get("titulo") or dados.get("nome") or "Transcrição"
    doc.add_heading(notas.RE_EMOJI.sub("", titulo).strip(), level=0)
    meta = doc.add_paragraph()
    partes = ["Reunião" if dados.get("evento") else ORIGENS.get(dados.get("origem"), ""), (dados.get("criado_em") or "")[:10]]
    if dados.get("duracao"):
        partes.append(hms(dados["duracao"]))
    r = meta.add_run(" · ".join(p for p in partes if p))
    r.font.color.rgb = CINZA
    if dados.get("url"):
        meta.add_run("  ·  ").font.color.rgb = CINZA
        _link(meta, dados["url"], dados["url"])

    for s in notas.secoes(dados):
        h = doc.add_heading(s["titulo"], level=1)
        if s["tempo"] is not None:
            h.add_run("  ")
            _tempo(h, dados, s["tempo"])
        for p in s["paragrafos"]:
            doc.add_paragraph(p)
        for item in s["itens"]:
            p = doc.add_paragraph(style="List Bullet")
            if item.get("tempo") is not None:
                _tempo(p, dados, item["tempo"])
            else:
                p.add_run(item["texto"])
            for d in item["detalhes"]:
                doc.add_paragraph(d, style="List Bullet 2")

    doc.add_heading("Transcrição", level=1)
    for linha in (dados.get("transcricao") or "").splitlines():
        if not linha.strip():
            continue
        p = doc.add_paragraph()
        m = re.match(r"^\[(\d{2}):(\d{2}):(\d{2})\]\s*(.*)$", linha)
        if m:
            seg = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            _tempo(p, dados, seg, f"[{hms(seg)}]")
            p.add_run(" " + m.group(4))
        else:
            p.add_run(linha).italic = True
    return doc


def salvar(dados: dict, pasta: Path) -> Path:
    """Salva "AAAA-MM-DD - título.docx" na pasta escolhida.

    Salvar de novo na mesma pasta substitui o arquivo anterior desta transcrição;
    um outro arquivo com o mesmo nome ganha " (2)", " (3)"...
    """
    pasta = Path(pasta)
    if not pasta.is_dir():
        raise FileNotFoundError("A pasta escolhida não existe mais.")
    base = guardar.nome_arquivo(notas.titulo_doc(dados))
    destino = guardar.caminho_livre(pasta, base, ".docx", dados.get("arquivo_local"))
    temp = pasta / f".{uuid.uuid4().hex}.docx.tmp"
    documento(dados).save(str(temp))
    try:
        os.replace(temp, destino)
    except PermissionError as e:
        temp.unlink(missing_ok=True)
        raise ArquivoEmUso(f"O arquivo \"{destino.name}\" está aberto no Word. Feche-o e tente de novo.") from e
    return destino
