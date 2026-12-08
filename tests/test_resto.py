import json
import threading
import time

from app_transcricao import gemini, guardar, notas
from app_transcricao.entradas import youtube
from app_transcricao.trabalhos import Gerente

from .conftest import resposta, tom

NOTAS = {
    "titulo": "Derivadas 🚀 | básico", "resumo": "Aula sobre derivadas.",
    "assuntos": [{"titulo": "Regra da potência", "tempo": "00:01:10",
                  "itens": [{"texto": "d/dx x^n = n x^(n-1)", "detalhes": ["x² vira 2x"]}]}],
    "conceitos": [{"termo": "Derivada", "definicao": "taxa de variação"}],
    "perguntas": [{"pergunta": "Derivada de x³?", "resposta": "3x²"}],
    "tarefas": ["Lista 3 até sexta"],
}


def test_links_do_youtube():
    ok = ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtu.be/dQw4w9WgXcQ?t=3",
          "https://m.youtube.com/watch?feature=x&v=dQw4w9WgXcQ", "https://www.youtube.com/shorts/dQw4w9WgXcQ",
          "https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=1", "https://youtube.com/live/dQw4w9WgXcQ",
          "https://www.youtube.com/embed/dQw4w9WgXcQ"]
    assert all(youtube.codigo_do_video(u) == "dQw4w9WgXcQ" for u in ok)
    assert youtube.codigo_do_video("https://vimeo.com/123") is None


def test_secoes_md_html_e_titulo():
    dados = {"nome": "aula", "criado_em": "2026-12-07T10:00:00", "video_id": "dQw4w9WgXcQ",
             "transcricao": "[00:00:01] oi <b>", "notas": NOTAS, "momentos": [65], "anotacoes": "cai na prova"}
    titulos = [s["titulo"] for s in notas.secoes(dados)]
    assert titulos == ["Resumo", "Regra da potência", "Conceitos", "Perguntas para revisar", "Tarefas",
                       "Momentos marcados", "Anotações"]
    assert notas.titulo_doc(dados) == "2026-12-07 - Derivadas - básico"
    h = notas.html_doc(dados)
    assert "&lt;b&gt;" in h and "<h2>Conceitos</h2>" in h


def test_busca_sem_acento_e_nomes_repetidos(pastas):
    guardar.salvar({"nome": "Aula de Física", "origem": "arquivo", "transcricao": "energia"})
    guardar.salvar({"nome": "Outra", "origem": "youtube", "transcricao": "nada", "notas": {"resumo": "Óptica"}})
    assert [d["nome"] for d in guardar.buscar("fisica")] == ["Aula de Física"]
    assert [d["nome"] for d in guardar.buscar("OPTICA")] == ["Outra"]


def _esperar(gerente, id_, fases=("concluida", "erro", "cancelada")):
    for _ in range(200):
        d = guardar.ler(id_)
        if d and d.get("fase") in fases and not gerente.ativos.get(id_):
            return d
        time.sleep(0.05)
    raise AssertionError(guardar.ler(id_))


def test_arquivo_ponta_a_ponta(pastas, monkeypatch):
    def extrair(caminho, destino, cancelar):
        destino.write_bytes(tom(30).tobytes())
        return 30.0

    def falso(contents, cfg, **kw):
        if cfg.response_schema:
            return resposta(json.dumps(NOTAS))
        return resposta("Aqui está:\n[00:00:01] Olá\n[00:00:20] Tchau")

    monkeypatch.setattr(gemini, "gerar", falso)
    eventos = []
    g = Gerente(ao_mudar=eventos.append, extrair_som=extrair)
    item = g.enviar_arquivo(str(pastas / "aula.mp4"), "notas")
    d = _esperar(g, item["id"])
    assert d["fase"] == "concluida", d
    assert d["transcricao"] == "[00:00:01] Olá\n[00:00:20] Tchau"
    assert d["notas"]["titulo"].startswith("Derivadas") and d["nova"]
    assert any(e["item"]["etapa"] == "Na fila" for e in eventos if e["tipo"] == "trabalho")
    assert not list((pastas / "dados" / "tmp").glob("*.raw"))


def test_erro_e_tentar_de_novo_e_notas_depois(pastas, monkeypatch):
    def extrair(caminho, destino, cancelar):
        destino.write_bytes(tom(5).tobytes())
        return 5.0

    falhar = {"sim": True}

    def falso(contents, cfg, **kw):
        if falhar["sim"]:
            raise gemini.GeminiErro("O Gemini continua sobrecarregado.")
        if cfg.response_schema:
            return resposta(json.dumps(NOTAS))
        return resposta("[00:00:01] Oi")

    monkeypatch.setattr(gemini, "gerar", falso)
    g = Gerente(extrair_som=extrair)
    id_ = g.enviar_arquivo(str(pastas / "a.mp3"), "texto")["id"]
    d = _esperar(g, id_)
    assert d["fase"] == "erro" and d["pode_repetir"]
    falhar["sim"] = False
    g.tentar_de_novo(id_)
    d = _esperar(g, id_)
    assert d["fase"] == "concluida" and not d.get("notas")
    g.gerar_notas(id_)
    time.sleep(0.05)
    d = _esperar(g, id_)
    assert d["notas"]["resumo"] == "Aula sobre derivadas."


def test_uma_transcricao_por_vez(pastas, monkeypatch):
    dentro, maximo, trava = [0], [0], threading.Lock()

    def extrair(caminho, destino, cancelar):
        destino.write_bytes(tom(5).tobytes())
        return 5.0

    def falso(contents, cfg, **kw):
        with trava:
            dentro[0] += 1
            maximo[0] = max(maximo[0], dentro[0])
        time.sleep(0.1)
        with trava:
            dentro[0] -= 1
        return resposta("[00:00:01] Oi")

    monkeypatch.setattr(gemini, "gerar", falso)
    g = Gerente(extrair_som=extrair)
    ids = [g.enviar_arquivo(str(pastas / f"{n}.mp3"), "texto")["id"] for n in range(3)]
    for i in ids:
        assert _esperar(g, i)["fase"] == "concluida"
    assert maximo[0] == 1


def test_interrompida_vira_erro_com_wav(pastas):
    raw = pastas / "dados" / "tmp"
    raw.mkdir(parents=True, exist_ok=True)
    arq = raw / "x.raw"
    arq.write_bytes(tom(3).tobytes())
    d = guardar.salvar({"nome": "grav", "origem": "gravacao", "fase": "processando", "raw": str(arq)})
    Gerente()
    d = guardar.ler(d["id"])
    assert d["fase"] == "erro" and d["pode_repetir"] and d["wav"].endswith(".wav")
    assert not arq.exists()


def test_duracao_youtube_pula_modelo_desligado(monkeypatch):
    from google.genai import errors

    from app_transcricao import config

    class Contagem:
        total_tokens = 25476

    class Cli:
        chamadas = []

        class models:  # noqa: N801
            @staticmethod
            def count_tokens(model, contents):
                Cli.chamadas.append(model)
                if model == "velho":
                    raise errors.ClientError(404, {"error": {"code": 404, "status": "NOT_FOUND",
                                                             "message": "models/velho is not found for API version v1"}})
                return Contagem()

    monkeypatch.setattr(gemini, "cliente", lambda: Cli)
    monkeypatch.setattr(config, "modelos", lambda: ["velho", "novo"])
    assert round(youtube.duracao("3L5WKDe_mdo")) == 760
    assert Cli.chamadas == ["velho", "novo"]


def test_duracao_youtube_video_privado(monkeypatch):
    import pytest
    from google.genai import errors

    from app_transcricao import config

    class Cli:
        class models:  # noqa: N801
            @staticmethod
            def count_tokens(model, contents):
                raise errors.ClientError(403, {"error": {"code": 403, "message": "video not accessible"}})

    monkeypatch.setattr(gemini, "cliente", lambda: Cli)
    monkeypatch.setattr(config, "modelos", lambda: ["a", "b"])
    with pytest.raises(gemini.GeminiErro, match="públicos"):
        youtube.duracao("xxxxxxxxxxx")


def test_ignora_arquivos_de_outro_app(pastas):
    from app_transcricao import config
    alheio = {"id": "b" * 32, "titulo": "Do Thurmond", "duracao": "31 min", "origem": "youtube"}
    (config.PASTA_DADOS / f"{'b' * 32}.json").write_text(json.dumps(alheio), encoding="utf-8")
    guardar.salvar({"nome": "Minha", "origem": "arquivo"})
    assert [d["nome"] for d in guardar.todas()] == ["Minha"]
