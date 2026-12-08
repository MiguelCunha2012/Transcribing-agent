"""Cada transcrição num .json próprio (gravação atômica), busca e preferências."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

from . import config

RE_ID = re.compile(r"^[0-9a-f]{32}$")
_trava = threading.Lock()


def novo_id() -> str:
    return uuid.uuid4().hex


def _caminho(id_: str) -> Path:
    if not RE_ID.match(id_ or ""):
        raise ValueError("id inválido")
    return config.PASTA_DADOS / f"{id_}.json"


def _gravar_atomico(caminho: Path, dados) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temp = caminho.with_suffix(caminho.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    # Fechar o app no meio não estraga nada. No Windows a troca falha se alguém
    # estiver lendo o arquivo naquele instante: tenta de novo por um momento.
    for tentativa in range(50):
        try:
            os.replace(temp, caminho)
            return
        except PermissionError:
            if tentativa == 49:
                temp.unlink(missing_ok=True)
                raise
            time.sleep(0.02)


def salvar(dados: dict) -> dict:
    dados.setdefault("id", novo_id())
    dados.setdefault("criado_em", datetime.now().isoformat(timespec="seconds"))
    dados["atualizado_em"] = datetime.now().isoformat(timespec="seconds")
    with _trava:
        _gravar_atomico(_caminho(dados["id"]), dados)
    return dados


def ler(id_: str) -> dict | None:
    try:
        caminho = _caminho(id_)
    except ValueError:
        return None
    for tentativa in range(50):
        try:
            with open(caminho, encoding="utf-8") as f:
                return json.load(f)
        except PermissionError:
            # No Windows, ler no exato instante da troca atômica é recusado: tenta de novo.
            if tentativa == 49:
                raise
            time.sleep(0.02)
        except (FileNotFoundError, json.JSONDecodeError):
            return None
    return None


def apagar(id_: str) -> None:
    _caminho(id_).unlink(missing_ok=True)


def todas() -> list[dict]:
    saida = []
    for arq in config.PASTA_DADOS.glob("*.json"):
        if not RE_ID.match(arq.stem):
            continue
        try:
            with open(arq, encoding="utf-8") as f:
                dados = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if eh_deste_app(dados):
            saida.append(dados)
    saida.sort(key=lambda d: d.get("criado_em", ""), reverse=True)
    return saida


def eh_deste_app(dados) -> bool:
    """Ignora arquivos que não são deste app (por exemplo, de outro programa na mesma pasta)."""
    return (isinstance(dados, dict) and isinstance(dados.get("nome"), str) and dados.get("nome")
            and dados.get("origem") in ("gravacao", "arquivo", "youtube"))


def _normal(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in sem_acento if not unicodedata.combining(c)).lower()


def buscar(termo: str) -> list[dict]:
    """Busca sem acento e em minúsculas, em título, texto e notas."""
    termo = _normal(termo.strip())
    lista = todas()
    if not termo:
        return lista
    return [d for d in lista
            if termo in _normal(" ".join([d.get("nome", ""), d.get("transcricao", ""),
                                          json.dumps(d.get("notas") or {}, ensure_ascii=False)]))]


# --------------------------------------------------------------------------- arquivos legíveis

def nome_arquivo(nome: str) -> str:
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", nome).strip(" .")
    return re.sub(r"\s+", " ", nome)[:100] or "Transcrição"


def caminho_livre(pasta: Path, base: str, extensao: str, atual: str | None = None) -> Path:
    """Dois nomes iguais ganham " (2)", " (3)"..."""
    pasta.mkdir(parents=True, exist_ok=True)
    candidato = pasta / f"{base}{extensao}"
    n = 2
    while candidato.exists() and str(candidato) != (atual or ""):
        candidato = pasta / f"{base} ({n}){extensao}"
        n += 1
    return candidato


# --------------------------------------------------------------------------- preferências

def _arq_pref() -> Path:
    return config.PASTA_DADOS / "preferencias.json"


def preferencias() -> dict:
    try:
        return json.loads(_arq_pref().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def salvar_preferencia(chave: str, valor) -> None:
    with _trava:
        pref = preferencias()
        pref[chave] = valor
        _gravar_atomico(_arq_pref(), pref)
