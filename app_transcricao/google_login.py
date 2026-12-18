"""Login do Google usado pelo Drive e pela Agenda.

Cada serviço tem a própria autorização (token e escopo separados): conectar a
Agenda não dá acesso ao Drive, e vice-versa. Os dois usam o mesmo
`credentials.json`, um "ID do cliente OAuth" do tipo "App para computador",
salvo na subpasta `credentials/` do projeto (fora do git).
"""
from __future__ import annotations

import logging
import threading

from . import config

log = logging.getLogger(__name__)
PASTA_CREDENCIAIS = config.RAIZ / "credentials"
ESPERA_NAVEGADOR = 180  # segundos para autorizar no navegador


class LoginErro(Exception):
    """Erro com mensagem pronta para o usuário."""


class PrecisaConectar(LoginErro):
    """Nunca conectou, ou a autorização venceu/foi revogada."""


class SemInternet(LoginErro):
    pass


def arquivo_cliente():
    # A subpasta é o lugar certo; os outros dois ficam por compatibilidade.
    for p in (PASTA_CREDENCIAIS / "credentials.json", config.RAIZ / "credentials.json",
              config.PASTA_DADOS / "credentials.json"):
        if p.exists():
            return p
    return None


def configurado() -> bool:
    return arquivo_cliente() is not None


class Login:
    def __init__(self, nome: str, escopos: list[str]):
        self.nome = nome
        self.escopos = escopos
        self._cred = None
        self._trava = threading.Lock()

    def _arquivo(self):
        return config.PASTA_DADOS / f"token_{self.nome}.json"

    def conectado(self) -> bool:
        return self._arquivo().exists()

    def token(self, interativo: bool = True) -> str:
        """Token de acesso. Só abre o navegador se `interativo`; senão levanta PrecisaConectar."""
        from google.auth.exceptions import RefreshError, TransportError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        with self._trava:
            if self._cred is None and self._arquivo().exists():
                try:
                    self._cred = Credentials.from_authorized_user_file(str(self._arquivo()), self.escopos)
                except ValueError:
                    log.warning("Token de %s ilegível; será preciso conectar de novo", self.nome)
                    self._esquecer()
            if self._cred and self._cred.valid:
                return self._cred.token
            if self._cred and self._cred.refresh_token:
                try:
                    self._cred.refresh(Request())
                    self._guardar()
                    return self._cred.token
                except TransportError as e:
                    raise SemInternet("Sem conexão com o Google. Confira a internet.") from e
                except RefreshError as e:
                    log.warning("Autorização de %s recusada: %s", self.nome, e)
                    self._esquecer()
            if not interativo:
                raise PrecisaConectar("A autorização do Google venceu. Conecte de novo.")
            self._cred = self._autorizar()
            self._guardar()
            return self._cred.token

    def _autorizar(self):
        cliente = arquivo_cliente()
        if cliente is None:
            raise LoginErro("Falta o credentials.json do Google (veja o README).")
        from google_auth_oauthlib.flow import InstalledAppFlow
        try:
            fluxo = InstalledAppFlow.from_client_secrets_file(str(cliente), self.escopos)
        except ValueError as e:
            raise LoginErro("O credentials.json não é de um cliente OAuth do tipo "
                            "\"App para computador\" (veja o README).") from e
        try:
            # Com tempo limite: se a pessoa fechar o navegador, o app não espera para sempre.
            return fluxo.run_local_server(port=0, open_browser=True, authorization_prompt_message=None,
                                          timeout_seconds=ESPERA_NAVEGADOR,
                                          success_message="Pronto! Pode fechar esta aba e voltar ao app.")
        except Exception as e:  # noqa: BLE001
            log.exception("Autorização de %s não concluída", self.nome)
            raise LoginErro("A autorização no navegador não foi concluída. Tente conectar de novo.") from e

    def _guardar(self) -> None:
        self._arquivo().write_text(self._cred.to_json(), encoding="utf-8")

    def _esquecer(self) -> None:
        self._cred = None
        self._arquivo().unlink(missing_ok=True)

    def desconectar(self) -> None:
        with self._trava:
            self._esquecer()
