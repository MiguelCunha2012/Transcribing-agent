"""Fila de trabalhos: gravar / arquivo / link -> transcrever -> notas -> salvar.

- Uma transcrição conversa com o Gemini por vez (`_vez`), por causa do limite
  por minuto do plano gratuito. Os outros aparecem como "Na fila".
- Tudo roda em threads ao fundo; a tela recebe avisos por `ao_mudar`.
- Fases: gravando <-> pausada -> processando -> concluida (ou erro / cancelada).
- Nada se perde: o áudio de uma gravação que falhou vira um .wav guardado, e
  "Tentar de novo" recomeça desse .wav, do arquivo ou do link.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import audio, config, gemini, guardar, notas
from .entradas import youtube
from .transcrever import FonteAudio, transcrever

log = logging.getLogger(__name__)

ATIVAS = ("gravando", "pausada", "processando")
CAMPOS_GRANDES = ("transcricao", "notas", "anotacoes")


@dataclass
class Ativo:
    cancelar: threading.Event = field(default_factory=threading.Event)
    gravacao: object | None = None
    thread: threading.Thread | None = None


class Gerente:
    def __init__(self, ao_mudar: Callable[[dict], None] | None = None,
                 extrair_som: Callable | None = None):
        config.garantir_pastas()
        self.ao_mudar = ao_mudar or (lambda _e: None)
        self._vez = threading.Lock()
        self._trava = threading.RLock()
        self.ativos: dict[str, Ativo] = {}
        self._extrair_som = extrair_som
        self._recuperar_interrompidas()

    # ------------------------------------------------------------------ util
    @staticmethod
    def resumo(dados: dict) -> dict:
        r = {k: v for k, v in dados.items() if k not in CAMPOS_GRANDES}
        r["tem_notas"] = bool(dados.get("notas"))
        r["tem_texto"] = bool(dados.get("transcricao"))
        return r

    def _mudar(self, dados: dict, **campos) -> dict:
        dados.update(campos)
        guardar.salvar(dados)
        try:
            self.ao_mudar({"tipo": "trabalho", "item": self.resumo(dados)})
        except Exception:  # noqa: BLE001
            log.exception("ao_mudar falhou")
        return dados

    def _pasta_tmp(self) -> Path:
        p = config.PASTA_DADOS / "tmp"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _recuperar_interrompidas(self) -> None:
        """Trabalhos que ficaram no meio quando o app fechou viram erro com Tentar de novo."""
        for d in guardar.todas():
            if d.get("fase") not in ATIVAS:
                continue
            raw = d.get("raw")
            if raw and Path(raw).exists():
                self._guardar_wav(d, Path(raw))
            pode = bool(d.get("wav") or d.get("arquivo") or d.get("video_id"))
            d.update(fase="erro", etapa="", mensagem="O app foi fechado antes de terminar.", pode_repetir=pode)
            guardar.salvar(d)

    def _guardar_wav(self, dados: dict, raw: Path) -> None:
        """O áudio de uma gravação que falhou vira um .wav guardado na pasta de saídas."""
        try:
            if audio.duracao(raw) > 0:
                data = (dados.get("criado_em") or datetime.now().isoformat())[:10]
                base = guardar.nome_arquivo(f"{data} - {dados.get('nome') or 'Gravação'}")
                wav = guardar.caminho_livre(config.PASTA_SAIDAS, base, ".wav")
                audio.raw_para_wav(raw, wav)
                dados["wav"] = str(wav)
        finally:
            raw.unlink(missing_ok=True)
            dados.pop("raw", None)

    # ------------------------------------------------------------------ consultas
    def lista(self, busca: str = "") -> list[dict]:
        return [self.resumo(d) for d in guardar.buscar(busca)]

    def abrir(self, id_: str) -> dict | None:
        dados = guardar.ler(id_)
        if dados is None:
            return None
        if dados.get("nova"):
            dados["nova"] = False
            guardar.salvar(dados)
        saida = dict(dados)
        saida["secoes"] = notas.secoes(dados)
        return saida

    def tem_ativos(self) -> bool:
        with self._trava:
            return bool(self.ativos)

    # ------------------------------------------------------------------ gravação
    def iniciar_gravacao(self, nome: str, fonte: str, modo: str, evento: dict | None = None) -> dict:
        """`evento` é o compromisso da agenda, quando a gravação começa por ele."""
        from .entradas.gravar import Gravacao
        with self._trava:
            if any(a.gravacao is not None for a in self.ativos.values()):
                raise RuntimeError("Já existe uma gravação em andamento. Encerre-a antes de começar outra.")
        extra = {}
        if evento:
            extra["evento"] = {k: evento.get(k) for k in ("id", "titulo", "inicio", "fim", "participantes")}
        dados = guardar.salvar({
            **extra,
            "nome": nome.strip() or f"Gravação {datetime.now():%d/%m %H:%M}",
            "origem": "gravacao", "fonte": fonte, "modo": modo, "fase": "gravando",
            "etapa": "Gravando", "momentos": [], "anotacoes": "",
        })
        grav = Gravacao(fonte, self._pasta_tmp(), dados["id"])
        grav.iniciar()  # pode levantar ErroGravacao: aí o registro é apagado
        with self._trava:
            self.ativos[dados["id"]] = Ativo(gravacao=grav)
        self._mudar(dados)
        return self.resumo(dados)

    def _grav(self, id_: str):
        with self._trava:
            ativo = self.ativos.get(id_)
        return ativo.gravacao if ativo else None

    def estado_gravacao(self, id_: str) -> dict:
        grav = self._grav(id_)
        if grav is None:
            return {"ativa": False}
        return {"ativa": True, "segundos": grav.segundos(), "nivel": grav.nivel(),
                "pausada": grav.pausada, "erro": grav.erro()}

    def pausar(self, id_: str, pausar: bool) -> None:
        grav = self._grav(id_)
        dados = guardar.ler(id_)
        if grav is None or dados is None:
            return
        (grav.pausar if pausar else grav.retomar)()
        self._mudar(dados, fase="pausada" if pausar else "gravando", etapa="Pausada" if pausar else "Gravando")

    def marcar(self, id_: str) -> int | None:
        grav = self._grav(id_)
        dados = guardar.ler(id_)
        if grav is None or dados is None:
            return None
        t = int(grav.segundos())
        dados.setdefault("momentos", []).append(t)
        guardar.salvar(dados)
        return t

    def anotar(self, id_: str, texto: str) -> None:
        dados = guardar.ler(id_)
        if dados is not None and dados.get("fase") in ATIVAS:
            dados["anotacoes"] = texto[:20000]
            guardar.salvar(dados)

    def encerrar(self, id_: str) -> None:
        """Encerra a gravação e manda transcrever."""
        grav = self._grav(id_)
        dados = guardar.ler(id_)
        if grav is None or dados is None:
            return
        raw = self._pasta_tmp() / f"{id_}.raw"
        grav.encerrar(raw)
        with self._trava:
            self.ativos[id_].gravacao = None
        self._mudar(dados, raw=str(raw), fase="processando", etapa="Preparando", mensagem="",
                    duracao=audio.duracao(raw))
        self._rodar(id_)

    def descartar(self, id_: str) -> None:
        grav = self._grav(id_)
        if grav is not None:
            grav.descartar()
        with self._trava:
            self.ativos.pop(id_, None)
        guardar.apagar(id_)
        self.ao_mudar({"tipo": "removido", "id": id_})

    # ------------------------------------------------------------------ arquivo e link
    def enviar_arquivo(self, caminho: str, modo: str) -> dict:
        p = Path(caminho)
        dados = guardar.salvar({"nome": p.stem, "origem": "arquivo", "arquivo": str(p), "modo": modo,
                                "fase": "processando", "etapa": "Na fila", "momentos": [], "anotacoes": ""})
        self._rodar(dados["id"])
        return self.resumo(dados)

    def enviar_link(self, link: str, modo: str) -> dict:
        codigo = youtube.codigo_do_video(link)
        if not codigo:
            raise ValueError("Este link não parece ser de um vídeo do YouTube.")
        dados = guardar.salvar({"nome": f"YouTube {codigo}", "origem": "youtube", "video_id": codigo,
                                "url": youtube.url(codigo), "modo": modo, "fase": "processando",
                                "etapa": "Abrindo o vídeo", "momentos": [], "anotacoes": ""})
        self._rodar(dados["id"])
        return self.resumo(dados)

    # ------------------------------------------------------------------ ações sobre itens
    def tentar_de_novo(self, id_: str) -> None:
        dados = guardar.ler(id_)
        if dados is None or dados.get("fase") not in ("erro", "cancelada") or not dados.get("pode_repetir"):
            return
        self._mudar(dados, fase="processando", etapa="Na fila", mensagem="")
        self._rodar(id_)

    def cancelar(self, id_: str) -> None:
        with self._trava:
            ativo = self.ativos.get(id_)
        if ativo:
            ativo.cancelar.set()

    def apagar(self, id_: str) -> None:
        self.cancelar(id_)
        dados = guardar.ler(id_)
        if dados and dados.get("wav"):
            Path(dados["wav"]).unlink(missing_ok=True)
        guardar.apagar(id_)
        self.ao_mudar({"tipo": "removido", "id": id_})

    def gerar_notas(self, id_: str) -> None:
        """Para quem escolheu "Só o texto": gera as notas depois."""
        dados = guardar.ler(id_)
        if dados is None or not dados.get("transcricao") or dados.get("fase") in ATIVAS:
            return
        self._mudar(dados, fase="processando", etapa="Na fila", so_notas=True, mensagem="")
        self._rodar(id_)

    # ------------------------------------------------------------------ processamento
    def _rodar(self, id_: str) -> None:
        with self._trava:
            ativo = self.ativos.get(id_)
            if ativo is None:
                ativo = self.ativos[id_] = Ativo()
            ativo.cancelar.clear()
            ativo.thread = threading.Thread(target=self._processar, args=(id_, ativo), daemon=True,
                                            name=f"trabalho-{id_[:6]}")
            ativo.thread.start()

    def _esperar_vez(self, dados: dict, cancelar: threading.Event) -> None:
        self._mudar(dados, etapa="Na fila")
        while not self._vez.acquire(timeout=0.5):
            if cancelar.is_set():
                raise gemini.Cancelado()

    def _processar(self, id_: str, ativo: Ativo) -> None:
        dados = guardar.ler(id_)
        if dados is None:
            return
        cancelar = ativo.cancelar
        raw_tmp: Path | None = None
        tem_vez = False

        def etapa(texto: str) -> None:
            self._mudar(dados, etapa=texto, mensagem="")

        def avisar(texto: str) -> None:
            self._mudar(dados, mensagem=texto)

        def montar_notas() -> None:
            evento = dados.get("evento")
            etapa("Montando as notas da reunião" if evento else "Montando as notas de estudo")
            dados["notas"] = notas.gerar(dados["transcricao"], dados["nome"], dados.get("momentos"),
                                         dados.get("anotacoes", ""), reuniao=evento,
                                         cancelar=cancelar, avisar=avisar)

        try:
            if dados.get("so_notas"):
                self._esperar_vez(dados, cancelar)
                tem_vez = True
                montar_notas()
                dados["modo"] = "notas"
            else:
                fonte = self._preparar_fonte(dados, cancelar, etapa)
                raw_tmp = getattr(fonte, "raw", None)
                self._esperar_vez(dados, cancelar)
                tem_vez = True
                dados["transcricao"] = transcrever(fonte, cancelar=cancelar, avisar=avisar, etapa=etapa)
                if dados.get("modo") == "notas":
                    montar_notas()
            if tem_vez:
                self._vez.release()
                tem_vez = False
            # Deu certo: o áudio temporário e o .wav guardado são apagados.
            if raw_tmp:
                Path(raw_tmp).unlink(missing_ok=True)
            if dados.get("wav"):
                Path(dados["wav"]).unlink(missing_ok=True)
            for k in ("wav", "raw", "so_notas", "pode_repetir", "erro_notas"):
                dados.pop(k, None)
            self._mudar(dados, fase="concluida", etapa="", mensagem="", nova=True)
        except gemini.Cancelado:
            self._falhou(dados, raw_tmp, "Cancelada.", True, fase="cancelada")
        except gemini.GeminiErro as e:
            self._falhou(dados, raw_tmp, str(e), e.pode_repetir)
        except Exception as e:  # noqa: BLE001
            log.exception("Trabalho %s falhou", id_)
            self._falhou(dados, raw_tmp, f"Algo deu errado: {e}", True)
        finally:
            if tem_vez:
                self._vez.release()
            with self._trava:
                if self.ativos.get(id_) is ativo:
                    self.ativos.pop(id_, None)

    def _preparar_fonte(self, dados: dict, cancelar: threading.Event, etapa):
        origem = dados["origem"]
        if origem == "youtube":
            etapa("Abrindo o vídeo")
            if dados["nome"].startswith("YouTube "):
                dados["nome"] = youtube.titulo(dados["video_id"])
            dados["duracao"] = youtube.duracao(dados["video_id"])
            return youtube.FonteYoutube(dados["video_id"], dados["nome"], dados["duracao"])

        raw = self._pasta_tmp() / f"{dados['id']}.raw"
        if origem == "gravacao":
            if dados.get("raw") and Path(dados["raw"]).exists():
                raw = Path(dados["raw"])
            elif dados.get("wav") and Path(dados["wav"]).exists():
                etapa("Lendo o áudio guardado")
                audio.wav_para_raw(Path(dados["wav"]), raw)
            else:
                raise gemini.GeminiErro("O áudio desta gravação não existe mais.", pode_repetir=False)
            if not _tem_som_arquivo(raw):
                raise gemini.GeminiErro("A gravação ficou em silêncio: nenhum som foi captado.",
                                        pode_repetir=False)
        else:
            etapa("Lendo o som do arquivo")
            extrair = self._extrair_som
            if extrair is None:
                from .entradas.arquivo import extrair_som as extrair
            dados["duracao"] = extrair(dados["arquivo"], raw, cancelar)
        evento = dados.get("evento")
        return FonteAudio(raw, dados["nome"], cancelar,
                          participantes=(evento.get("participantes") or []) if evento else None)

    def _falhou(self, dados: dict, raw_tmp, mensagem: str, pode_repetir: bool, fase: str = "erro") -> None:
        if dados.get("so_notas"):
            dados.pop("so_notas", None)
            self._mudar(dados, fase="concluida", etapa="", mensagem="", erro_notas=mensagem)
            return
        if dados.get("origem") == "gravacao" and raw_tmp and Path(raw_tmp).exists():
            if pode_repetir:
                self._guardar_wav(dados, Path(raw_tmp))
            else:
                Path(raw_tmp).unlink(missing_ok=True)
                dados.pop("raw", None)
        elif raw_tmp:
            Path(raw_tmp).unlink(missing_ok=True)
        if dados.get("origem") == "gravacao" and not dados.get("wav"):
            pode_repetir = False
        self._mudar(dados, fase=fase, etapa="", mensagem=mensagem, pode_repetir=pode_repetir)

    # ------------------------------------------------------------------ fechar
    def fechar(self) -> None:
        """Ao fechar o app: gravações são encerradas e guardadas; o resto é cancelado."""
        with self._trava:
            itens = list(self.ativos.items())
        for id_, ativo in itens:
            if ativo.gravacao is not None:
                dados = guardar.ler(id_)
                raw = self._pasta_tmp() / f"{id_}.raw"
                try:
                    ativo.gravacao.encerrar(raw)
                    if dados:
                        self._guardar_wav(dados, raw)
                        dados.update(fase="erro", etapa="", pode_repetir=bool(dados.get("wav")),
                                     mensagem="O app foi fechado durante a gravação. O áudio foi guardado.")
                        guardar.salvar(dados)
                except Exception:  # noqa: BLE001
                    log.exception("Falha ao encerrar a gravação %s", id_)
            ativo.cancelar.set()
        for _id, ativo in itens:
            if ativo.thread is not None:
                ativo.thread.join(timeout=5)


def _tem_som_arquivo(raw: Path) -> bool:
    """Confere, de 10 em 10 minutos, se existe algum som (sem carregar horas na memória)."""
    return any(audio.tem_som(audio.ler(raw, a, a + 600)) for a in range(0, int(audio.duracao(raw)) + 1, 600))
