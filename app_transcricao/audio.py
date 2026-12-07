"""Utilidades de áudio: PCM 16 kHz mono int16 guardado em arquivos .raw."""
from __future__ import annotations

import io
import wave
from pathlib import Path

import numpy as np

from .config import TAXA

SOM_MINIMO = 40  # volume (RMS em int16) abaixo do qual consideramos silêncio
BLOCO = TAXA // 10  # 100 ms


def ler(caminho: Path, inicio_s: float = 0, fim_s: float | None = None) -> np.ndarray:
    """Lê um trecho do .raw sem carregar o arquivo inteiro na memória."""
    caminho = Path(caminho)
    total = caminho.stat().st_size // 2
    if total == 0:
        return np.zeros(0, dtype=np.int16)
    dados = np.memmap(caminho, dtype=np.int16, mode="r", shape=(total,))
    a = max(0, int(inicio_s * TAXA))
    b = total if fim_s is None else min(total, int(fim_s * TAXA))
    return np.array(dados[a:b])


def duracao(caminho: Path) -> float:
    return Path(caminho).stat().st_size / 2 / TAXA


def volumes(som: np.ndarray) -> np.ndarray:
    """RMS de cada bloco de 100 ms."""
    n = len(som) // BLOCO
    if n == 0:
        return np.zeros(0)
    blocos = som[: n * BLOCO].astype(np.float32).reshape(n, BLOCO)
    return np.sqrt(np.mean(blocos * blocos, axis=1))


def tem_som(som: np.ndarray) -> bool:
    """Silêncio não é enviado: uma faixa muda fazia o Gemini inventar texto.

    O áudio vai inteiro (não se zera o chiado pelo volume), só se confere
    se existe algum som."""
    v = volumes(som)
    return len(v) > 0 and float(np.percentile(v, 99)) >= SOM_MINIMO


def nivel(som: np.ndarray) -> float:
    """Nível 0..1 para o medidor da tela."""
    if len(som) == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(som.astype(np.float32) ** 2)))
    return min(1.0, rms / 6000)


def wav_bytes(som: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TAXA)
        w.writeframes(som.astype(np.int16).tobytes())
    return buf.getvalue()


def raw_para_wav(raw: Path, wav: Path) -> None:
    with open(raw, "rb") as entrada, wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TAXA)
        while bloco := entrada.read(1 << 20):
            w.writeframes(bloco)


def wav_para_raw(wav: Path, raw: Path) -> None:
    """Só para WAVs gravados por este app (16 kHz mono 16 bits)."""
    with wave.open(str(wav), "rb") as w, open(raw, "wb") as saida:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (TAXA, 1, 2):
            raise ValueError("WAV fora do formato 16 kHz mono 16 bits")
        while quadros := w.readframes(1 << 18):
            saida.write(quadros)


def misturar(faixas: list[Path], destino: Path) -> None:
    """Soma várias faixas numa só (numa aula não importa quem falou; uma faixa gasta metade)."""
    faixas = [f for f in faixas if Path(f).exists()]
    if len(faixas) == 1:
        if Path(faixas[0]) != Path(destino):
            Path(faixas[0]).replace(destino)
        return
    tamanhos = [Path(f).stat().st_size // 2 for f in faixas]
    total = max(tamanhos) if tamanhos else 0
    passo = TAXA * 60  # um minuto por vez
    with open(destino, "wb") as saida:
        for a in range(0, total, passo):
            soma = np.zeros(min(passo, total - a), dtype=np.int32)
            for f in faixas:
                trecho = ler(f, a / TAXA, (a + len(soma)) / TAXA)
                soma[: len(trecho)] += trecho
            saida.write(np.clip(soma, -32768, 32767).astype(np.int16).tobytes())
