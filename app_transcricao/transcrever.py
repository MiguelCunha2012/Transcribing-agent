"""Transcrição: partes, continuação da resposta cortada e conserto dos tempos (_arrumar)."""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Protocol

from . import audio, config, gemini

if TYPE_CHECKING:
    from google.genai import types

log = logging.getLogger(__name__)

PARTE_AUDIO = 90 * 60       # gravação e arquivo: até 90 min por parte
PARTE_VIDEO = 60 * 60       # YouTube: partes de 1 h
SOBRA_JUNTA = 5 * 60        # um restinho de até 5 min vai junto com a última parte
LIMITE_INLINE = 6 * 1024 * 1024  # até 6 MB de áudio vão dentro do pedido
CONTEXTO = 1500             # caracteres do final da parte anterior
CONTINUACOES = 3            # máximo de continuações quando a resposta corta
TOLERANCIA = 5              # segundos além do fim do trecho que ainda aceitamos
MARCA_CORTE = "[… a resposta do Gemini foi cortada aqui …]"
SEM_FALA = "[sem fala]"

Linha = tuple[int, str]


# --------------------------------------------------------------------------- tempos

def hms(segundos: float) -> str:
    s = max(0, int(segundos))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def ler_hms(texto: str) -> int:
    partes = [int(p) for p in texto.split(":")]
    while len(partes) < 3:
        partes.insert(0, 0)
    h, m, s = partes[-3:]
    return h * 3600 + m * 60 + s


RE_TEMPO = re.compile(r"^[\s*\-•>#]*\[(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?\][\s*:]*(.*)$")


def _leituras(a: int, b: int, c: int | None) -> list[int]:
    """Duas leituras de [a:b:c]: horas (a*3600+b*60+c) ou minutos com sobra (a*60+b+c)."""
    if c is None:
        return [a * 60 + b]
    leituras = [a * 3600 + b * 60 + c, a * 60 + b + c]
    return list(dict.fromkeys(leituras))


def _arrumar(texto: str, inicio: float, fim: float) -> tuple[list[Linha], bool]:
    """Conserta o que o Gemini devolve.

    - Corta a "conversa": fica só da primeira à última linha com [tempo].
    - Cada tempo tem duas leituras; a primeira fala decide se o Gemini contou do
      trecho (soma o início) ou do vídeo (não soma).
    - Cada tempo seguinte pega a primeira leitura dentro do trecho sem voltar no
      tempo; se nenhuma servir, repete o tempo da fala anterior.
    - Saída em segundos contados do começo do vídeo.
    Devolve (linhas, cortado) — `cortado` preserva a marca de resposta cortada.
    """
    cortado = MARCA_CORTE in texto
    texto = texto.replace(MARCA_CORTE, "")
    brutas = texto.replace("\r", "").split("\n")
    achadas: list[tuple[list[int], str] | str] = []
    for linha in brutas:
        m = RE_TEMPO.match(linha)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            c = int(m.group(3)) if m.group(3) is not None else None
            achadas.append((_leituras(a, b, c), m.group(4).strip()))
        elif linha.strip():
            achadas.append(linha.strip())
    idx = [i for i, x in enumerate(achadas) if isinstance(x, tuple)]
    if not idx:
        return [], cortado
    achadas = achadas[idx[0]: idx[-1] + 1]

    inicio_i = int(inicio)
    limite = fim + TOLERANCIA
    linhas: list[Linha] = []
    base: int | None = None
    anterior = inicio_i
    for item in achadas:
        if isinstance(item, str):  # parágrafo sem tempo: junta ao anterior
            if linhas:
                t, txt = linhas[-1]
                linhas[-1] = (t, f"{txt} {item}".strip())
            continue
        leituras, txt = item
        if txt.lower() == SEM_FALA or not txt:
            continue
        if base is None:
            # Primeira leitura que cabe no trecho (horas antes de "minutos com sobra");
            # entre as duas bases, a que deixa a fala mais perto do início do trecho.
            base, t = inicio_i, inicio_i
            for r in leituras:
                candidatos = [(r + b - inicio_i, b) for b in dict.fromkeys((inicio_i, 0))
                              if inicio_i - 2 <= r + b <= limite]
                if candidatos:
                    _, base = min(candidatos)
                    t = r + base
                    break
        else:
            t = next((r + base for r in leituras if anterior <= r + base <= limite), anterior)
        t = int(min(max(t, inicio_i), fim))
        anterior = t
        linhas.append((t, txt))
    return linhas, cortado


def montar_texto(linhas: list[Linha], cortado: bool = False) -> str:
    texto = "\n".join(f"[{hms(t)}] {txt}" for t, txt in linhas)
    if cortado:
        texto += ("\n" if texto else "") + MARCA_CORTE
    return texto


def ler_texto(texto: str) -> list[Linha]:
    """Lê de volta uma transcrição já arrumada (tempos absolutos)."""
    saida = []
    for linha in texto.splitlines():
        m = re.match(r"^\[(\d{2}:\d{2}:\d{2})\]\s*(.*)$", linha)
        if m:
            saida.append((ler_hms(m.group(1)), m.group(2)))
    return saida


# --------------------------------------------------------------------------- fontes

class Fonte(Protocol):
    nome: str
    duracao: float

    def partes(self) -> list[tuple[float, float]]: ...

    def conteudo(self, inicio: float, fim: float) -> tuple[list[types.Part], Callable[[], None]] | None:
        """Partes do pedido para o trecho e uma função de limpeza; None se o trecho é silêncio."""


def dividir(duracao: float, tamanho: float, sobra: float = SOBRA_JUNTA) -> list[tuple[float, float]]:
    partes = []
    a = 0.0
    while a < duracao - 0.5:
        b = a + tamanho
        if duracao - b <= sobra:
            b = duracao
        partes.append((a, b))
        a = b
    return partes or [(0.0, max(duracao, 1.0))]


@dataclass
class FonteAudio:
    """Áudio local (.raw 16 kHz mono)."""
    raw: Path
    nome: str
    cancelar: threading.Event | None = None
    participantes: list[str] | None = None  # preenchido quando é uma reunião da agenda

    @property
    def duracao(self) -> float:
        return audio.duracao(self.raw)

    def partes(self) -> list[tuple[float, float]]:
        return dividir(self.duracao, PARTE_AUDIO)

    def conteudo(self, inicio, fim):
        from google.genai import types
        som = audio.ler(self.raw, inicio, fim)
        if not audio.tem_som(som):
            return None
        dados = audio.wav_bytes(som)
        if len(dados) <= LIMITE_INLINE:
            return [types.Part.from_bytes(data=dados, mime_type="audio/wav")], lambda: None
        return _subir(dados, self.cancelar)


def _subir(dados: bytes, cancelar: threading.Event | None):
    """Acima de 6 MB o áudio sobe pela Files API e é apagado do Gemini no fim."""
    from google.genai import types
    cli = gemini.cliente()
    pasta = config.PASTA_DADOS / "tmp"
    pasta.mkdir(parents=True, exist_ok=True)
    temp = pasta / f"{uuid.uuid4().hex}.wav"
    temp.write_bytes(dados)
    arquivo = None
    try:
        arquivo = cli.files.upload(file=str(temp), config=types.UploadFileConfig(mime_type="audio/wav"))
        for _ in range(120):
            estado = getattr(getattr(arquivo, "state", None), "name", "ACTIVE")
            if estado != "PROCESSING":
                break
            if cancelar is not None and cancelar.wait(1):
                raise gemini.Cancelado()
            time.sleep(0 if cancelar else 1)
            arquivo = cli.files.get(name=arquivo.name)
        if getattr(getattr(arquivo, "state", None), "name", "ACTIVE") == "FAILED":
            raise gemini.GeminiErro("O Gemini não conseguiu processar o áudio enviado.")
    except BaseException:
        _apagar_remoto(arquivo)
        raise
    finally:
        temp.unlink(missing_ok=True)

    parte = types.Part.from_uri(file_uri=arquivo.uri, mime_type=arquivo.mime_type or "audio/wav")
    return [parte], lambda: _apagar_remoto(arquivo)


def _apagar_remoto(arquivo) -> None:
    if arquivo is None:
        return
    try:
        gemini.cliente().files.delete(name=arquivo.name)
    except Exception as e:  # noqa: BLE001
        log.warning("Não consegui apagar %s do Gemini: %s", getattr(arquivo, "name", "?"), e)


# --------------------------------------------------------------------------- pedido

INSTRUCAO = """Transcreva a fala {tipo} ("{nome}"), na língua em que é falada.
Uma linha por parágrafo, no formato [HH:MM:SS] texto (o minuto 10 é 00:10:00), com o tempo contado do início deste trecho, que é 00:00:00.
Comece direto na primeira fala e termine na última, sem nenhuma frase sua.
Parágrafo novo a cada mudança de ideia ou, no máximo, a cada minuto.
Só com mais de uma pessoa: [HH:MM:SS] Nome: texto.
Tire só vícios de fala. Não resuma, não comente, nunca invente.
Música e silêncio não geram texto. Sem fala nenhuma: responda [sem fala]."""


def instrucao(nome: str, contexto: str = "", participantes: list[str] | None = None) -> str:
    """`participantes` (mesmo vazio) indica uma reunião; None, uma aula ou vídeo."""
    texto = INSTRUCAO.format(nome=nome.replace('"', "'"),
                             tipo="desta aula ou vídeo" if participantes is None else "desta reunião")
    if participantes:
        texto += ("\n\nConvidados da reunião (nem todos falam, e pode haver outras pessoas): "
                  + ", ".join(participantes) + ".\nUse um destes nomes só quando o áudio deixar claro quem fala "
                  "(a pessoa se apresenta ou é chamada pelo nome). Na dúvida, use Pessoa 1, Pessoa 2, "
                  "sempre o mesmo rótulo para a mesma voz.")
    if contexto:
        texto += ("\n\nFinal do trecho anterior, só para dar continuidade, não repita:\n"
                  f"<<<\n{contexto}\n>>>")
    return texto


def transcrever(fonte: Fonte, *, cancelar: threading.Event | None = None,
                avisar: Callable[[str], None] | None = None,
                etapa: Callable[[str], None] | None = None) -> str:
    """Transcreve a fonte inteira, parte por parte, em sequência."""
    partes = fonte.partes()
    todas: list[Linha] = []
    cortado_final = False
    algum_som = False
    for n, (inicio, fim) in enumerate(partes, 1):
        if etapa:
            etapa(f"Transcrevendo parte {n} de {len(partes)}" if len(partes) > 1 else "Transcrevendo")
        contexto = montar_texto(todas)[-CONTEXTO:] if todas else ""
        linhas, cortado, teve_som = _transcrever_parte(fonte, inicio, fim, contexto, cancelar, avisar)
        algum_som = algum_som or teve_som
        todas.extend(linhas)
        cortado_final = cortado_final or cortado
    if not algum_som:
        raise gemini.GeminiErro("Não há som nesta gravação ou arquivo.", pode_repetir=False)
    return montar_texto(todas, cortado_final)


def _transcrever_parte(fonte: Fonte, inicio: float, fim: float, contexto: str,
                       cancelar, avisar) -> tuple[list[Linha], bool, bool]:
    from google.genai import types
    saida: list[Linha] = []
    ini = inicio
    for volta in range(CONTINUACOES + 1):
        gemini._checar_cancelamento(cancelar)
        pedido = fonte.conteudo(ini, fim)
        if pedido is None:
            return saida, False, volta > 0
        partes, limpar = pedido
        try:
            ctx = (montar_texto(saida)[-CONTEXTO:] if saida else contexto)
            resposta = gemini.gerar(partes + [types.Part.from_text(text=instrucao(fonte.nome, ctx, getattr(fonte, "participantes", None)))],
                                    gemini.config_texto(0.1), cancelar=cancelar, avisar=avisar)
        finally:
            limpar()
        texto, motivo = gemini.texto_e_motivo(resposta)
        gemini.checar_recusa(texto, motivo)
        linhas, _ = _arrumar(texto, ini, fim)
        if motivo != "MAX_TOKENS":
            saida.extend(linhas)
            return saida, False, True
        # Resposta cortada: descarta a última fala (pode estar pela metade) e pede só o resto.
        log.info("Resposta cortada (MAX_TOKENS) em %s; continuando.", hms(linhas[-1][0]) if linhas else "?")
        if len(linhas) < 2 or volta == CONTINUACOES:
            saida.extend(linhas)
            return saida, True, True
        ultima = linhas.pop()
        saida.extend(linhas)
        if ultima[0] <= ini:
            return saida, True, True
        ini = ultima[0]
    return saida, True, True
