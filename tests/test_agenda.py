"""Agenda falsa: nada aqui fala com o Google nem com o Gemini."""
import json
import time
from datetime import datetime, timedelta

import httpx
import pytest

from app_transcricao import agenda, config, gemini, google_login, guardar, notas, transcrever, word
from app_transcricao.trabalhos import Gerente

from .conftest import resposta, tom


def evento(id_="e1", inicio=None, minutos=60, **extra):
    inicio = inicio or datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    return {"id": id_, "status": "confirmed", "summary": "Planejamento", "eventType": "default",
            "start": {"dateTime": inicio.astimezone().isoformat()},
            "end": {"dateTime": (inicio + timedelta(minutes=minutos)).astimezone().isoformat()}, **extra}


@pytest.fixture
def google(monkeypatch):
    """Conta conectada, com as respostas da API em `paginas`."""
    estado = {"paginas": [], "pedidos": []}
    (config.PASTA_DADOS / "token_agenda.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(google_login, "configurado", lambda: True)
    monkeypatch.setattr(agenda.login, "token", lambda interativo=True: "token-falso")

    def get(url, params, headers, timeout):
        estado["pedidos"].append(dict(params))
        item = estado["paginas"].pop(0)
        if isinstance(item, Exception):
            raise item
        codigo, corpo = item
        return httpx.Response(codigo, json=corpo)

    monkeypatch.setattr(httpx, "get", get)
    return estado


# --------------------------------------------------------------- eventos

def test_ignora_o_que_nao_e_reuniao():
    assert agenda.simplificar(evento(status="cancelled")) is None
    assert agenda.simplificar(evento(eventType="workingLocation")) is None
    assert agenda.simplificar(evento(attendees=[{"self": True, "responseStatus": "declined"}])) is None
    dia_inteiro = evento() | {"start": {"date": "2026-12-16"}, "end": {"date": "2026-12-17"}}
    assert agenda.simplificar(dia_inteiro) is None


def test_participantes_sem_sala_nem_recusas():
    ev = agenda.simplificar(evento(attendees=[
        {"email": "eu@x.com", "displayName": "Eu", "self": True}, {"email": "ana.souza@x.com"},
        {"email": "sala@x.com", "resource": True}, {"email": "bia@x.com", "responseStatus": "declined"}]))
    assert ev["participantes"] == ["Eu", "Ana Souza"]


def test_link_so_de_servicos_conhecidos():
    def link(**k):
        ev = agenda.simplificar(evento(**k))
        return ev["link"], ev["servico"]
    assert link(hangoutLink="https://meet.google.com/abc") == ("https://meet.google.com/abc", "Meet")
    assert link(description='<a href="https://empresa.zoom.us/j/1?pwd=a&amp;b=2">x</a>') == (
        "https://empresa.zoom.us/j/1?pwd=a&b=2", "Zoom")
    assert link(location="https://zoom.us.golpe.com/j/1") == (None, None)
    assert link(conferenceData={"entryPoints": [{"entryPointType": "video", "uri": "http://zoom.us/j/1"}]}) == (None, None)


# --------------------------------------------------------------- carregar

def test_carrega_paginas_e_pede_recorrentes_separados(google):
    google["paginas"] = [(200, {"items": [evento("a")], "nextPageToken": "p2"}), (200, {"items": [evento("b")]})]
    r = agenda.carregar()
    assert r["estado"] == "ok" and [e["id"] for e in r["eventos"]] == ["a", "b"] and not r["aviso"]
    assert google["pedidos"][0]["singleEvents"] == "true" and google["pedidos"][1]["pageToken"] == "p2"
    assert agenda.evento("b")["titulo"] == "Planejamento" and agenda.evento("zzz") is None


def test_sem_internet_mostra_a_ultima_lista(google):
    google["paginas"] = [(200, {"items": [evento("a")]}), httpx.ConnectError("sem rede")]
    agenda.carregar()
    r = agenda.carregar()
    assert r["estado"] == "ok" and [e["id"] for e in r["eventos"]] == ["a"] and "internet" in r["aviso"]


def test_autorizacao_revogada_pede_para_conectar(google):
    google["paginas"] = [(401, {})]
    r = agenda.carregar()
    assert r["estado"] == "desconectada" and "Conecte de novo" in r["aviso"]
    assert not agenda.login.conectado()


def test_api_desligada_explica(google):
    google["paginas"] = [(403, {"error": {"errors": [{"reason": "accessNotConfigured"}]}})]
    assert "Calendar API" in agenda.carregar()["aviso"]


def test_desconectar_apaga_token_e_lista(google):
    google["paginas"] = [(200, {"items": [evento("a")]})]
    agenda.carregar()
    assert agenda.desconectar()["estado"] == "desconectada"
    assert agenda.evento("a") is None


def test_atualizacao_de_rotina_nunca_abre_o_navegador(monkeypatch):
    login = google_login.Login("teste", ["x"])
    monkeypatch.setattr(login, "_autorizar", lambda: pytest.fail("abriu o navegador"))
    with pytest.raises(google_login.PrecisaConectar):
        login.token(interativo=False)


# --------------------------------------------------------------- gravar e notas

NOTAS = {"resumo": "Fechamos o escopo.", "decisoes": ["Lançar em janeiro"],
         "tarefas": [{"tarefa": "Enviar proposta", "responsavel": "Ana", "prazo": ""}],
         "assuntos": [{"titulo": "Escopo", "tempo": "00:00:01", "itens": [{"texto": "Três módulos", "detalhes": []}]}],
         "pendencias": ["Orçamento"]}


class GravacaoFalsa:
    def __init__(self, fonte, pasta, prefixo):
        self.fonte = fonte

    def iniciar(self):
        pass

    def encerrar(self, destino):
        destino.write_bytes(tom(5).tobytes())


def test_reuniao_ponta_a_ponta(tmp_path, monkeypatch):
    from app_transcricao.entradas import gravar
    monkeypatch.setattr(gravar, "Gravacao", GravacaoFalsa)
    pedidos = []

    def falso(contents, cfg, **kw):
        if cfg.response_schema:
            pedidos.append(contents)
            return resposta(json.dumps(NOTAS))
        pedidos.append(contents[-1].text)
        return resposta("[00:00:01] Ana: Vamos lançar em janeiro.")

    monkeypatch.setattr(gemini, "gerar", falso)
    ev = agenda.simplificar(evento(attendees=[{"email": "ana@x.com", "displayName": "Ana"}]))
    g = Gerente()
    id_ = g.iniciar_gravacao(ev["titulo"], "ambos", "notas", ev)["id"]
    with pytest.raises(RuntimeError, match="em andamento"):
        g.iniciar_gravacao("outra", "ambos", "notas")
    assert len(guardar.todas()) == 1
    g.encerrar(id_)
    for _ in range(100):
        d = guardar.ler(id_)
        if d["fase"] in ("concluida", "erro"):
            break
        time.sleep(0.05)
    assert d["fase"] == "concluida", d
    assert "desta reunião" in pedidos[0] and "Ana" in pedidos[0] and "Pessoa 1" in pedidos[0]
    assert "transcrição de uma reunião" in pedidos[1]
    assert d["notas"]["titulo"] == "Planejamento" and d["evento"]["id"] == "e1"

    secoes = notas.secoes(d)
    assert [s["titulo"] for s in secoes] == ["Resumo", "Decisões", "Tarefas", "Escopo", "Pendências", "Convidados"]
    assert secoes[2]["itens"][0]["detalhes"] == ["Responsável: Ana"]  # prazo vazio não aparece
    assert "Lançar em janeiro" in notas.html_doc(d)
    from docx import Document
    texto = "\n".join(p.text for p in Document(str(word.salvar(d, tmp_path))).paragraphs)
    assert "Enviar proposta" in texto and texto.splitlines()[1].startswith("Reunião")


def test_aula_continua_com_o_pedido_de_aula():
    assert "desta aula ou vídeo" in transcrever.instrucao("x")
    assert "Convidados" not in transcrever.instrucao("x", participantes=[])
