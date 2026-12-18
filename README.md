# Transcrição de aulas

App de computador (Windows, Mac e Linux) para transcrever aulas e vídeos com o
Gemini e montar notas de estudo.

Você pode trazer o conteúdo de três jeitos:

- **Gravar:** grava o som do computador, o microfone ou os dois.
- **Arquivo:** aceita `.mp4 .mov .m4v .avi .mkv .webm .wmv .mp3 .m4a .wav .ogg .opus .aac .flac .wma`, até 6 h cada e até 5 arquivos de uma vez.
- **Link do YouTube:** só vídeos públicos. O app não baixa nada: o próprio Gemini abre o vídeo.

Depois disso o caminho é um só. O Gemini transcreve com `[HH:MM:SS]`. O app
conserta os tempos. O Gemini monta as notas de estudo (resumo, assuntos,
conceitos, perguntas e tarefas).

Quando a transcrição termina, você escolhe onde guardar:

- **Salvar no computador:** abre a janela do Windows para você escolher (ou criar) a
  pasta, por exemplo `Transcrições\Cálculo`. O arquivo sai em **Word (.docx)**,
  com as notas e a transcrição. O app lembra a última pasta usada.
- **Salvar no Drive:** vira um Google Docs na pasta do Drive que você escolher.

Dá para usar as duas opções na mesma transcrição.

## Instalar

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

## Abrir como um app normal (Windows)

Para criar os atalhos **Transcrição de aulas** na Área de Trabalho e no Menu
Iniciar, rode uma vez:

```powershell
powershell -ExecutionPolicy Bypass -File criar_atalho.ps1
```

Depois disso, é só clicar no atalho. O app abre sem a janela preta do console.
Se ele já estiver aberto, o clique só traz a janela para frente. Para fixar na
barra de tarefas, clique com o botão direito no ícone enquanto o app está
aberto e escolha **Fixar na barra de tarefas**. Se você mudar a pasta do
projeto de lugar, rode o script de novo.

## Rodar pelo terminal

```powershell
.venv\Scripts\python -m app_transcricao
```

Na primeira vez, cole a chave do Gemini no aviso que aparece no topo da tela.
Ela é gratuita e se cria em https://aistudio.google.com/apikey. Se preferir,
copie o `.env.example` para `.env` e preencha a chave lá.

### Som do computador

- **Windows:** funciona direto (loopback do WASAPI, pelo `soundcard`).
- **Mac:** instale o [BlackHole](https://existential.audio/blackhole/) e mande o som para ele (Configuração de Áudio MIDI → dispositivo de saída múltipla).
- **Linux:** usa o dispositivo "monitor" do PulseAudio/PipeWire.

### Google Agenda e Google Drive (opcionais)

Os dois usam o mesmo arquivo `credentials.json`. Você cria uma vez só:

1. Entre no [Google Cloud Console](https://console.cloud.google.com/) e crie um projeto.
2. Em **APIs e serviços → Biblioteca**, ative a **Google Calendar API** (para a
   Agenda) e a **Google Drive API** (para o Drive).
3. Configure a **tela de consentimento OAuth**. Se o app ficar em modo
   **Teste**, adicione o seu e-mail como usuário de teste.
4. Em **Credenciais**, crie um **ID do cliente OAuth** do tipo **App para computador**.
5. Baixe o JSON e salve como `credentials/credentials.json` dentro do projeto.
   A pasta `credentials/` inteira fica fora do git: nada dela vai para o repositório.

Cada serviço pede a própria autorização no navegador, na primeira vez:

- **Agenda:** só leitura dos eventos. O app não altera nada na sua agenda.
- **Drive:** acesso completo, porque o `drive.file` não deixa salvar numa pasta
  que o app não criou.

Em modo Teste, a autorização costuma vencer em 7 dias, e o app pede para
conectar de novo. Publicar o app no Google Cloud evita isso, mas o Google mostra
um aviso de "app não verificado" ao conectar.

## Gravar uma reunião da agenda

O cartão **Agenda** mostra as reuniões de hoje e de amanhã da sua agenda
principal. Eventos de dia inteiro, cancelados ou que você recusou não aparecem.

- **Gravar:** grava o computador e o microfone, com o título da reunião.
- **Entrar e gravar:** faz o mesmo e abre a chamada (Meet, Zoom, Teams ou Webex).

O texto sai depois que você clica em **Encerrar e transcrever**. As notas de
reunião trazem resumo, decisões, tarefas com responsável e prazo, assuntos e
pendências. Os nomes dos convidados vão para o Gemini, para ajudar a identificar
quem fala. Ele pode errar, porque o áudio vira uma faixa só.

Avise os participantes de que a reunião está sendo gravada. Com fone de ouvido, o
microfone não capta de novo o som das caixas.

## Onde fica salvo

| O quê | Onde |
|---|---|
| Cada transcrição (texto, notas, momentos, link do Docs) | `~/.transcricao_aulas/<id>.json` |
| Preferências (última pasta do computador e do Drive, modo, fonte) | `~/.transcricao_aulas/preferencias.json` |
| Autorizações do Google | `~/.transcricao_aulas/token_agenda.json` e `token_drive.json` |
| Última lista da agenda | `~/.transcricao_aulas/agenda.json` |
| Log | `~/.transcricao_aulas/app.log` |
| Word | Na pasta que você escolher: `AAAA-MM-DD - título.docx` |
| Áudio de uma gravação que falhou | `~/Documents/Transcrições/*.wav` (apagado quando der certo) |

Para mudar as pastas, use `TRANSCRICOES_DADOS` e `TRANSCRICOES_SAIDAS` no `.env`.

## Estrutura

```
app_transcricao/
├── main.py           # janela PySide6 + QWebEngineView e a ponte com a página
├── config.py         # chave, modelos, pastas (TAXA = 16 kHz)
├── gemini.py         # cliente, troca de modelo, esperas, recusas
├── transcrever.py    # partes, continuação de resposta cortada, _arrumar
├── notas.py          # molde pydantic, secoes() e HTML do Docs
├── word.py           # gera o .docx a partir das mesmas seções
├── guardar.py        # .json atômico, busca sem acento, preferências
├── google_login.py   # login do Google, com autorização separada por serviço
├── agenda.py         # reuniões de hoje e amanhã (só leitura)
├── drive.py          # pastas e upload como Google Docs
├── trabalhos.py      # fila (um pedido ao Gemini por vez), fases, Tentar de novo
├── audio.py          # PCM 16 kHz mono: ler, volume, WAV, misturar
├── entradas/
│   ├── gravar.py     # microfone + som do sistema -> .raw por faixa
│   ├── arquivo.py    # extrair_som com QAudioDecoder (sem ffmpeg)
│   └── youtube.py    # validar link, título (oEmbed), duração (count_tokens), parte com fps 0.1
└── ui/               # index.html, app.js, style.css
```

## Testes

Os testes usam um Gemini falso, então não gastam cota:

```powershell
.venv\Scripts\python -m pytest -q
```

## Quanto gasta (plano gratuito)

| Ação | Pedidos |
|---|---|
| Transcrever até 90 min (arquivo ou gravação) ou até 1 h (YouTube) | 1 |
| Cada parte a mais, ou cada continuação de resposta cortada | +1 |
| Notas de estudo | 1 |
| Duração do YouTube (`count_tokens`) | 0 |

No plano gratuito, cada modelo tem 20 pedidos por dia. Quando um modelo
esgota a cota do dia ou está sobrecarregado, o app passa sozinho para o
próximo da lista.
