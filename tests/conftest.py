"""Testes sem gastar cota: as funções que chamam o Gemini são trocadas por versões falsas."""
import numpy as np
import pytest
from google.genai import types

from app_transcricao import config


def resposta(texto: str, motivo: str = "STOP") -> types.GenerateContentResponse:
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part(text=texto)]),
        finish_reason=getattr(types.FinishReason, motivo))])


def tom(segundos: float, volume: int = 3000) -> np.ndarray:
    t = np.arange(int(segundos * config.TAXA)) / config.TAXA
    return (np.sin(2 * np.pi * 220 * t) * volume).astype(np.int16)


@pytest.fixture(autouse=True)
def pastas(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PASTA_DADOS", tmp_path / "dados")
    monkeypatch.setattr(config, "PASTA_SAIDAS", tmp_path / "saidas")
    monkeypatch.setenv("GEMINI_API_KEY", "chave-falsa-de-teste-1234567890")
    config.garantir_pastas()
    return tmp_path
