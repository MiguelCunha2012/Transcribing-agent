"""Ponto de partida do app.

Para abrir rápido, aqui só se carrega o mínimo do Qt: a tela de abertura
aparece na hora, e só depois vêm a janela (navegador embutido) e o resto.
O Gemini, o Word e o Drive só são carregados quando usados.
"""
from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QMainWindow, QSplashScreen

from . import config

PASTA_UI = config.PACOTE / "ui"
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


def _tela_de_abertura(app: QApplication) -> QSplashScreen:
    escuro = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    fundo, texto = ("#1e2128", "#e7e9ee") if escuro else ("#ffffff", "#1d2129")
    imagem = QPixmap(360, 220)
    imagem.fill(QColor(fundo))
    tela = QSplashScreen(imagem)
    from PySide6.QtGui import QPainter
    pintor = QPainter(imagem)
    icone = QIcon(str(PASTA_UI / "icone.png")).pixmap(88, 88)
    pintor.drawPixmap((360 - 88) // 2, 36, icone)
    pintor.setPen(QColor(texto))
    fonte = QFont("Segoe UI", 13)
    fonte.setBold(True)
    pintor.setFont(fonte)
    pintor.drawText(0, 140, 360, 30, Qt.AlignmentFlag.AlignCenter, "Transcrição de aulas")
    pintor.setFont(QFont("Segoe UI", 10))
    pintor.setPen(QColor("#9aa1ad"))
    pintor.drawText(0, 170, 360, 24, Qt.AlignmentFlag.AlignCenter, "Abrindo…")
    pintor.end()
    tela.setPixmap(imagem)
    tela.show()
    app.processEvents()
    return tela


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

    abertura = _tela_de_abertura(app)
    from .janela import Janela  # o pesado (navegador embutido, áudio, armazenamento) vem agora
    janela = Janela()
    servidor = _ouvir_outras_instancias(janela)  # noqa: F841 (precisa ficar vivo)

    def mostrar():
        janela.show()
        abertura.finish(janela)

    # A janela só aparece com a página pronta (sem tela vazia); no máximo 8 s de espera.
    janela.vista.loadFinished.connect(lambda _ok: mostrar() if not janela.isVisible() else None)
    from PySide6.QtCore import QTimer
    QTimer.singleShot(8000, lambda: mostrar() if not janela.isVisible() else None)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
