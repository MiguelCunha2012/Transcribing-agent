"""Configuração: chaves, modelos e pastas."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PACOTE = Path(__file__).resolve().parent
RAIZ = PACOTE.parent
ARQUIVO_ENV = RAIZ / ".env"
load_dotenv(ARQUIVO_ENV)

# Áudio: sempre 16 kHz, 1 canal, 16 bits (formato de fala do Gemini; 1 h ≈ 115 MB).
TAXA = 16000

PASTA_DADOS = Path(os.environ.get("TRANSCRICOES_DADOS") or Path.home() / ".assistente_transcricoes")
PASTA_SAIDAS = Path(os.environ.get("TRANSCRICOES_SAIDAS") or Path.home() / "Documents") / "Transcrições"

# O lite fica por último: em 03/12/2026, quatro modelos deram 503 ao mesmo tempo e só ele respondeu.
# Cada modelo tem cota diária própria no plano gratuito, então mais modelos = mais folga.
# (O gemini-3-flash-preview foi desligado pelo Google em dez/2026: dá 404.)
MODELOS_PADRAO = [
    "gemini-3.5-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash-lite",
]


def modelos() -> list[str]:
    preferido = os.environ.get("GEMINI_MODELO_TEXTO", "").strip()
    lista = list(MODELOS_PADRAO)
    if preferido:
        lista = [preferido] + [m for m in lista if m != preferido]
    return lista


def chave_gemini() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip()


def salvar_chave_gemini(chave: str) -> None:
    """Grava/atualiza GEMINI_API_KEY no .env do projeto."""
    chave = chave.strip()
    linhas = []
    if ARQUIVO_ENV.exists():
        linhas = [l for l in ARQUIVO_ENV.read_text(encoding="utf-8").splitlines()
                  if not l.strip().startswith("GEMINI_API_KEY=")]
    linhas.append(f"GEMINI_API_KEY={chave}")
    ARQUIVO_ENV.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    os.environ["GEMINI_API_KEY"] = chave


def garantir_pastas() -> None:
    PASTA_DADOS.mkdir(parents=True, exist_ok=True)
    PASTA_SAIDAS.mkdir(parents=True, exist_ok=True)
