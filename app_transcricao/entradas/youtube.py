"""Link do YouTube: nada é baixado, o Gemini abre o vídeo sozinho."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .. import config, gemini
from ..transcrever import PARTE_VIDEO, dividir

log = logging.getLogger(__name__)

FPS = 0.1          # 1 imagem a cada 10 s: 1 h ≈ 140 mil tokens (com 1 fps seriam ~370 mil)
FPS_CONTAGEM = 0.02
TOKENS_POR_SEGUNDO = 33.42  # 32 do áudio + 0,02 imagem/s × ~70 tokens
TOKENS_FIXOS = 70

RE_LINK = re.compile(
    r"^(?:https?://)?(?:(?:www|m|music)\.)?"
    r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/))"
    r"([A-Za-z0-9_-]{11})(?:[?&#/].*)?$"
)


def codigo_do_video(link: str) -> str | None:
    m = RE_LINK.match(link.strip())
    return m.group(1) if m else None


def url(codigo: str) -> str:
    return f"https://www.youtube.com/watch?v={codigo}"


def titulo(codigo: str) -> str:
    """Título pelo oEmbed, sem chave nenhuma."""
    import httpx
    try:
        r = httpx.get("https://www.youtube.com/oembed", params={"format": "json", "url": url(codigo)}, timeout=15)
        if r.status_code == 200:
            return r.json().get("title") or f"YouTube {codigo}"
    except Exception as e:  # noqa: BLE001
        log.warning("oEmbed falhou: %s", e)
    return f"YouTube {codigo}"


def _parte(codigo: str, inicio: float, fim: float | None, fps: float):
    from google.genai import types
    meta = dict(fps=fps)
    if fim is not None:
        meta.update(start_offset=f"{int(inicio)}s", end_offset=f"{int(round(fim))}s")
    return types.Part(file_data=types.FileData(file_uri=url(codigo)),
                      video_metadata=types.VideoMetadata(**meta))


def duracao(codigo: str) -> float:
    """Duração pelo count_tokens, que não conta como pedido na cota diária."""
    from google.genai import errors
    cli = gemini.cliente()  # guardado numa variável (ver "client has been closed")
    ultimo: Exception | None = None
    for modelo in config.modelos():
        try:
            contagem = cli.models.count_tokens(model=modelo, contents=[_parte(codigo, 0, None, FPS_CONTAGEM)])
            return max(1.0, (contagem.total_tokens - TOKENS_FIXOS) / TOKENS_POR_SEGUNDO)
        except errors.APIError as e:
            ultimo = e
            log.warning("count_tokens do vídeo %s com %s falhou: %s", codigo, modelo, e)
            if _problema_do_modelo(e):
                continue  # modelo desligado/sem suporte: tenta o próximo, não é culpa do vídeo
            if getattr(e, "code", None) in (400, 403, 404):
                raise gemini.GeminiErro(
                    "O Gemini não conseguiu abrir este vídeo. Só vídeos públicos funcionam "
                    "(privado, não listado e ao vivo, não). Dica: toque o vídeo e use \"Gravar\" "
                    "com a fonte Computador.", pode_repetir=False) from e
            raise gemini.GeminiErro(f"Não consegui medir o vídeo: {e}") from e
    raise gemini.GeminiErro("Nenhum modelo do Gemini da lista está disponível para a sua chave. "
                            "Confira GEMINI_MODELO_TEXTO no .env.") from ultimo


def _problema_do_modelo(e: Exception) -> bool:
    """404 do modelo ("models/x is not found"), e não do vídeo."""
    texto = str(e)
    return getattr(e, "code", None) == 404 and "models/" in texto and "not found" in texto.lower()


@dataclass
class FonteYoutube:
    codigo: str
    nome: str
    duracao: float

    def partes(self):
        return dividir(self.duracao, PARTE_VIDEO)

    def conteudo(self, inicio, fim):
        return [_parte(self.codigo, inicio, fim, FPS)], lambda: None
