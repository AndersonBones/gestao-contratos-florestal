<#
.SYNOPSIS
  Faz uma cópia de segurança do banco SQLite (biomassa.db + WAL/SHM se
  existirem) para uma pasta de backups, com timestamp ou sobrescrevendo
  sempre o mesmo arquivo.

.DESCRIPTION
  Pensado para ser agendado no Agendador de Tarefas do Windows (Task
  Scheduler), rodando periodicamente (ex.: diário) contra o caminho de rede
  onde o banco vive de fato.

  Por padrão, historiza: cada execução cria um arquivo com timestamp e
  mantém só os N backups mais recentes (padrão 14). Com -Overwrite, não
  historiza: sempre grava/sobrescreve o mesmo arquivo "biomassa_backup.db"
  (sem timestamp, sem retenção — o parâmetro Retencao é ignorado nesse modo).

.PARAMETER DbPath
  Caminho do arquivo biomassa.db a copiar. Por padrão, usa o banco do próprio
  projeto (uso em desenvolvimento). Em produção, apontar para o caminho de
  rede real, ex.: -DbPath "\\servidor\biomassa\biomassa.db".

.PARAMETER BackupDir
  Pasta onde os backups são gravados. Padrão: "backups" dentro do projeto.

.PARAMETER Retencao
  Quantos backups mais recentes manter (os mais antigos além disso são
  apagados). Padrão: 14. Ignorado quando -Overwrite é usado.

.PARAMETER Overwrite
  Não historiza: sobrescreve sempre "biomassa_backup.db" em vez de criar um
  arquivo novo com timestamp a cada execução.

.EXAMPLE
  .\scripts\backup_db.ps1

.EXAMPLE
  .\scripts\backup_db.ps1 -DbPath "\\servidor\biomassa\biomassa.db" -BackupDir "\\servidor\biomassa\backups" -Retencao 30

.EXAMPLE
  .\scripts\backup_db.ps1 -DbPath "\\servidor\biomassa\biomassa.db" -BackupDir "\\servidor\biomassa\backups" -Overwrite
#>
param(
    [string]$DbPath    = (Join-Path $PSScriptRoot "..\biomassa.db"),
    [string]$BackupDir = (Join-Path $PSScriptRoot "..\backups"),
    [int]$Retencao     = 14,
    [switch]$Overwrite
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $DbPath)) {
    Write-Error "Banco não encontrado em: $DbPath"
    exit 1
}

if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
}

if ($Overwrite) {
    $destino = Join-Path $BackupDir "biomassa_backup.db"
} else {
    $timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $destino   = Join-Path $BackupDir "biomassa_$timestamp.db"
}

Copy-Item -Path $DbPath -Destination $destino -Force
Write-Output "Backup criado: $destino"

# Copia também -wal/-shm se existirem (modo WAL do SQLite) — não são
# estritamente necessários pra restaurar (o .db sozinho já é consistente no
# ponto da cópia), mas ajudam a diagnosticar se algo der errado.
foreach ($sufixo in @("-wal", "-shm")) {
    $origem = "$DbPath$sufixo"
    if (Test-Path $origem) {
        Copy-Item -Path $origem -Destination "$destino$sufixo" -Force
    } elseif ($Overwrite) {
        # Sem -wal/-shm nesta execução (ex.: banco fechado) — remove os da
        # execução anterior pra não deixar lixo desatualizado junto do backup.
        Remove-Item -Path "$destino$sufixo" -Force -ErrorAction SilentlyContinue
    }
}

if (-not $Overwrite) {
    # Retenção: mantém só os $Retencao backups mais recentes.
    $backups = Get-ChildItem -Path $BackupDir -Filter "biomassa_*.db" | Sort-Object LastWriteTime -Descending
    if ($backups.Count -gt $Retencao) {
        $antigos = $backups | Select-Object -Skip $Retencao
        foreach ($b in $antigos) {
            Remove-Item -Path $b.FullName -Force
            Remove-Item -Path "$($b.FullName)-wal" -Force -ErrorAction SilentlyContinue
            Remove-Item -Path "$($b.FullName)-shm" -Force -ErrorAction SilentlyContinue
        }
        Write-Output "Removidos $($antigos.Count) backup(s) antigo(s) (retenção: $Retencao)."
    }
}
