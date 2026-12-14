"""Cliente do Gemini, lista de modelos e o pedido com troca de modelo e esperas.

Regras (seção 9 do guia):
- 503 / UNAVAILABLE: passa na hora para o próximo modelo.
- 404 (modelo desligado) ou 429 "PerDay" (cota do dia): passa na hora para o próximo.
- 429 por minuto e outros erros passageiros: espera o tempo pedido (até 60 s) e
  tenta o mesmo modelo, até 3 vezes.
- Todos sobrecarregados: espera 20 s, 60 s, 120 s e 240 s e recomeça a lista.
"""
from __future__ import annotations

import logging
import re
import threading
from typing import TYPE_CHECKING, Any, Callable

from . import config

if TYPE_CHECKING:  # o google-genai leva ~0,7 s para carregar: só quando for usado
    from google import genai
    from google.genai import types

log = logging.getLogger(__name__)

ESPERAS_RODADA = [20, 60, 120, 240]
TENTATIVAS_MESMO_MODELO = 3
ESPERA_MAXIMA = 60

RECUSAS = {"RECITATION", "SAFETY", "PROHIBITED_CONTENT", "PROHIBITED", "BLOCKLIST", "SPII",
           "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION"}

Avisar = Callable[[str], None]


class Cancelado(Exception):
    """O usuário cancelou o trabalho."""


class GeminiErro(Exception):
    """Erro com mensagem pronta para o usuário (em português).

    `pode_repetir` diz se faz sentido oferecer "Tentar de novo".
    """

    def __init__(self, mensagem: str, pode_repetir: bool = True):
        super().__init__(mensagem)
        self.pode_repetir = pode_repetir


_cliente: genai.Client | None = None
_cliente_chave = ""
_trava_cliente = threading.Lock()


def cliente() -> genai.Client:
    """Um cliente guardado numa variável.

    Escrito numa linha só (`genai.Client(...).models...`) o cliente era fechado
    antes do uso e dava "client has been closed".
    """
    global _cliente, _cliente_chave
    from google import genai
    chave = config.chave_gemini()
    if not chave:
        raise GeminiErro("Falta a chave do Gemini (GEMINI_API_KEY). Coloque-a nas configurações.",
                         pode_repetir=True)
    with _trava_cliente:
        if _cliente is None or chave != _cliente_chave:
            _cliente = genai.Client(api_key=chave)
            _cliente_chave = chave
        return _cliente


def esperar(segundos: float, cancelar: threading.Event | None, avisar: Avisar | None, motivo: str) -> None:
    """Espera mostrando a contagem na tela; pode ser cancelada."""
    restante = int(round(segundos))
    while restante > 0:
        if avisar:
            avisar(f"{motivo} Tentando de novo em {restante} s.")
        if cancelar is not None and cancelar.wait(1):
            raise Cancelado()
        if cancelar is None:
            threading.Event().wait(1)
        restante -= 1


def _checar_cancelamento(cancelar: threading.Event | None) -> None:
    if cancelar is not None and cancelar.is_set():
        raise Cancelado()


def _atraso_pedido(erro: Exception) -> float:
    m = re.search(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", str(erro))
    if m:
        return min(ESPERA_MAXIMA, float(m.group(1)) + 1)
    return 15


def _classificar(erro: Exception) -> str:
    """'sobrecarga', 'pular' (404/cota do dia), 'esperar' (passageiro) ou 'fatal'."""
    from google.genai import errors
    if isinstance(erro, errors.APIError):
        codigo = getattr(erro, "code", None)
        texto = str(erro)
        if codigo == 503 or "UNAVAILABLE" in texto:
            return "sobrecarga"
        if codigo == 404 or (codigo == 429 and "PerDay" in texto):
            return "pular"
        if codigo == 429 or (isinstance(codigo, int) and codigo >= 500):
            return "esperar"
        return "fatal"
    # Rede caiu, tempo esgotado etc.
    nome = type(erro).__name__.lower()
    if any(p in nome for p in ("timeout", "connect", "network", "remoteprotocol", "readerror")):
        return "esperar"
    return "fatal"


def gerar(contents: Any, config_pedido: types.GenerateContentConfig, *,
          cancelar: threading.Event | None = None, avisar: Avisar | None = None) -> types.GenerateContentResponse:
    """Faz um pedido, trocando de modelo e esperando quando o Gemini está cheio."""
    cli = cliente()
    lista = config.modelos()
    for rodada in range(len(ESPERAS_RODADA) + 1):
        if rodada > 0:
            esperar(ESPERAS_RODADA[rodada - 1], cancelar, avisar,
                    "O Gemini está sobrecarregado em todos os modelos.")
        houve_sobrecarga = False
        ultimo_erro: Exception | None = None
        for modelo in lista:
            for tentativa in range(TENTATIVAS_MESMO_MODELO):
                _checar_cancelamento(cancelar)
                try:
                    log.info("Pedido ao %s (rodada %d, tentativa %d)", modelo, rodada + 1, tentativa + 1)
                    resposta = cli.models.generate_content(model=modelo, contents=contents, config=config_pedido)
                    _checar_cancelamento(cancelar)
                    return resposta
                except Cancelado:
                    raise
                except Exception as e:  # noqa: BLE001
                    ultimo_erro = e
                    tipo = _classificar(e)
                    log.warning("Gemini %s falhou (%s): %s", modelo, tipo, e)
                    if tipo == "sobrecarga":
                        houve_sobrecarga = True
                        break
                    if tipo == "pular":
                        break
                    if tipo == "fatal":
                        raise GeminiErro(_mensagem_fatal(e)) from e
                    if tentativa < TENTATIVAS_MESMO_MODELO - 1:
                        esperar(_atraso_pedido(e), cancelar, avisar, "O Gemini pediu uma pausa.")
                    else:
                        houve_sobrecarga = True  # cansou deste modelo; vale tentar na próxima rodada
        if not houve_sobrecarga:
            # Todos os modelos estão sem cota do dia ou desligados: esperar não adianta.
            raise GeminiErro("A cota diária do Gemini acabou em todos os modelos. Tente de novo amanhã.") \
                from ultimo_erro
    raise GeminiErro("O Gemini continua sobrecarregado. Tente de novo daqui a pouco.")


def _mensagem_fatal(e: Exception) -> str:
    codigo = getattr(e, "code", None)
    if codigo in (401, 403) or "API_KEY" in str(e) or "API key" in str(e):
        return "A chave do Gemini foi recusada. Confira a GEMINI_API_KEY."
    if codigo == 400:
        return "O Gemini não aceitou o pedido (erro 400). Veja o log para detalhes."
    return f"Erro inesperado do Gemini: {e}"


def texto_e_motivo(resposta: types.GenerateContentResponse) -> tuple[str, str]:
    """Texto da resposta (sem pensamentos) e o motivo do fim ('STOP', 'MAX_TOKENS'...)."""
    candidatos = resposta.candidates or []
    if not candidatos:
        bloqueio = getattr(getattr(resposta, "prompt_feedback", None), "block_reason", None)
        motivo = getattr(bloqueio, "name", str(bloqueio or "")) or "VAZIO"
        return "", ("PROHIBITED_CONTENT" if bloqueio else motivo)
    cand = candidatos[0]
    motivo_bruto = cand.finish_reason
    motivo = getattr(motivo_bruto, "name", str(motivo_bruto or "STOP"))
    partes = (cand.content.parts if cand.content and cand.content.parts else [])
    texto = "".join(p.text for p in partes if getattr(p, "text", None) and not getattr(p, "thought", False))
    return texto, motivo


def checar_recusa(texto: str, motivo: str) -> None:
    if not texto.strip() and motivo in RECUSAS:
        raise GeminiErro("O Gemini se recusou a transcrever este conteúdo "
                         f"(motivo: {motivo}).", pode_repetir=False)


def config_texto(temperatura: float, **extra: Any) -> types.GenerateContentConfig:
    """Configuração base. `thinking_level="low"` é obrigatório: sem ele o
    pensamento gasta o teto de 65 mil tokens e a transcrição para no meio."""
    from google.genai import types
    return types.GenerateContentConfig(
        temperature=temperatura,
        max_output_tokens=65536,
        thinking_config=types.ThinkingConfig(thinking_level="low"),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        **extra,
    )
