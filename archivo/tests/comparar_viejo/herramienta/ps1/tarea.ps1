# tarea.ps1 - el script de juguete que el juguete corre por el transporte.
param([string]$Modo = 'ensayo')

$ErrorActionPreference = 'Stop'
# un comentario que la plantilla no trae
$resultado = @{ Modo = $Modo; Grupos = @('lectores-uno', 'lectores-dos') }
Write-Output (ConvertTo-Json $resultado -Compress)
