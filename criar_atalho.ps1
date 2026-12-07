# Cria atalhos "Transcrição de aulas" na Área de Trabalho e no Menu Iniciar.
# O atalho abre o app sem janela de console (pythonw).
# Uso: powershell -ExecutionPolicy Bypass -File criar_atalho.ps1

$ErrorActionPreference = "Stop"
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = Join-Path $raiz ".venv\Scripts\pythonw.exe"
$icone = Join-Path $raiz "app_transcricao\ui\icone.ico"

if (-not (Test-Path $pythonw)) {
    Write-Host "Ambiente .venv não encontrado. Criando e instalando dependências..."
    python -m venv (Join-Path $raiz ".venv")
    & (Join-Path $raiz ".venv\Scripts\pip.exe") install -r (Join-Path $raiz "requirements.txt")
}

$destinos = @(
    [Environment]::GetFolderPath("Desktop"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "")
)

$shell = New-Object -ComObject WScript.Shell
foreach ($pasta in $destinos) {
    $caminho = Join-Path $pasta "Transcrição de aulas.lnk"
    $atalho = $shell.CreateShortcut($caminho)
    $atalho.TargetPath = $pythonw
    $atalho.Arguments = "-m app_transcricao"
    $atalho.WorkingDirectory = $raiz
    $atalho.IconLocation = "$icone,0"
    $atalho.Description = "Transcrever aulas e vídeos com o Gemini"
    $atalho.Save()
    Write-Host "Atalho criado: $caminho"
}
