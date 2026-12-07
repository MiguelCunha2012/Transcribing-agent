"""Google Drive (opcional): escolher/criar pasta e subir as notas como Google Docs.

Precisa do escopo do Drive completo: o `drive.file` não deixa criar arquivos
numa pasta que o app não criou.

Configuração: crie um "ID do cliente OAuth" do tipo "App para computador" no
Google Cloud, baixe o JSON e salve como `credentials.json` na raiz do projeto
(ou em ~/.assistente_transcricoes/).
"""
from __future__ import annotations

import json
import re
import threading
import uuid

import httpx

from . import config

ESCOPOS = ["https://www.googleapis.com/auth/drive"]
API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,webViewLink"
PASTA_MIME = "application/vnd.google-apps.folder"
RE_PASTA = re.compile(r"^[A-Za-z0-9_-]{1,120}$")

_trava = threading.Lock()
_credenciais = None


class DriveErro(Exception):
    pass


def _arquivo_cliente():
    for p in (config.RAIZ / "credentials.json", config.PASTA_DADOS / "credentials.json"):
        if p.exists():
            return p
    return None


def _arquivo_token():
    return config.PASTA_DADOS / "token_drive.json"


def configurado() -> bool:
    return _arquivo_cliente() is not None


def conectado() -> bool:
    return _arquivo_token().exists()


def _token() -> str:
    """Token de acesso; na primeira vez abre o navegador para o usuário autorizar."""
    global _credenciais
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    with _trava:
        if _credenciais is None and _arquivo_token().exists():
            _credenciais = Credentials.from_authorized_user_file(str(_arquivo_token()), ESCOPOS)
        if _credenciais and _credenciais.valid:
            return _credenciais.token
        if _credenciais and _credenciais.expired and _credenciais.refresh_token:
            try:
                _credenciais.refresh(Request())
            except Exception:  # noqa: BLE001
                _credenciais = None
        if not (_credenciais and _credenciais.valid):
            cliente = _arquivo_cliente()
            if cliente is None:
                raise DriveErro("Falta o credentials.json do Google (veja o README).")
            from google_auth_oauthlib.flow import InstalledAppFlow
            fluxo = InstalledAppFlow.from_client_secrets_file(str(cliente), ESCOPOS)
            _credenciais = fluxo.run_local_server(port=0, open_browser=True)
        _arquivo_token().write_text(_credenciais.to_json(), encoding="utf-8")
        return _credenciais.token


def desconectar() -> None:
    global _credenciais
    with _trava:
        _credenciais = None
        _arquivo_token().unlink(missing_ok=True)


def _pedir(metodo: str, url: str, **kw) -> dict:
    cab = kw.pop("headers", {})
    cab["Authorization"] = f"Bearer {_token()}"
    r = httpx.request(metodo, url, headers=cab, timeout=60, **kw)
    if r.status_code >= 400:
        raise DriveErro(f"O Drive respondeu {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}


def _checar_id(pasta_id: str) -> str:
    if not RE_PASTA.match(pasta_id or ""):
        raise DriveErro("Pasta inválida.")
    return pasta_id


def _aspas(texto: str) -> str:
    return texto.replace("\\", "\\\\").replace("'", "\\'")


def listar(pasta_id: str = "root") -> dict:
    """Pastas dentro de uma pasta, com a trilha (breadcrumb)."""
    _checar_id(pasta_id)
    dados = _pedir("GET", API, params={
        "q": f"'{pasta_id}' in parents and mimeType='{PASTA_MIME}' and trashed=false",
        "fields": "files(id,name)", "orderBy": "name", "pageSize": 200,
    })
    return {"pasta": pasta_id, "trilha": trilha(pasta_id), "pastas": dados.get("files", [])}


def buscar(nome: str) -> dict:
    dados = _pedir("GET", API, params={
        "q": f"name contains '{_aspas(nome)}' and 'me' in owners and mimeType='{PASTA_MIME}' and trashed=false",
        "fields": "files(id,name)", "orderBy": "name", "pageSize": 50,
    })
    return {"pasta": None, "trilha": [], "pastas": dados.get("files", [])}


def trilha(pasta_id: str) -> list[dict]:
    caminho = []
    atual = pasta_id
    for _ in range(15):
        if atual == "root":
            caminho.append({"id": "root", "name": "Meu Drive"})
            break
        info = _pedir("GET", f"{API}/{_checar_id(atual)}", params={"fields": "id,name,parents"})
        pais = info.get("parents") or []
        if not pais:  # a raiz real tem nome "Meu Drive"
            caminho.append({"id": info["id"], "name": "Meu Drive"})
            break
        caminho.append({"id": info["id"], "name": info.get("name", "")})
        atual = pais[0]
    return list(reversed(caminho))


def criar_pasta(nome: str, pai: str = "root") -> dict:
    nome = nome.strip()
    if not nome:
        raise DriveErro("Dê um nome à pasta.")
    return _pedir("POST", API, params={"fields": "id,name"},
                  json={"name": nome, "mimeType": PASTA_MIME, "parents": [_checar_id(pai)]})


def subir_doc(titulo: str, html_texto: str, pasta_id: str) -> str:
    """Envio multipart/related; o próprio Drive converte o HTML em Google Docs."""
    meta = {"name": titulo, "mimeType": "application/vnd.google-apps.document", "parents": [_checar_id(pasta_id)]}
    fronteira = f"==={uuid.uuid4().hex}==="
    corpo = (
        f"--{fronteira}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
        f"--{fronteira}\r\nContent-Type: text/html; charset=UTF-8\r\n\r\n{html_texto}\r\n--{fronteira}--"
    ).encode("utf-8")
    r = _pedir("POST", UPLOAD, content=corpo,
               headers={"Content-Type": f"multipart/related; boundary={fronteira}"})
    return r.get("webViewLink") or f"https://docs.google.com/document/d/{r['id']}/edit"
