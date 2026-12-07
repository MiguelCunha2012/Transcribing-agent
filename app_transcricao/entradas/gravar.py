"""Grava o que está tocando: som do computador, microfone ou ambos.

Cada fonte grava num arquivo próprio em disco, em blocos de 100 ms
(fila -> thread gravadora -> arquivo). Pausar só para de escrever.

- Microfone: sounddevice.
- Som do computador no Windows: soundcard (loopback do WASAPI).
- Som do computador no Mac: sounddevice + BlackHole (dispositivo virtual).
- Linux: sounddevice com um dispositivo "monitor" do PulseAudio/PipeWire.
"""
from __future__ import annotations

import logging
import queue
import sys
import threading
import time
from pathlib import Path

import numpy as np

from .. import audio
from ..config import TAXA

log = logging.getLogger(__name__)

FONTES = {"computador": ["computador"], "microfone": ["microfone"], "ambos": ["computador", "microfone"]}
BLOCO = TAXA // 10

_soundcard_importado = False


class ErroGravacao(Exception):
    pass


class Faixa:
    """Uma fonte de som gravando num arquivo próprio."""

    def __init__(self, tipo: str, caminho: Path, gravacao: "Gravacao"):
        self.tipo = tipo
        self.caminho = caminho
        self.gravacao = gravacao
        self.fila: queue.Queue[np.ndarray | None] = queue.Queue()
        self.nivel = 0.0
        self.erro: str | None = None
        self._parar = threading.Event()
        self._captura: threading.Thread | None = None
        self._gravadora = threading.Thread(target=self._gravar, daemon=True)
        self._stream = None

    # -- recebe blocos de qualquer captura
    def receber(self, bloco: np.ndarray) -> None:
        bloco = np.asarray(bloco).reshape(-1)
        if bloco.dtype != np.int16:
            bloco = np.clip(bloco * 32767, -32768, 32767).astype(np.int16)
        self.nivel = audio.nivel(bloco)
        if not self.gravacao.pausada:
            self.fila.put(bloco)

    def _gravar(self) -> None:
        with open(self.caminho, "wb") as f:
            while True:
                bloco = self.fila.get()
                if bloco is None:
                    break
                f.write(bloco.tobytes())

    def iniciar(self) -> None:
        self._gravadora.start()
        if self.tipo == "microfone":
            self._abrir_sounddevice(None)
        elif sys.platform == "win32":
            self._captura = threading.Thread(target=self._loopback_windows, daemon=True)
            self._captura.start()
        else:
            self._abrir_sounddevice(_dispositivo_sistema())

    def _abrir_sounddevice(self, dispositivo) -> None:
        import sounddevice as sd

        def callback(dados, _quadros, _tempo, status):
            if status:
                log.debug("sounddevice: %s", status)
            self.receber(dados[:, 0].copy())

        try:
            self._stream = sd.InputStream(samplerate=TAXA, channels=1, dtype="int16",
                                          blocksize=BLOCO, device=dispositivo, callback=callback)
            self._stream.start()
        except Exception as e:  # noqa: BLE001
            raise ErroGravacao(f"Não consegui abrir {'o microfone' if self.tipo == 'microfone' else 'o som do sistema'}: {e}") from e

    def _loopback_windows(self) -> None:
        global _soundcard_importado
        try:
            # O soundcard liga o COM ao ser importado e recusa se ele já estiver ligado.
            # Na primeira gravação não se liga antes; da segunda em diante (thread nova), à mão.
            if _soundcard_importado:
                import ctypes
                ctypes.windll.ole32.CoInitializeEx(None, 0x0)
            import soundcard as sc
            _soundcard_importado = True
            alto_falante = sc.default_speaker()
            microfone = sc.get_microphone(id=str(alto_falante.name), include_loopback=True)
            with microfone.recorder(samplerate=TAXA, channels=1, blocksize=BLOCO) as rec:
                while not self._parar.is_set():
                    dados = rec.record(numframes=BLOCO)
                    self.receber(dados[:, 0] if dados.ndim > 1 else dados)
        except Exception as e:  # noqa: BLE001
            log.exception("Falha no loopback do Windows")
            self.erro = f"Falha ao gravar o som do computador: {e}"

    def parar(self) -> None:
        self._parar.set()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
        if self._captura is not None:
            self._captura.join(timeout=3)
        self.fila.put(None)
        self._gravadora.join(timeout=10)


def _dispositivo_sistema():
    import sounddevice as sd
    procurados = ("blackhole", "monitor", "loopback", "stereo mix", "mixagem estéreo")
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and any(p in d["name"].lower() for p in procurados):
            return i
    if sys.platform == "darwin":
        raise ErroGravacao("Para gravar o som do Mac, instale o BlackHole e envie o som para ele.")
    raise ErroGravacao("Não achei um dispositivo para gravar o som do sistema.")


class Gravacao:
    def __init__(self, fonte: str, pasta: Path, prefixo: str):
        if fonte not in FONTES:
            raise ValueError(fonte)
        self.fonte = fonte
        self.pasta = Path(pasta)
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.pausada = False
        self.faixas = [Faixa(t, self.pasta / f"{prefixo}-{t}.raw", self) for t in FONTES[fonte]]
        self._inicio = 0.0
        self._pausado_desde: float | None = None
        self._tempo_pausado = 0.0

    def iniciar(self) -> None:
        iniciadas = []
        try:
            for f in self.faixas:
                f.iniciar()
                iniciadas.append(f)
        except Exception:
            for f in iniciadas:
                f.parar()
            raise
        self._inicio = time.monotonic()

    def segundos(self) -> float:
        agora = self._pausado_desde or time.monotonic()
        return max(0.0, agora - self._inicio - self._tempo_pausado)

    def pausar(self) -> None:
        if not self.pausada:
            self.pausada = True
            self._pausado_desde = time.monotonic()

    def retomar(self) -> None:
        if self.pausada:
            self._tempo_pausado += time.monotonic() - (self._pausado_desde or time.monotonic())
            self._pausado_desde = None
            self.pausada = False

    def nivel(self) -> float:
        return max((f.nivel for f in self.faixas), default=0.0)

    def erro(self) -> str | None:
        return next((f.erro for f in self.faixas if f.erro), None)

    def encerrar(self, destino: Path) -> Path:
        """Para tudo e soma as faixas numa só em `destino`."""
        for f in self.faixas:
            f.parar()
        audio.misturar([f.caminho for f in self.faixas], destino)
        for f in self.faixas:
            if f.caminho != destino:
                f.caminho.unlink(missing_ok=True)
        return destino

    def descartar(self) -> None:
        for f in self.faixas:
            f.parar()
            f.caminho.unlink(missing_ok=True)
