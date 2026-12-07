"""Tira o som de um arquivo de vídeo/áudio com o QAudioDecoder (sem ffmpeg instalado).

Roda fora da thread da tela, com um QEventLoop próprio. Um vídeo de 90 min
leva uns 27 s.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer, QUrl
from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat

from .. import gemini
from ..config import TAXA

log = logging.getLogger(__name__)

FORMATOS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".wmv",
            ".mp3", ".m4a", ".wav", ".ogg", ".opus", ".aac", ".flac", ".wma"}
LIMITE_SEGUNDOS = 6 * 3600
TRAVADO_SEGUNDOS = 30


def aceito(caminho: str | Path) -> bool:
    return Path(caminho).suffix.lower() in FORMATOS


def extrair_som(caminho: str | Path, destino: Path, cancelar: threading.Event | None = None) -> float:
    """Grava o som em `destino` (.raw 16 kHz mono int16) e devolve a duração em segundos."""
    if QCoreApplication.instance() is None:
        raise RuntimeError("extrair_som precisa de uma QCoreApplication")
    caminho = Path(caminho)
    if not caminho.exists():
        raise gemini.GeminiErro("O arquivo não foi encontrado.", pode_repetir=False)

    formato = QAudioFormat()
    formato.setSampleRate(TAXA)
    formato.setChannelCount(1)
    formato.setSampleFormat(QAudioFormat.SampleFormat.Int16)

    decodificador = QAudioDecoder()
    decodificador.setAudioFormat(formato)
    decodificador.setSource(QUrl.fromLocalFile(str(caminho)))

    laco = QEventLoop()
    estado = {"erro": None, "bytes": 0, "ultimo": time.monotonic(), "motivo": None}
    saida = open(destino, "wb")

    def ler_pedaco():
        while decodificador.bufferAvailable():
            buf = decodificador.read()
            if not buf.isValid():
                continue
            dados = buf.data().tobytes() if hasattr(buf.data(), "tobytes") else bytes(buf.data())
            if buf.format().channelCount() > 1 or buf.format().sampleRate() != TAXA:
                estado["erro"] = f"formato inesperado {buf.format().sampleRate()} Hz / {buf.format().channelCount()} canais"
                laco.quit()
                return
            saida.write(dados)
            estado["bytes"] += len(dados)
            estado["ultimo"] = time.monotonic()
            if estado["bytes"] / 2 / TAXA > LIMITE_SEGUNDOS:
                estado["motivo"] = "longo"
                laco.quit()
                return

    def deu_erro(_codigo=None):
        estado["erro"] = decodificador.errorString() or "erro desconhecido"
        laco.quit()

    def vigiar():
        if cancelar is not None and cancelar.is_set():
            estado["motivo"] = "cancelado"
            laco.quit()
        elif time.monotonic() - estado["ultimo"] > TRAVADO_SEGUNDOS:
            estado["motivo"] = "travado"
            laco.quit()

    decodificador.bufferReady.connect(ler_pedaco)
    decodificador.finished.connect(laco.quit)
    decodificador.error.connect(deu_erro)
    relogio = QTimer()
    relogio.setInterval(250)
    relogio.timeout.connect(vigiar)
    relogio.start()
    # O start vai depois de entrar no laço: um erro imediato chamaria o quit antes do exec.
    QTimer.singleShot(0, decodificador.start)
    try:
        laco.exec()
        ler_pedaco()
    finally:
        relogio.stop()
        decodificador.stop()
        saida.close()

    if estado["motivo"] == "cancelado":
        raise gemini.Cancelado()
    if estado["motivo"] == "longo":
        raise gemini.GeminiErro("O arquivo passa de 6 horas, o limite por arquivo.", pode_repetir=False)
    if estado["erro"]:
        log.error("QAudioDecoder (%s): %s", caminho.name, estado["erro"])
        raise gemini.GeminiErro("Não consegui ler o som deste arquivo. Ele pode estar corrompido "
                                "ou num formato sem suporte.", pode_repetir=False)
    if estado["motivo"] == "travado":
        raise gemini.GeminiErro("A leitura do arquivo travou (30 s sem avançar).", pode_repetir=False)
    if estado["bytes"] == 0:
        raise gemini.GeminiErro("Este arquivo não tem som.", pode_repetir=False)
    return estado["bytes"] / 2 / TAXA
