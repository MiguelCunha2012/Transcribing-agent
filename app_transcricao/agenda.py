"""Google Agenda: compromissos de hoje e amanhã, só leitura.

A tela recebe os eventos já simplificados e devolve só o id; o link da chamada
e os participantes são lidos daqui, nunca da página.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse

from . import config, google_login, guardar

log = logging.getLogger(__name__)

API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
CAMPOS = ("nextPageToken,items(id,status,eventType,summary,location,description,hangoutLink,start,end,"
          "conferenceData/entryPoints(entryPointType,uri),attendees(email,displayName,self,resource,responseStatus))")
MAX_PARTICIPANTES = 30
# Só abrimos chamadas destes serviços: o convite pode ter sido escrito por qualquer pessoa.
SERVICOS = {"meet.google.com": "Meet", "zoom.us": "Zoom", "teams.microsoft.com": "Teams",
            "teams.live.com": "Teams", "webex.com": "Webex"}
RE_URL = re.compile(r"https://[^\s<>\"']+")

login = google_login.Login("agenda", ["https://www.googleapis.com/auth/calendar.events.readonly"])


class AgendaErro(Exception):
    pass


# --------------------------------------------------------------------------- eventos

def _servico(url: str) -> str | None:
    partes = urlparse(url or "")
    host = (partes.hostname or "").lower()
    if partes.scheme != "https":
        return None
    return next((nome for dominio, nome in SERVICOS.items() if host == dominio or host.endswith("." + dominio)), None)


def _link(ev: dict) -> str | None:
    candidatos = [ev.get("hangoutLink") or ""]
    candidatos += [p.get("uri", "") for p in (ev.get("conferenceData") or {}).get("entryPoints", [])
                   if p.get("entryPointType") == "video"]
    for campo in ("location", "description"):
        candidatos += [u.replace("&amp;", "&").rstrip(".,;)") for u in RE_URL.findall(ev.get(campo) or "")]
    return next((u for u in candidatos if _servico(u)), None)


def _participantes(ev: dict) -> list[str]:
    nomes = []
    for p in ev.get("attendees") or []:
        if p.get("resource") or p.get("responseStatus") == "declined":
            continue  # sala de reunião, ou quem avisou que não vai
        # Sem nome no convite: usa o começo do e-mail ("ana.souza" -> "Ana Souza").
        nome = p.get("displayName") or re.sub(r"[._\-+]+", " ", (p.get("email") or "").split("@")[0]).title()
        nome = re.sub(r"\s+", " ", nome).strip()[:80]
        if nome and nome not in nomes:
            nomes.append(nome)
    return nomes[:MAX_PARTICIPANTES]


def simplificar(ev: dict) -> dict | None:
    """Evento do Google -> o que o app usa; None se não for uma reunião que interesse."""
    if ev.get("status") == "cancelled" or ev.get("eventType", "default") not in ("default", "fromGmail"):
        return None
    inicio, fim = (ev.get("start") or {}).get("dateTime"), (ev.get("end") or {}).get("dateTime")
    if not inicio or not fim:
        return None  # dia inteiro
    if any(p.get("self") and p.get("responseStatus") == "declined" for p in ev.get("attendees") or []):
        return None
    link = _link(ev)
    return {
        "id": ev["id"],
        "titulo": re.sub(r"\s+", " ", ev.get("summary") or "").strip()[:120] or "(sem título)",
        "inicio": datetime.fromisoformat(inicio).astimezone().isoformat(timespec="seconds"),
        "fim": datetime.fromisoformat(fim).astimezone().isoformat(timespec="seconds"),
        "participantes": _participantes(ev),
        "link": link,
        "servico": _servico(link) if link else None,
    }


def _janela(agora: datetime | None = None) -> tuple[datetime, datetime]:
    """Do começo de hoje ao fim de amanhã, no fuso do computador."""
    hoje = (agora or datetime.now()).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    return hoje.astimezone(), (hoje + timedelta(days=2)).astimezone()


def _buscar() -> list[dict]:
    import httpx
    token = login.token(interativo=False)
    inicio, fim = _janela()
    params = {"timeMin": inicio.isoformat(), "timeMax": fim.isoformat(), "singleEvents": "true",
              "orderBy": "startTime", "maxResults": 100, "fields": CAMPOS}
    itens: list[dict] = []
    while True:
        try:
            r = httpx.get(API, params=params, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        except httpx.TransportError as e:
            raise google_login.SemInternet("Sem conexão com o Google. Confira a internet.") from e
        if r.status_code == 401:
            login.desconectar()
            raise google_login.PrecisaConectar("A autorização do Google venceu. Conecte de novo.")
        if r.status_code >= 400:
            log.error("Agenda respondeu %s: %s", r.status_code, r.text[:500])
            if "accessNotConfigured" in r.text or "SERVICE_DISABLED" in r.text:
                raise AgendaErro("Ative a Google Calendar API no seu projeto do Google Cloud (veja o README).")
            raise AgendaErro(f"O Google Agenda respondeu com erro {r.status_code}.")
        dados = r.json()
        itens += dados.get("items", [])
        if not dados.get("nextPageToken"):
            return [e for e in map(simplificar, itens) if e]
        params["pageToken"] = dados["nextPageToken"]


# --------------------------------------------------------------------------- última lista carregada

def _arquivo():
    return config.PASTA_DADOS / "agenda.json"


def _ler_guardados() -> dict:
    try:
        dados = json.loads(_arquivo().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"eventos": [], "atualizado_em": None}
    inicio, fim = _janela()
    dados["eventos"] = [e for e in dados.get("eventos", [])
                        if datetime.fromisoformat(e["fim"]) > inicio and datetime.fromisoformat(e["inicio"]) < fim]
    return dados


def evento(id_: str) -> dict | None:
    return next((e for e in _ler_guardados()["eventos"] if e["id"] == id_), None)


# --------------------------------------------------------------------------- para a tela

def carregar() -> dict:
    """Estado da agenda: sem_credencial, desconectada ou ok (com eventos e, se for o caso, um aviso)."""
    if not google_login.configurado():
        return {"estado": "sem_credencial", "eventos": []}
    if not login.conectado():
        return {"estado": "desconectada", "eventos": []}
    aviso = None
    try:
        eventos = _buscar()
        if not login.conectado():  # desconectou enquanto a busca rodava
            return {"estado": "desconectada", "eventos": []}
        guardar._gravar_atomico(_arquivo(), {
            "eventos": eventos, "atualizado_em": datetime.now().isoformat(timespec="seconds")})
    except google_login.PrecisaConectar as e:
        return {"estado": "desconectada", "eventos": [], "aviso": str(e)}
    except (google_login.LoginErro, AgendaErro) as e:
        aviso = str(e)
    return {"estado": "ok", **_ler_guardados(), "aviso": aviso}


def conectar() -> dict:
    """Abre o navegador para autorizar (demora o que a pessoa demorar) e carrega os eventos."""
    login.token(interativo=True)
    return carregar()


def desconectar() -> dict:
    login.desconectar()
    _arquivo().unlink(missing_ok=True)
    return carregar()
