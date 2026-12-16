"""Google Drive (opcional): escolher/criar pasta e subir as notas como Google Docs.

Precisa do escopo do Drive completo: o `drive.file` não deixa criar arquivos
numa pasta que o app não criou.

Configuração: crie um "ID do cliente OAuth" do tipo "App para computador" no
Google Cloud, baixe o JSON e salve como `credentials.json` na raiz do projeto
(ou em ~/.transcricao_aulas/).
"""
from __future__ import annotations

import json
import re
import uuid

from . import google_login

ESCOPOS = ["https://www.googleapis.com/auth/drive"]
API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,webViewLink"
PASTA_MIME = "application/vnd.google-apps.folder"
RE_PASTA = re.compile(r"^[A-Za-z0-9_-]{1,120}$")

login = google_login.Login("drive", ESCOPOS)
configurado = google_login.configurado
conectado = login.conectado
desconectar = login.desconectar


class DriveErro(Exception):
    pass


def _pedir(metodo: str, url: str, **kw) -> dict:
    import httpx
    cab = kw.pop("headers", {})
    cab["Authorization"] = f"Bearer {login.token()}"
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
