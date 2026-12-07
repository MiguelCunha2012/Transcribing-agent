import numpy as np
import pytest

from app_transcricao import gemini, transcrever as tr
from app_transcricao.transcrever import FonteAudio, _arrumar, dividir, montar_texto

from .conftest import resposta, tom


# --------------------------------------------------------------- _arrumar

def test_corta_conversa_e_le_minuto_com_sobra():
    texto = ("Com certeza! Aqui está a transcrição:\n\n"
             "[00:00:02] Bom dia, turma.\n"
             "[00:05:00] Agora derivadas.\n"
             "[10:00:01] No minuto dez, integrais.\n"
             "Espero ter ajudado!")
    linhas, cortado = _arrumar(texto, 0, 5400)
    assert [t for t, _ in linhas] == [2, 300, 601]
    assert linhas[0][1] == "Bom dia, turma."
    assert not cortado


def test_tempo_relativo_ao_trecho_soma_o_inicio():
    linhas, _ = _arrumar("[00:00:05] a\n[00:10:00] b", 3600, 7200)
    assert [t for t, _ in linhas] == [3605, 4200]


def test_tempo_contado_do_video_nao_soma():
    linhas, _ = _arrumar("[01:00:03] a\n[01:10:00] b", 3600, 7200)
    assert [t for t, _ in linhas] == [3603, 4200]


def test_nao_volta_no_tempo_e_repete_o_anterior():
    linhas, _ = _arrumar("[00:10:00] a\n[00:02:00] b\n[00:11:00] c", 0, 5400)
    assert [t for t, _ in linhas] == [600, 600, 660]


def test_paragrafo_sem_tempo_junta_ao_anterior_e_sem_fala():
    linhas, _ = _arrumar("[00:00:01] começo\ncontinua aqui\n[00:00:30] fim", 0, 100)
    assert linhas[0][1] == "começo continua aqui"
    assert _arrumar("[sem fala]", 0, 100)[0] == []


def test_marca_de_corte_preservada():
    linhas, cortado = _arrumar("[00:00:01] a\n" + tr.MARCA_CORTE, 0, 100)
    assert cortado and len(linhas) == 1
    assert montar_texto(linhas, cortado).endswith(tr.MARCA_CORTE)


def test_dividir_junta_restinho():
    assert dividir(3600 + 200, 3600) == [(0.0, 3800.0)]
    assert dividir(7200 + 600, 3600) == [(0.0, 3600.0), (3600.0, 7200.0), (7200.0, 7800.0)]


# --------------------------------------------------------------- transcrever

def _raw(tmp_path, som):
    p = tmp_path / "a.raw"
    p.write_bytes(som.tobytes())
    return p


def test_continua_quando_a_resposta_corta(tmp_path, monkeypatch):
    raw = _raw(tmp_path, tom(120))
    pedidos = []
    respostas = [
        resposta("[00:00:01] um\n[00:00:40] dois\n[00:01:10] tr", "MAX_TOKENS"),
        resposta("[00:00:00] três completo\n[00:00:30] quatro"),
    ]

    def falso(contents, cfg, **kw):
        pedidos.append(contents)
        return respostas[len(pedidos) - 1]

    monkeypatch.setattr(gemini, "gerar", falso)
    texto = tr.transcrever(FonteAudio(raw, "aula"))
    assert texto.splitlines() == ["[00:00:01] um", "[00:00:40] dois",
                                  "[00:01:10] três completo", "[00:01:40] quatro"]
    # a continuação pediu só o resto do áudio (de 70 s até 120 s) com contexto
    instr = pedidos[1][-1].text
    assert "não repita" in instr and "dois" in instr


def test_silencio_nao_gasta_pedido(tmp_path, monkeypatch):
    raw = _raw(tmp_path, np.zeros(16000 * 30, dtype=np.int16))
    monkeypatch.setattr(gemini, "gerar", lambda *a, **k: pytest.fail("não devia pedir"))
    with pytest.raises(gemini.GeminiErro) as e:
        tr.transcrever(FonteAudio(raw, "mudo"))
    assert not e.value.pode_repetir


def test_recusa_vira_erro_claro(tmp_path, monkeypatch):
    raw = _raw(tmp_path, tom(10))
    monkeypatch.setattr(gemini, "gerar", lambda *a, **k: resposta("", "RECITATION"))
    with pytest.raises(gemini.GeminiErro, match="recusou"):
        tr.transcrever(FonteAudio(raw, "x"))
