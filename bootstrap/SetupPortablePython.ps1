<#
    Minimal setup when no compatible host Python is available.

    Download one of the pinned portable Python distributions in
    PYTHON_DISTRIBUTIONS.json, verify its size and SHA-256,
    extract it locally, and return control to the VBScript launcher.
    No installer or administrator permissions are required.
    The registry, PATH and existing installations are not changed.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$appRoot,
    [switch]$Auto
)

$ErrorActionPreference = 'Continue'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$bootstrapDir = Join-Path $appRoot 'bootstrap'
$cacheDir = Join-Path $bootstrapDir 'cache'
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
$tempDir = Join-Path $bootstrapDir 'temp'
$manifestPath = Join-Path $bootstrapDir 'manifests\PYTHON_DISTRIBUTIONS.json'
$hostFile = Get-CompatibleFile $stateDir 'host_python.txt' 'python_hote.txt'
$journalPath = Get-CompatibleFile $stateDir 'setup.log' 'journal.txt'
$script:cancelRequested = $false
$script:logLines = New-Object System.Collections.Generic.List[string]

foreach ($directory in @($cacheDir, $stateDir, $tempDir)) {
    if (-not (Test-Path -LiteralPath $directory)) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }
}

# Translations are available even without Python.
$locales = Join-Path $appRoot 'src\locales\windows'
$languagePreference = Get-CompatibleFile $stateDir 'interface_language.txt' 'langue_interface.txt'
$uiLanguage = 'auto'
try {
    if (Test-Path -LiteralPath $languagePreference -PathType Leaf) {
        $uiLanguage = (Get-Content -LiteralPath $languagePreference -Raw -Encoding UTF8).Trim().ToLowerInvariant()
    }
} catch { $uiLanguage = 'auto' }
if ($uiLanguage -eq 'auto' -or $uiLanguage -notmatch '^[a-z]{2}$' -or
    -not (Test-Path -LiteralPath (Join-Path $locales ($uiLanguage + '.json')) -PathType Leaf)) {
    $uiLanguage = (Get-UICulture).TwoLetterISOLanguageName.ToLowerInvariant()
}
$script:uiLanguage = $uiLanguage
function Read-Catalog([string]$Code) {
    try {
        $filePath = Join-Path $locales ($Code + '.json')
        if (Test-Path -LiteralPath $filePath -PathType Leaf) {
            return (Get-Content -LiteralPath $filePath -Raw -Encoding UTF8 | ConvertFrom-Json)
        }
    } catch { }
    return $null
}
$script:englishCatalog = Read-Catalog 'en'
$script:activeCatalog = Read-Catalog $uiLanguage
function Translate-Message([string]$messageId, [object[]]$values = @()) {
    $result = $messageId
    foreach ($catalog in @($script:activeCatalog, $script:englishCatalog)) {
        if ($null -ne $catalog) {
            $property = $catalog.PSObject.Properties[$messageId]
            if ($null -ne $property -and $property.Value -is [string]) {
                $result = $property.Value
                break
            }
        }
    }
    for ($i = 0; $i -lt $values.Count; $i++) {
        $result = $result.Replace(('{' + $i + '}'), [string]$values[$i])
    }
    return $result
}

function Write-Log {
    param([string]$messageText)
    $line = (Get-Date).ToString('HH:mm:ss') + ' | ' + $messageText
    $script:logLines.Add($line)
}

function Save-Log {
    [System.IO.File]::AppendAllText($journalPath,
        ($script:logLines -join [Environment]::NewLine) + [Environment]::NewLine,
        $utf8NoBom)
}

function Sanitize-Message {
    param([string]$messageText)
    if (-not $messageText) { return $messageText }
    $result = $messageText.Replace($appRoot, '<application>')
    if ($env:USERPROFILE) { $result = $result.Replace($env:USERPROFILE, '<hote>') }
    return $result
}

function Get-FileSha256 {
    param([string]$filePath)
    $stream = [System.IO.File]::OpenRead($filePath)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([System.BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-', '').ToLowerInvariant()
    } finally {
        $stream.Dispose()
        $sha.Dispose()
    }
}

function Update-ProgressDisplay {
    param([string]$messageText, [int]$percentage)
    $statusLabel.Text = $messageText
    $progression.Value = [Math]::Max(0, [Math]::Min(100, $percentage))
    $form.Refresh()
    [System.Windows.Forms.Application]::DoEvents()
}

# ---------------------------------------------------------------------------
# Show this setup window only when no compatible Python was found.
# ---------------------------------------------------------------------------
$form = New-Object System.Windows.Forms.Form
$form.Text = (Translate-Message 'setup.audio_synchronization_standalone_setup')
# Use ClientSize because Size includes the title bar and borders,
# which can clip the buttons at the bottom.
$form.ClientSize = New-Object System.Drawing.Size(660, 350)
$form.MinimumSize = New-Object System.Drawing.Size(676, 389)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.BackColor = [System.Drawing.Color]::FromArgb(243, 245, 248)
$form.Font = New-Object System.Drawing.Font('Segoe UI', 10)

$header = New-Object System.Windows.Forms.Panel
$header.Dock = 'Top'
$header.Height = 74
$header.BackColor = [System.Drawing.Color]::FromArgb(237, 243, 250)
$form.Controls.Add($header)

$heading = New-Object System.Windows.Forms.Label
$heading.Text = (Translate-Message 'setup.environment_setup')
$heading.Font = New-Object System.Drawing.Font('Segoe UI', 16, [System.Drawing.FontStyle]::Bold)
$heading.ForeColor = [System.Drawing.Color]::FromArgb(24, 34, 48)
$heading.Location = New-Object System.Drawing.Point(22, 12)
$heading.Size = New-Object System.Drawing.Size(610, 30)
$header.Controls.Add($heading)

$subtitle = New-Object System.Windows.Forms.Label
$subtitle.Text = (Translate-Message 'setup.standalone_mode_no_compatible_python_was_detected')
$subtitle.ForeColor = [System.Drawing.Color]::FromArgb(100, 116, 139)
$subtitle.Location = New-Object System.Drawing.Point(22, 45)
$subtitle.Size = New-Object System.Drawing.Size(610, 26)
$header.Controls.Add($subtitle)

$explanation = New-Object System.Windows.Forms.Label
$explanation.Text = (Translate-Message 'setup.a_verified_copy_of_python_3_12')
$explanation.Location = New-Object System.Drawing.Point(24, 92)
$explanation.Size = New-Object System.Drawing.Size(610, 40)
$form.Controls.Add($explanation)

$statusLabel = New-Object System.Windows.Forms.Label
$statusLabel.Text = (Translate-Message 'setup.current_component_none')
$statusLabel.Location = New-Object System.Drawing.Point(24, 140)
$statusLabel.Size = New-Object System.Drawing.Size(610, 22)
$form.Controls.Add($statusLabel)

$progression = New-Object System.Windows.Forms.ProgressBar
$progression.Location = New-Object System.Drawing.Point(24, 170)
$progression.Size = New-Object System.Drawing.Size(610, 20)
$progression.Style = 'Continuous'
$form.Controls.Add($progression)

$statusDetail = New-Object System.Windows.Forms.Label
$statusDetail.Text = (Translate-Message 'setup.downloaded_0_0_bytes')
$statusDetail.ForeColor = [System.Drawing.Color]::FromArgb(100, 116, 139)
$statusDetail.Location = New-Object System.Drawing.Point(24, 198)
$statusDetail.Size = New-Object System.Drawing.Size(610, 22)
$form.Controls.Add($statusDetail)

$errorLabel = New-Object System.Windows.Forms.TextBox
$errorLabel.Multiline = $true
$errorLabel.ReadOnly = $true
$errorLabel.ScrollBars = 'Vertical'
$errorLabel.Location = New-Object System.Drawing.Point(24, 228)
$errorLabel.Size = New-Object System.Drawing.Size(610, 48)
$errorLabel.BackColor = [System.Drawing.Color]::FromArgb(250, 251, 253)
$errorLabel.ForeColor = [System.Drawing.Color]::FromArgb(51, 65, 85)
$errorLabel.Text = ''
$form.Controls.Add($errorLabel)

$startButton = New-Object System.Windows.Forms.Button
$startButton.Text = (Translate-Message 'setup.configure')
$startButton.Location = New-Object System.Drawing.Point(414, 306)
$startButton.Size = New-Object System.Drawing.Size(110, 30)
$startButton.BackColor = [System.Drawing.Color]::FromArgb(37, 99, 235)
$startButton.ForeColor = [System.Drawing.Color]::White
$startButton.FlatStyle = 'Flat'
$form.Controls.Add($startButton)

$cancelButton = New-Object System.Windows.Forms.Button
$cancelButton.Text = (Translate-Message 'setup.cancel')
$cancelButton.Location = New-Object System.Drawing.Point(534, 306)
$cancelButton.Size = New-Object System.Drawing.Size(100, 30)
$cancelButton.BackColor = [System.Drawing.Color]::FromArgb(238, 242, 247)
$cancelButton.ForeColor = [System.Drawing.Color]::FromArgb(24, 34, 48)
$cancelButton.FlatStyle = 'Flat'
$form.Controls.Add($cancelButton)

$cancelButton.add_Click({
    if ($startButton.Enabled) {
        $script:exitCode = 3
        $script:complete = $true
        $form.Close()
        return
    }
    $script:cancelRequested = $true
    $statusLabel.Text = (Translate-Message 'setup.canceling')
    $form.Refresh()
})

$form.add_FormClosing({
    param($sender, $eventArgs)
    if (-not $script:complete) {
        if ($startButton.Enabled) {
            $script:exitCode = 3
            $script:complete = $true
        } else {
            $eventArgs.Cancel = $true
            $script:cancelRequested = $true
        }
    }
})
$script:complete = $false

if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
    [System.Windows.Forms.MessageBox]::Show(
        (Translate-Message 'setup.python_distribution_manifest_not_found_bootstrap_manifestes'),
        (Translate-Message 'setup.audio_synchronization_startup'), 'OK', 'Error') | Out-Null
    exit 4
}

$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
# Accept both manifest schemas before Python is available.
$distributionAliases = @{
    statut_verification = 'verification_status'
    taille_telechargement = 'download_size'
    priorite = 'priority'
    nom = 'name'
    methode_extraction = 'extraction_method'
    dossier_racine_archive = 'archive_root_directory'
    fichiers_requis = 'required_files'
}
foreach ($entry in $manifest.distributions) {
    foreach ($legacyName in $distributionAliases.Keys) {
        $englishName = $distributionAliases[$legacyName]
        $englishProperty = $entry.PSObject.Properties[$englishName]
        $legacyProperty = $entry.PSObject.Properties[$legacyName]
        if ($null -ne $englishProperty) {
            if ($null -ne $legacyProperty) {
                $oldValue = ConvertTo-Json -InputObject $legacyProperty.Value -Compress -Depth 10
                $newValue = ConvertTo-Json -InputObject $englishProperty.Value -Compress -Depth 10
                if ($oldValue -cne $newValue) { throw "Conflicting manifest aliases: $legacyName" }
            } else {
                $entry | Add-Member -NotePropertyName $legacyName -NotePropertyValue $englishProperty.Value
            }
        }
    }
}
$availableDistributions = @($manifest.distributions | Where-Object {
    $_.statut_verification -eq 'validé' -and
    $_.sha256 -match '^[0-9a-fA-F]{64}$' -and
    [long]$_.taille_telechargement -gt 0 -and
    $_.url -match '^https://github\.com/'
} | Sort-Object -Property priorite)

if ($availableDistributions.Count -eq 0) {
    [System.Windows.Forms.MessageBox]::Show(
        (Translate-Message 'setup.no_verified_python_distribution_download_refused'),
        (Translate-Message 'setup.audio_synchronization_startup'), 'OK', 'Error') | Out-Null
    exit 4
}

$script:exitCode = 4

$startButton.add_Click({
    $script:exitCode = 4
    $startButton.Enabled = $false
    Write-Log 'Aucun Python hôte détecté : amorçage autonome demandé.'
    Write-Log ('Mode affiché : autonome ( disposition initiale : ' + $availableDistributions.Count + ' sources validées ).')

    foreach ($distribution in $availableDistributions) {
        if ($script:cancelRequested) { $script:exitCode = 3; break }

        $fileName = [System.IO.Path]::GetFileName([System.Uri]$distribution.url).Replace('%2B', '+')
        $targetPath = Join-Path $cacheDir $fileName
        $partialPath = $targetPath + '.part'
        $expectedBytes = [long]$distribution.taille_telechargement
        $expectedSha = [string]$distribution.sha256
        $downloaded = $true

        if (Test-Path -LiteralPath $targetPath -PathType Leaf) {
            $entry = Get-Item -LiteralPath $targetPath
            if ($entry.Length -eq $expectedBytes -and (Get-FileSha256 $targetPath) -eq $expectedSha) {
                $downloaded = $false
                Update-ProgressDisplay (Translate-Message 'setup.component_available_in_cache_0' @($fileName)) 100
                Write-Log ('Cache réutilisé : ' + $fileName + '.')
            }
        }

        if ($downloaded) {
            $startTime = 0L
            if (Test-Path -LiteralPath $partialPath -PathType Leaf) {
                $startTime = (Get-Item -LiteralPath $partialPath).Length
                if ($startTime -ge $expectedBytes) {
                    Remove-Item -LiteralPath $partialPath -Force -ErrorAction SilentlyContinue
                    $startTime = 0
                }
            }

            Update-ProgressDisplay (Translate-Message 'setup.downloading_0' @($distribution.nom)) 0
            try {
                [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12
                $request = [System.Net.HttpWebRequest]::Create([string]$distribution.url)
                $request.Timeout = 120000
                $request.ReadWriteTimeout = 120000
                $request.UserAgent = 'SynchronisationAudio-Amorcage/3.12.9'
                if ($startTime -gt 0) { $request.AddRange($startTime) }

                $response = $request.GetResponse()
                $stream = $response.GetResponseStream()
                $mode = [System.IO.FileMode]::Create
                if ($startTime -gt 0 -and [int]$response.StatusCode -eq 206) {
                    $mode = [System.IO.FileMode]::Append
                } else {
                    $startTime = 0
                }
                $outputFile = New-Object System.IO.FileStream($partialPath, $mode, [System.IO.FileAccess]::Write)
                $buffer = New-Object byte[] 65536
                $total = $startTime
                $timer = [System.Diagnostics.Stopwatch]::StartNew()
                $lastSecond = 0.0
                $lastByteCount = $total
                $speed = ''

                try {
                    while ($true) {
                        if ($script:cancelRequested) { throw 'ANNULATION' }
                        $bytesRead = $stream.Read($buffer, 0, $buffer.Length)
                        if ($bytesRead -le 0) { break }
                        $outputFile.Write($buffer, 0, $bytesRead)
                        $total += $bytesRead
                        $elapsedSeconds = $timer.Elapsed.TotalSeconds
                        if ($elapsedSeconds -ge 1.0 -and $elapsedSeconds -gt $lastSecond) {
                            $delta = $elapsedSeconds - $lastSecond
                            if ($delta -gt 0) {
                                $speed = ' — ' + [int](($total - $lastByteCount) / $delta) + ' octets/s'
                            }
                            $lastSecond = $elapsedSeconds
                            $lastByteCount = $total
                        }
                        $percent = [int][Math]::Floor(100.0 * $total / $expectedBytes)
                        $statusLabel.Text = (Translate-Message 'setup.downloading_0' @($distribution.nom))
                        $statusDetail.Text = (Translate-Message 'setup.data_0_1_bytes_2' @($total, $expectedBytes, $speed))
                        $progression.Value = [Math]::Max(0, [Math]::Min(100, $percent))
                        $form.Refresh()
                        [System.Windows.Forms.Application]::DoEvents()
                    }
                } finally {
                    $outputFile.Dispose()
                    $stream.Dispose()
                    $response.Close()
                }

                if ($script:cancelRequested) { $script:exitCode = 3; break }

                $actualSize = (Get-Item -LiteralPath $partialPath).Length
                $hash = Get-FileSha256 $partialPath
                if ($actualSize -ne $expectedBytes -or $hash -ne $expectedSha) {
                    Remove-Item -LiteralPath $partialPath -Force -ErrorAction SilentlyContinue
                    $errorLabel.Text = (Translate-Message 'setup.integrity_check_failed_for_0_incorrect_size' @($fileName))
                    Write-Log ('Intégrité refusée pour ' + $fileName + ' ; fichier supprimé.')
                    continue
                }
                Move-Item -LiteralPath $partialPath -Destination $targetPath -Force
                Write-Log ('Téléchargement vérifié : ' + $fileName + ' (' + $expectedBytes + ' octets).')
            } catch {
                if ($_.Exception.Message -eq 'ANNULATION') {
                    $script:exitCode = 3
                    break
                }
                $errorLabel.Text = Sanitize-Message (Translate-Message 'setup.download_failed_for_0_1' @($fileName, $_.Exception.Message))
                Write-Log ('Échec du téléchargement de ' + $fileName + '.')
                continue
            }
        }

        # Extract locally without elevation or an installer.
        Update-ProgressDisplay (Translate-Message 'setup.local_preparation_0' @($distribution.nom)) 100
        $extractDir = Join-Path $tempDir ('python-' + $distribution.id)
        if (Test-Path -LiteralPath $extractDir) {
            Remove-Item -LiteralPath $extractDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        New-Item -ItemType Directory -Path $extractDir -Force | Out-Null

        try {
            if ($distribution.methode_extraction -eq 'tar.gz') {
                $tarOutput = & tar.exe -xzf $targetPath -C $extractDir 2>&1
                if ($LASTEXITCODE -ne 0) { throw ('tar.exe a renvoyé ' + $LASTEXITCODE + ' : ' + ($tarOutput -join ' | ')) }
            } else {
                Expand-Archive -LiteralPath $targetPath -DestinationPath $extractDir -Force -ErrorAction Stop
            }
        } catch {
            $errorLabel.Text = Sanitize-Message (Translate-Message 'setup.extraction_failed_for_0_1' @($fileName, $_.Exception.Message))
            Write-Log ('Échec de l''extraction de ' + $fileName + '.')
            continue
        }

        $pythonSource = Join-Path $extractDir $distribution.dossier_racine_archive
        $pythonDest = Join-Path $appRoot 'python'
        if (-not (Test-Path -LiteralPath (Join-Path $pythonSource 'pythonw.exe') -PathType Leaf)) {
            $errorLabel.Text = (Translate-Message 'setup.archive_verified_but_pythonw_exe_was_not')
            Write-Log ('Archive incompatible : pythonw.exe introuvable.')
            continue
        }

        $missingFiles = @()
        foreach ($relativePath in $distribution.fichiers_requis) {
            if (-not (Test-Path -LiteralPath (Join-Path $pythonSource $relativePath))) { $missingFiles += $relativePath }
        }
        if ($missingFiles.Count -gt 0) {
            $errorLabel.Text = (Translate-Message 'setup.missing_native_libraries_0' @(($missingFiles -join ', ')))
            Write-Log ('Distribution incomplète : ' + ($missingFiles -join ', '))
            continue
        }

        if (Test-Path -LiteralPath $pythonDest) {
            $oldPath = Join-Path $tempDir ('python-precedent-' + (Get-Date).ToString('yyyyMMddHHmmss'))
            Move-Item -LiteralPath $pythonDest -Destination $oldPath -Force
            Write-Log 'Ancien dossier Python expérimental déplacé dans bootstrap\temp.'
        }
        Move-Item -LiteralPath $pythonSource -Destination $pythonDest -Force

        $versionCode = @'
import platform, struct, sys
print(platform.python_version() + '|' + str(struct.calcsize('P') * 8))
'@
        $version = @(& (Join-Path $pythonDest 'python.exe') -B -c $versionCode 2>&1 | ForEach-Object { [string]$_ }) -join ''
        if ($version -notlike '3.12.9|64*') {
            $errorLabel.Text = (Translate-Message 'setup.extracted_python_is_incompatible_0' @($version))
            Write-Log ('Python extrait non conforme : ' + $version)
            continue
        }

        [System.IO.File]::WriteAllText($hostFile,
            (Join-Path $pythonDest 'pythonw.exe') + [Environment]::NewLine, $utf8NoBom)
        Write-Log ('Python portable prêt : version 3.12.9, 64 bits, Tkinter et pip vérifiés dans le manifeste.')
        $script:exitCode = 0
        break
    }
    $script:complete = $true
    $form.Close()
})

if ($Auto) {
    $form.add_Shown({
        $script:trigger = New-Object System.Windows.Forms.Timer
        $script:trigger.Interval = 250
        $operation = { $script:trigger.Stop(); $startButton.PerformClick() }
        $script:trigger.add_Tick($operation)
        $script:trigger.Start()
    })
}

# WScript.Shell.Run(..., 0, ...) sets SW_HIDE on the first window.
# That would hide this form and block startup.
# Show it after the Windows message loop starts.
# The timer also restores the normal foreground handoff.
Add-Type -Namespace Amorcage -Name Fenetre -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
'@
$script:firstDisplay = New-Object System.Windows.Forms.Timer
$script:firstDisplay.Interval = 100
$script:firstDisplay.add_Tick({
    $script:firstDisplay.Stop()
    [void][Amorcage.Fenetre]::ShowWindow($form.Handle, 5)
    [void][Amorcage.Fenetre]::SetForegroundWindow($form.Handle)
})
$script:firstDisplay.Start()

$form.ShowDialog() | Out-Null
Save-Log
exit $script:exitCode
