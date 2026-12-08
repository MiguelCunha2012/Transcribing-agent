import os

import pytest
from docx import Document

from app_transcricao import word

from .test_resto import NOTAS

DADOS = {"id": "a" * 32, "nome": "aula", "origem": "youtube", "criado_em": "2026-12-08T10:00:00",
         "video_id": "dQw4w9WgXcQ", "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "duracao": 3725,
         "transcricao": "[00:00:01] Bom dia.\n[00:01:10] Regra da potência.", "notas": NOTAS,
         "momentos": [70], "anotacoes": "cai na prova"}


def test_word_tem_notas_transcricao_e_links(tmp_path):
    caminho = word.salvar(dict(DADOS), tmp_path)
    assert caminho.name == "2026-12-08 - Derivadas - básico.docx"
    doc = Document(str(caminho))
    titulos = [p.text.strip() for p in doc.paragraphs if p.style.name.startswith("Heading")]
    assert titulos[0] == "Resumo" and "Transcrição" in titulos and titulos[1].startswith("Regra da potência")
    texto = "\n".join(p.text for p in doc.paragraphs)
    assert "x² vira 2x" in texto and "Lista 3 até sexta" in texto and "Bom dia." in texto
    links = [r.target_ref for r in doc.part.rels.values() if r.reltype.endswith("/hyperlink")]
    assert "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=70s" in links


def test_salvar_de_novo_substitui_e_outro_nome_igual_ganha_numero(tmp_path):
    dados = dict(DADOS)
    a = word.salvar(dados, tmp_path)
    dados["arquivo_local"] = str(a)
    assert word.salvar(dados, tmp_path) == a          # mesma transcrição: substitui
    b = word.salvar(dict(DADOS), tmp_path)            # outra com o mesmo título: (2)
    assert b.name.endswith("(2).docx")
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]


def test_arquivo_aberto_no_word_da_erro_claro(tmp_path, monkeypatch):
    def negado(*a):
        raise PermissionError("em uso")
    monkeypatch.setattr(word.os, "replace", negado)
    with pytest.raises(word.ArquivoEmUso, match="aberto no Word"):
        word.salvar(dict(DADOS), tmp_path)
    assert not list(tmp_path.glob("*.docx*")) and not list(tmp_path.glob(".*.tmp"))
