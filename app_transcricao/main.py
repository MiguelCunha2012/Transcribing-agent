"""Janela do app: PySide6 + QWebEngineView, com uma ponte (QWebChannel) para a página.

Segurança: quem escolhe arquivos é a janela do sistema aberta pelo Python
(QFileDialog). A página manda só ids, nunca caminhos.
"""
from __future__ import annotations

import json
import logging
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox

from . import config, drive, guardar, notas, word
from .entradas import arquivo
from .trabalhos import Gerente

log = logging.getLogger("app_transcricao")
PASTA_UI = config.PACOTE / "ui"
MAX_ARQUIVOS = 5


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _ok(**dados) -> str:
    return _json({"ok": True, **dados})


def _erro(mensagem: str) -> str:
    return _json({"ok": False, "erro": mensagem})


class Ponte(QObject):
    """Tudo o que a página pode pedir ao Python."""

    evento = Signal(str)          # para a página (sempre na thread da tela)
    _interno = Signal(str)        # das threads de fundo para cá

    def __init__(self, janela: QMainWindow):
        super().__init__()
        self.janela = janela
        self._interno.connect(self.evento.emit, Qt.ConnectionType.QueuedConnection)
        self.gerente = Gerente(ao_mudar=lambda e: self._interno.emit(_json(e)))

    def _fundo(self, nome: str, funcao, *args) -> None:
        """Roda algo demorado fora da tela e avisa a página com um evento."""
        def rodar():
            try:
                resultado = funcao(*args)
                self._interno.emit(_json({"tipo": nome, "ok": True, "dados": resultado}))
            except Exception as e:  # noqa: BLE001
                log.exception("%s falhou", nome)
                self._interno.emit(_json({"tipo": nome, "ok": False, "erro": str(e)}))
        threading.Thread(target=rodar, daemon=True).start()

    # ------------------------------------------------------------ início
    @Slot(result=str)
    def inicio(self) -> str:
        pref = guardar.preferencias()
        return _ok(tem_chave=bool(config.chave_gemini()), drive=drive.configurado(),
                   pasta_drive=pref.get("pasta_drive"), modo=pref.get("modo", "notas"),
                   fonte=pref.get("fonte", "computador"), saidas=str(config.PASTA_SAIDAS),
                   plataforma=sys.platform)

    @Slot(str, result=str)
    def salvar_chave(self, chave: str) -> str:
        if len(chave.strip()) < 20:
            return _erro("Essa chave parece curta demais.")
        config.salvar_chave_gemini(chave)
        return _ok()

    @Slot(str, result=str)
    def lista(self, busca: str) -> str:
        return _ok(itens=self.gerente.lista(busca))

    @Slot(str, result=str)
    def abrir(self, id_: str) -> str:
        dados = self.gerente.abrir(id_)
        return _ok(item=dados) if dados else _erro("Transcrição não encontrada.")

    @Slot(str, str)
    def preferencia(self, chave: str, valor: str) -> None:
        if chave in ("modo", "fonte"):
            guardar.salvar_preferencia(chave, valor)

    # ------------------------------------------------------------ gravar
    @Slot(str, str, str, result=str)
    def gravar(self, nome: str, fonte: str, modo: str) -> str:
        if not config.chave_gemini():
            return _erro("Coloque a chave do Gemini antes de gravar.")
        try:
            return _ok(item=self.gerente.iniciar_gravacao(nome, fonte, modo))
        except Exception as e:  # noqa: BLE001
            log.exception("Não consegui iniciar a gravação")
            # apaga o registro que ficou sem gravação
            for d in guardar.todas():
                if d.get("fase") == "gravando" and d["id"] not in self.gerente.ativos:
                    guardar.apagar(d["id"])
            return _erro(str(e))

    @Slot(str, result=str)
    def estado_gravacao(self, id_: str) -> str:
        return _json(self.gerente.estado_gravacao(id_))

    @Slot(str, bool)
    def pausar(self, id_: str, pausar: bool) -> None:
        self.gerente.pausar(id_, pausar)

    @Slot(str, result=str)
    def marcar(self, id_: str) -> str:
        return _json({"tempo": self.gerente.marcar(id_)})

    @Slot(str, str)
    def anotar(self, id_: str, texto: str) -> None:
        self.gerente.anotar(id_, texto)

    @Slot(str)
    def encerrar(self, id_: str) -> None:
        threading.Thread(target=self.gerente.encerrar, args=(id_,), daemon=True).start()

    @Slot(str)
    def descartar(self, id_: str) -> None:
        self.gerente.descartar(id_)

    # ------------------------------------------------------------ enviar
    @Slot(str, result=str)
    def escolher_arquivos(self, modo: str) -> str:
        if not config.chave_gemini():
            return _erro("Coloque a chave do Gemini antes de enviar.")
        filtro = "Vídeo ou áudio (" + " ".join(f"*{e}" for e in sorted(arquivo.FORMATOS)) + ")"
        caminhos, _ = QFileDialog.getOpenFileNames(self.janela, "Escolher vídeo ou áudio", str(Path.home()), filtro)
        if not caminhos:
            return _ok(itens=[])
        if len(caminhos) > MAX_ARQUIVOS:
            return _erro(f"Escolha até {MAX_ARQUIVOS} arquivos de uma vez.")
        recusados = [Path(c).name for c in caminhos if not arquivo.aceito(c)]
        if recusados:
            return _erro("Formato sem suporte: " + ", ".join(recusados))
        return _ok(itens=[self.gerente.enviar_arquivo(c, modo) for c in caminhos])

    @Slot(str, str, result=str)
    def enviar_link(self, link: str, modo: str) -> str:
        if not config.chave_gemini():
            return _erro("Coloque a chave do Gemini antes de enviar.")
        try:
            return _ok(item=self.gerente.enviar_link(link, modo))
        except ValueError as e:
            return _erro(str(e))

    # ------------------------------------------------------------ itens
    @Slot(str)
    def tentar_de_novo(self, id_: str) -> None:
        self.gerente.tentar_de_novo(id_)

    @Slot(str)
    def cancelar(self, id_: str) -> None:
        self.gerente.cancelar(id_)

    @Slot(str)
    def apagar(self, id_: str) -> None:
        self.gerente.apagar(id_)

    @Slot(str)
    def gerar_notas(self, id_: str) -> None:
        self.gerente.gerar_notas(id_)

    @Slot(str)
    def copiar(self, texto: str) -> None:
        QApplication.clipboard().setText(texto)

    @Slot(str)
    def abrir_link(self, url: str) -> None:
        if url.startswith(("https://", "http://")):
            QDesktopServices.openUrl(QUrl(url))

    # ------------------------------------------------------------ salvar no computador
    @Slot(str, result=str)
    def salvar_local(self, id_: str) -> str:
        """Abre a janela do sistema para escolher (ou criar) a pasta e salva o Word lá."""
        dados = guardar.ler(id_)
        if dados is None or not dados.get("transcricao"):
            return _erro("Transcrição não encontrada.")
        inicio = guardar.preferencias().get("pasta_local") or ""
        if not inicio or not Path(inicio).is_dir():
            inicio = str(Path.home() / "Documents")
        pasta = QFileDialog.getExistingDirectory(
            self.janela, "Escolha a pasta onde salvar o Word (dá para criar uma pasta nova aqui)", inicio)
        if not pasta:
            return _ok(cancelado=True)
        try:
            caminho = word.salvar(dados, Path(pasta))
        except (word.ArquivoEmUso, FileNotFoundError) as e:
            return _erro(str(e))
        except OSError as e:
            log.exception("Falha ao salvar o Word")
            return _erro(f"Não consegui salvar o arquivo: {e}")
        dados["arquivo_local"] = str(caminho)
        guardar.salvar(dados)
        guardar.salvar_preferencia("pasta_local", pasta)
        self.evento.emit(_json({"tipo": "trabalho", "item": self.gerente.resumo(dados)}))
        return _ok(caminho=str(caminho), pasta=pasta)

    @Slot(str)
    def abrir_arquivo_local(self, id_: str) -> None:
        dados = guardar.ler(id_)
        if dados and dados.get("arquivo_local") and Path(dados["arquivo_local"]).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(dados["arquivo_local"]))

    @Slot(str)
    def mostrar_arquivo(self, id_: str) -> None:
        dados = guardar.ler(id_)
        if dados and dados.get("arquivo_local") and Path(dados["arquivo_local"]).parent.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(dados["arquivo_local"]).parent)))

    # ------------------------------------------------------------ Drive
    @Slot(str)
    def drive_listar(self, pasta_id: str) -> None:
        self._fundo("drive_pastas", drive.listar, pasta_id or "root")

    @Slot(str)
    def drive_buscar(self, nome: str) -> None:
        self._fundo("drive_pastas", drive.buscar, nome)

    @Slot(str, str)
    def drive_criar_pasta(self, nome: str, pai: str) -> None:
        def criar():
            nova = drive.criar_pasta(nome, pai or "root")
            return drive.listar(nova["id"])
        self._fundo("drive_pastas", criar)

    @Slot(str, str, str)
    def drive_salvar(self, id_: str, pasta_id: str, pasta_nome: str) -> None:
        def salvar():
            dados = guardar.ler(id_)
            if dados is None:
                raise ValueError("Transcrição não encontrada.")
            link = drive.subir_doc(notas.titulo_doc(dados), notas.html_doc(dados), pasta_id)
            dados["doc_url"] = link
            guardar.salvar(dados)
            guardar.salvar_preferencia("pasta_drive", {"id": pasta_id, "name": pasta_nome})
            return {"id": id_, "url": link}
        self._fundo("drive_salvo", salvar)

    @Slot()
    def drive_desconectar(self) -> None:
        drive.desconectar()


class Pagina(QWebEnginePage):
    """Links externos abrem no navegador do sistema."""

    def acceptNavigationRequest(self, url, tipo, principal):  # noqa: N802
        if url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, tipo, principal)

    def javaScriptConsoleMessage(self, nivel, mensagem, linha, origem):  # noqa: N802
        log.info("JS %s:%s %s", Path(origem).name, linha, mensagem)


class Janela(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Transcrição de aulas")
        self.resize(1100, 780)
        self.vista = QWebEngineView(self)
        self.vista.setPage(Pagina(self.vista))
        self.ponte = Ponte(self)
        canal = QWebChannel(self.vista.page())
        canal.registerObject("ponte", self.ponte)
        self.vista.page().setWebChannel(canal)
        self.vista.load(QUrl.fromLocalFile(str(PASTA_UI / "index.html")))
        self.setCentralWidget(self.vista)
        # Ctrl+M marca momento mesmo com o foco na caixa de anotações
        atalho = QShortcut(QKeySequence("Ctrl+M"), self)
        atalho.activated.connect(lambda: self.vista.page().runJavaScript("window.marcarMomento && marcarMomento()"))

    def closeEvent(self, evento):  # noqa: N802
        if self.ponte.gerente.tem_ativos():
            r = QMessageBox.question(
                self, "Fechar o app?",
                "Há transcrições ou gravações em andamento.\n\n"
                "As gravações serão encerradas e o áudio fica guardado para \"Tentar de novo\". "
                "O que estiver sendo transcrito será interrompido.\n\nFechar mesmo assim?")
            if r != QMessageBox.StandardButton.Yes:
                evento.ignore()
                return
        self.ponte.gerente.fechar()
        evento.accept()


NOME_INSTANCIA = "transcricao-de-aulas-instancia-unica"


def _ja_aberto() -> bool:
    """Se o app já está aberto, pede para ele aparecer e devolve True."""
    from PySide6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(NOME_INSTANCIA)
    if sock.waitForConnected(300):
        sock.write(b"mostrar")
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return True
    return False


def _ouvir_outras_instancias(janela: QMainWindow):
    from PySide6.QtNetwork import QLocalServer
    QLocalServer.removeServer(NOME_INSTANCIA)  # sobra de um app que fechou mal
    servidor = QLocalServer(janela)

    def trazer_para_frente():
        conexao = servidor.nextPendingConnection()
        if conexao:
            conexao.close()
        janela.setWindowState(janela.windowState() & ~Qt.WindowState.WindowMinimized)
        janela.show()
        janela.raise_()
        janela.activateWindow()

    servidor.newConnection.connect(trazer_para_frente)
    servidor.listen(NOME_INSTANCIA)
    return servidor


def main() -> int:
    config.garantir_pastas()
    manipuladores: list[logging.Handler] = [
        logging.FileHandler(config.PASTA_DADOS / "app.log", encoding="utf-8")]
    if sys.stderr is not None:  # com pythonw (sem console) não há stderr
        manipuladores.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=manipuladores)
    if sys.platform == "win32":
        # Faz a barra de tarefas mostrar o ícone do app, e não o do Python.
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TranscricaoDeAulas.App")
    app = QApplication(sys.argv)
    app.setApplicationName("Transcrição de aulas")
    if _ja_aberto():
        return 0
    icone = PASTA_UI / ("icone.ico" if sys.platform == "win32" else "icone.svg")
    if icone.exists():
        app.setWindowIcon(QIcon(str(icone)))
    janela = Janela()
    servidor = _ouvir_outras_instancias(janela)  # noqa: F841 (precisa ficar vivo)
    janela.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
