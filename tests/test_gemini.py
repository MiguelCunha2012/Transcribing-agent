import pytest
from google.genai import errors

from app_transcricao import config, gemini

from .conftest import resposta


class ClienteFalso:
    def __init__(self, roteiro):
        self.roteiro = roteiro  # modelo -> lista de respostas/erros
        self.chamadas = []
        self.models = self

    def generate_content(self, model, contents, config):
        self.chamadas.append(model)
        fila = self.roteiro[model]
        item = fila.pop(0) if len(fila) > 1 else fila[0]
        if isinstance(item, Exception):
            raise item
        return item


def e503():
    return errors.ServerError(503, {"error": {"code": 503, "message": "overloaded", "status": "UNAVAILABLE"}})


def e429(texto):
    return errors.ClientError(429, {"error": {"code": 429, "message": texto, "status": "RESOURCE_EXHAUSTED"}})


@pytest.fixture
def usar(monkeypatch):
    def _usar(roteiro):
        cli = ClienteFalso(roteiro)
        monkeypatch.setattr(gemini, "cliente", lambda: cli)
        monkeypatch.setattr(config, "modelos", lambda: list(roteiro))
        esperas = []
        monkeypatch.setattr(gemini, "esperar", lambda s, *a, **k: esperas.append(s))
        cli.esperas = esperas
        return cli
    return _usar


def test_503_troca_de_modelo_na_hora(usar):
    cli = usar({"a": [e503()], "b": [resposta("ok")]})
    r = gemini.gerar("x", gemini.config_texto(0.1))
    assert gemini.texto_e_motivo(r) == ("ok", "STOP")
    assert cli.chamadas == ["a", "b"] and cli.esperas == []


def test_cota_do_dia_pula_e_por_minuto_espera(usar):
    cli = usar({"a": [e429("Quota GenerateRequestsPerDayPerProjectPerModel exceeded")],
                "b": [e429("per minute, retryDelay: '7s'"), resposta("ok")]})
    gemini.gerar("x", gemini.config_texto(0.1))
    assert cli.chamadas == ["a", "b", "b"]
    assert cli.esperas == [8]


def test_todos_sobrecarregados_esperam_e_recomecam(usar):
    cli = usar({"a": [e503(), e503(), resposta("ok")], "b": [e503()]})
    gemini.gerar("x", gemini.config_texto(0.1))
    assert cli.esperas == [20, 60]


def test_cota_acabou_em_todos(usar):
    usar({"a": [e429("PerDay")], "b": [errors.ClientError(404, {"error": {"code": 404, "message": "nf"}})]})
    with pytest.raises(gemini.GeminiErro, match="cota"):
        gemini.gerar("x", gemini.config_texto(0.1))


def test_config_tem_pensamento_baixo():
    cfg = gemini.config_texto(0.1)
    assert cfg.thinking_config.thinking_level.name.lower() == "low"
    assert cfg.max_output_tokens == 65536
