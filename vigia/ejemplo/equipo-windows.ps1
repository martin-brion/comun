# Lector de ejemplo de un equipo Windows para el vigía (CONTRATO §11): un host de hipervisor o un controlador de dominio.
# SOLO LEE. No instala, no baja, no reinicia y no cambia ninguna configuración. Imprime una lectura con la forma fija
# `esquema: 1` y nada más.
#
# NO SE PROBÓ CONTRA UN EQUIPO REAL. Antes de usarlo, correrlo a mano en el equipo y revisar lo que imprime.
#
# Uso, por ejemplo desde el servidor del vigía, con una llave que en el equipo solo permite este comando:
#   "lector": ["ssh", "-o", "BatchMode=yes", "equipo-1", "powershell", "-NoProfile", "-NonInteractive",
#              "-File", "C:/vigia/equipo-windows.ps1"]
#
# Qué mide:
# - version: la del sistema con su revisión (por ejemplo, 10.0.20348.2340).
# - disponible: null. Windows no publica «una versión siguiente»: lo que falta va en `pendientes`.
# - pendientes: lo que el propio Windows Update ofrece y no está instalado. `seguridad` si es de la categoría de
#   actualizaciones de seguridad o trae la severidad de su boletín. La búsqueda consulta el servicio de actualizaciones:
#   pregunta, no baja nada. Si no terminó bien del todo (con errores, con advertencias o parcial), null.
# - reinicio_pedido: si Windows Update o el servicio de componentes piden reiniciar.
# - automaticas: si se instalan solas, por directiva o por la configuración del agente. Sin una ni otra, null.
# - ultima_instalacion: la última instalación que salió bien, del historial de Windows Update.
# Lo que no se pudo medir queda en null: el vigía lo toma como desconocido, nunca como bien.

$ErrorActionPreference = 'Stop'
# Los caracteres que admite la lectura; lo demás pasa a '_' (si no, el vigía la rechaza entera).
$admitidos = '[^\w .:/@+~()\[\],=-]'

function Limpiar([string]$valor, [int]$largo) {
    if ($null -eq $valor) { return $null }
    $v = $valor -replace $admitidos, '_'
    if ($v.Length -gt $largo) { $v = $v.Substring(0, $largo) }
    return $v
}

function Segundos([datetime]$fechaUtc) {
    return [int64]([DateTimeOffset]::new([DateTime]::SpecifyKind($fechaUtc, 'Utc'))).ToUnixTimeSeconds()
}

$version = $null
try {
    $so = Get-CimInstance -ClassName Win32_OperatingSystem
    $revision = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -Name UBR).UBR
    $version = Limpiar ('{0}.{1}' -f $so.Version, $revision) 120
} catch { $version = $null }

$sesion = $null
$pendientes = $null
try {
    $sesion = New-Object -ComObject Microsoft.Update.Session
    $buscador = $sesion.CreateUpdateSearcher()
    $hallados = $buscador.Search('IsInstalled=0 and IsHidden=0')
    # Solo una búsqueda completa cuenta: ResultCode 2 (orcSucceeded) y ninguna advertencia. Una que terminó con errores
    # (3), con advertencias o parcial puede no traer justo lo pendiente: eso es null («no se pudo medir»), nunca una
    # lista vacía que diga «nada pendiente».
    if ($hallados.ResultCode -ne 2 -or $null -eq $hallados.Warnings -or $hallados.Warnings.Count -ne 0) {
        throw 'busqueda incompleta'
    }
    $lista = @()
    foreach ($u in $hallados.Updates) {
        $seguridad = -not [string]::IsNullOrEmpty($u.MsrcSeverity)
        foreach ($c in $u.Categories) {
            # «Security Updates», por su identificador: no depende del idioma del sistema.
            if ($c.CategoryID -eq '0fa1201d-4330-4fa8-8ae9-b877473b6441') { $seguridad = $true }
        }
        $lista += , ([ordered]@{ nombre = (Limpiar $u.Title 200); seguridad = $seguridad })
    }
    $pendientes = $lista
} catch { $pendientes = $null }

$reinicio = $null
try {
    $reinicio = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or
                (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or
                [bool](New-Object -ComObject Microsoft.Update.SystemInfo).RebootRequired
} catch { $reinicio = $null }

$automaticas = $null
try {
    $directiva = $null
    if (Test-Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU') {
        $directiva = Get-ItemProperty -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU'
    }
    if ($directiva -and $directiva.NoAutoUpdate -eq 1) { $automaticas = $false }
    elseif ($directiva -and $null -ne $directiva.AUOptions) {
        # 4: baja e instala sola. 2, 3 y 7: solo avisa o baja y espera a una persona. Otro valor: no se sabe.
        if ($directiva.AUOptions -eq 4) { $automaticas = $true }
        elseif (@(2, 3, 7) -contains $directiva.AUOptions) { $automaticas = $false }
    } else {
        $nivel = (New-Object -ComObject Microsoft.Update.AutoUpdate).Settings.NotificationLevel
        if ($nivel -eq 4) { $automaticas = $true }
        elseif (@(1, 2, 3) -contains $nivel) { $automaticas = $false }
    }
} catch { $automaticas = $null }

$ultima = $null
try {
    if ($null -eq $sesion) { $sesion = New-Object -ComObject Microsoft.Update.Session }
    $historia = $sesion.CreateUpdateSearcher()
    $total = $historia.GetTotalHistoryCount()
    if ($total -gt 0) {
        # Operación 1: instalación. Resultado 2: salió bien. La fecha del historial está en UTC.
        $fechas = @($historia.QueryHistory(0, [Math]::Min($total, 500)) |
                    Where-Object { $_.Operation -eq 1 -and $_.ResultCode -eq 2 } | ForEach-Object { $_.Date })
        if ($fechas.Count -gt 0) { $ultima = Segundos (($fechas | Sort-Object -Descending)[0]) }
    }
} catch { $ultima = $null }

$lectura = [ordered]@{
    esquema            = 1
    tomada             = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    version            = $version
    disponible         = $null
    pendientes         = $pendientes
    reinicio_pedido    = $reinicio
    automaticas        = $automaticas
    ultima_instalacion = $ultima
}
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::Out.Write((ConvertTo-Json -InputObject $lectura -Depth 5 -Compress))
