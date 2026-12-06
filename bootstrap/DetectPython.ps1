<#
    Quietly discover a compatible host Python interpreter.

    Read-only detection: no package installs or system configuration changes.
    All output stays within the application workflow.
    Write only:
      - The output file (one line, a pythonw.exe path or empty).
      - The matching JSON diagnostics (no hard-coded personal paths).

    The local ignore-host marker allows standalone testing
    without modifying the machine.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$appRoot,
    [Parameter(Mandatory = $true)][string]$outputFile
)

$ErrorActionPreference = 'Continue'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$candidates = New-Object System.Collections.Generic.List[object]
$seen = New-Object System.Collections.Generic.HashSet[string]
$diagnostics = New-Object System.Collections.Generic.List[string]
$referenceVersion = '3.12.9'
$bootstrapDir = Join-Path $appRoot 'bootstrap'
$legacyState = Test-Path -LiteralPath (Join-Path $bootstrapDir 'etat') -PathType Container
$stateDir = if ($legacyState) { Join-Path $bootstrapDir 'etat' } else { Join-Path $bootstrapDir 'state' }
function Get-CompatibleFile([string]$Directory, [string]$English, [string]$Legacy) {
    $old = Join-Path $Directory $Legacy
    $new = Join-Path $Directory $English
    if (Test-Path -LiteralPath $old -PathType Leaf) { return $old }
    if (Test-Path -LiteralPath $new -PathType Leaf) { return $new }
    if ($legacyState) { return $old }
    return $new
}
$ignoreHostMarker = Get-CompatibleFile $stateDir 'ignore_host_python.marker' 'ignorer_python_hote.marqueur'
$skipHostPython = Test-Path -LiteralPath $ignoreHostMarker

# Avoid double quotes here: Windows PowerShell 5.1 can alter them
# when forwarding an argument to a native executable.
$probeScript = @'
import json, os, platform, struct, sys
r = {'version': platform.python_version(), 'bits': struct.calcsize('P') * 8,
     'pythonw': False, 'tkinter': False, 'tcltk': '', 'pip': False, 'venv': False,
     'executable': sys.executable}
try:
    r['pythonw'] = os.path.isfile(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))
except Exception:
    pass
try:
    import tkinter as tk
    inter = tk.Tcl()
    r['tkinter'] = True
    r['tcltk'] = str(inter.call('info', 'patchlevel'))
except Exception:
    pass
for module in ('pip', 'venv'):
    try:
        __import__(module)
        r[module] = True
    except Exception:
        pass
print('__RESULTAT__' + json.dumps(r))
'@

function Read-PEArchitecture {
    param([string]$filePath)
    try {
        $stream = New-Object System.IO.FileStream($filePath, [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        try {
            $buffer = New-Object byte[] 4096
            $bytesRead = $stream.Read($buffer, 0, $buffer.Length)
            if ($bytesRead -lt 0x40) { return 'inconnue' }
            $offset = [System.BitConverter]::ToInt32($buffer, 0x3C)
            if ($offset -lt 0 -or ($offset + 6) -gt $bytesRead) { return 'inconnue' }
            if ($buffer[$offset] -ne 0x50 -or $buffer[$offset + 1] -ne 0x45) { return 'inconnue' }
            $machine = [System.BitConverter]::ToUInt16($buffer, $offset + 4)
            switch ($machine) {
                0x014C { return 'x86' }
                0x8664 { return 'AMD64' }
                0xAA64 { return 'ARM64' }
                default { return ('machine-0x{0:X4}' -f $machine) }
            }
        } finally { $stream.Dispose() }
    } catch { return 'inconnue' }
}

function Resolve-PythonPath {
    param([string]$filePath)
    try { return [System.IO.Path]::GetFullPath($filePath) } catch { return $filePath }
}

function Test-PythonCandidate {
    param([string]$filePath, [string]$origin)
    try {
        $lines = @(& $filePath -B -c $probeScript 2>&1 | ForEach-Object { [string]$_ })
        $line = $lines | Where-Object { $_.StartsWith('__RESULTAT__') } | Select-Object -Last 1
        if (-not $line) {
            $diagnostics.Add(('Sonde sans résultat pour une origine ' + $origin + '.'))
            return $null
        }
        $probeData = $line.Substring('__RESULTAT__'.Length) | ConvertFrom-Json
        $pythonw = Join-Path (Split-Path -Parent $filePath) 'pythonw.exe'
        if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
            $diagnostics.Add(('pythonw.exe absent à côté d''un interpréteur détecté via ' + $origin + '.'))
            return $null
        }
        return [pscustomobject]@{
            CheminExecutable = Resolve-PythonPath $filePath
            CheminPythonw    = Resolve-PythonPath $pythonw
            Origine          = $origin
            Version          = [string]$probeData.version
            Bits             = [int]$probeData.bits
            Machine          = Read-PEArchitecture $filePath
            Pythonw          = $true
            Tkinter          = [bool]$probeData.tkinter
            TclTk            = [string]$probeData.tcltk
            Pip              = [bool]$probeData.pip
            Venv             = [bool]$probeData.venv
            Score            = 0
        }
    } catch {
        $diagnostics.Add(('Sonde impossible pour une origine ' + $origin + '.'))
        return $null
    }
}

function Add-PythonCandidate {
    param([string]$filePath, [string]$origin, [switch]$Local)
    if (-not $filePath) { return }
    $fullPath = Resolve-PythonPath $filePath
    if ($fullPath -match '\\WindowsApps\\') { return }
    if (-not (Test-Path -LiteralPath $fullPath -PathType Leaf)) { return }
    $key = $fullPath.ToLowerInvariant()
    if (-not $seen.Add($key)) { return }
    $probe = Test-PythonCandidate -filePath $fullPath -origin $origin
    if ($null -ne $probe) {
        $probe | Add-Member -NotePropertyName Local -NotePropertyValue ([bool]$Local)
        $candidates.Add($probe)
    }
}

# Try the bundled Python, if present.
Add-PythonCandidate -filePath (Join-Path $appRoot 'python\python.exe') -origin 'python intégré' -Local

if (-not $skipHostPython) {
    # Read the registry without modifying it.
    foreach ($hive in @('HKCU', 'HKLM')) {
        $key = $hive + ':\Software\Python\PythonCore\3.12\InstallPath'
        try {
            if (Test-Path -LiteralPath $key) {
                $properties = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
                $values = @()
                if ($properties) {
                    $values += $properties.'(default)'
                    $values += $properties.ExecutablePath
                }
                foreach ($value in $values) {
                    if (-not $value) { continue }
                    $messageText = [string]$value
                    if ($messageText -match 'python\.exe$') {
                        Add-PythonCandidate -filePath $messageText -origin ('registre ' + $hive)
                    } elseif (Test-Path -LiteralPath (Join-Path $messageText 'python.exe') -PathType Leaf) {
                        Add-PythonCandidate -filePath (Join-Path $messageText 'python.exe') -origin ('registre ' + $hive)
                    }
                }
            }
        } catch {
            $diagnostics.Add(('Lecture du registre ' + $hive + ' indisponible.'))
        }
    }

    # Read the py.exe launcher output.
    $pyExe = $null
    try {
        $launcherCommand = Get-Command py.exe -ErrorAction SilentlyContinue
        if ($launcherCommand) { $pyExe = $launcherCommand.Source }
    } catch { }
    if (-not $pyExe -and $env:WINDIR) {
        $possibleLauncher = Join-Path $env:WINDIR 'py.exe'
        if (Test-Path -LiteralPath $possibleLauncher -PathType Leaf) { $pyExe = $possibleLauncher }
    }
    if ($pyExe) {
        try {
            $launcherLines = @(& $pyExe -0p 2>&1 | ForEach-Object { [string]$_ })
            foreach ($line in $launcherLines) {
                if ($line -match '(?i)([A-Za-z]:\\[^\r\n]*?python\.exe)') {
                    Add-PythonCandidate -filePath $Matches[1] -origin 'lanceur py.exe'
                }
            }
        } catch { $diagnostics.Add('Interrogation du lanceur py.exe indisponible.') }
    }

    # Discover interpreters on PATH without modifying them.
    try {
        foreach ($found in @(Get-Command python.exe -All -ErrorAction SilentlyContinue)) {
            Add-PythonCandidate -filePath $found.Source -origin 'PATH'
        }
        foreach ($directory in ($env:PATH -split ';')) {
            if (-not $directory) { continue }
            $filePath = Join-Path $directory 'python.exe'
            if (Test-Path -LiteralPath $filePath -PathType Leaf) {
                Add-PythonCandidate -filePath $filePath -origin 'PATH'
            }
        }
    } catch { $diagnostics.Add('Exploration du PATH indisponible.') }
} else {
    $diagnostics.Add('Hôtes ignorés par le marqueur expérimental local.')
}

$eligible = @()
foreach ($c in $candidates) {
    $is312 = ($c.Version -match '^3\.12\.[0-9]+$')
    if (-not $is312 -or $c.Bits -ne 64 -or $c.Machine -ne 'AMD64' -or
        -not $c.Tkinter -or -not $c.Pip -or
        [string]::IsNullOrWhiteSpace($c.TclTk)) {
        $c.Score = -1
        continue
    }
    $c.Score = 10
    if ($c.Version -eq $referenceVersion) { $c.Score += 100 }
    if ($c.Local) { $c.Score += 200 }
    $eligible += $c
}

$chosen = $null
if ($eligible.Count -gt 0) {
    $chosen = $eligible | Sort-Object -Property Score -Descending | Select-Object -First 1
}

$statusDetail = [ordered]@{
    date                 = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    version_attendue     = $referenceVersion
    version_reference    = ($null -ne $chosen -and $chosen.Version -eq $referenceVersion)
    hotes_ignores        = [bool]$skipHostPython
    retenu               = if ($chosen) { [ordered]@{
        version      = $chosen.Version
        architecture = '64 bits'
        machine_pe   = $chosen.Machine
        tcl_tk       = $chosen.TclTk
        pip          = $chosen.Pip
        origine      = $chosen.Origine
        identifiant  = '<hote>'
    } } else { $null }
    candidats            = @($candidates | ForEach-Object { [ordered]@{
        version      = $_.Version
        architecture = ($_.Bits.ToString() + ' bits')
        machine_pe   = $_.Machine
        tkinter      = $_.Tkinter
        tcl_tk       = $_.TclTk
        pip          = $_.Pip
        venv         = $_.Venv
        origine      = $_.Origine
        retenu       = ($null -ne $chosen -and $_.CheminPythonw -eq $chosen.CheminPythonw)
    } })
    tatonnements         = @($diagnostics)
    donnees_personnelles = $false
}

$jsonPath = $outputFile + '.json'
[System.IO.File]::WriteAllText($jsonPath, ($statusDetail | ConvertTo-Json -Depth 8), $utf8NoBom)
$contents = if ($chosen) { $chosen.CheminPythonw } else { '' }
[System.IO.File]::WriteAllText($outputFile, $contents + [Environment]::NewLine, $utf8NoBom)
exit 0
