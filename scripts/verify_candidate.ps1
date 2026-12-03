param(
    [Parameter(Mandatory=$true)][string]$Candidate,
    [ValidateRange(1, 50)][int]$Repeats = 6
)
$ErrorActionPreference = "Stop"
$Candidate = (Resolve-Path -LiteralPath $Candidate).Path
$meta = Get-Content -LiteralPath (Join-Path $Candidate "build.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$bundle = Join-Path $Candidate "BibliotecaTcc"
$exe = Join-Path $bundle "BibliotecaTcc.exe"
$proof = Join-Path $Candidate ("evidencias-" + (Get-Date).ToUniversalTime().ToString("yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Path $proof -ErrorAction Stop | Out-Null
$started = Get-Date

# Confere a pasta que executa e cada entrada do ZIP que seria entregue.
$zip = Join-Path $Candidate ($meta.id + ".zip")
$expectedZip = ((Get-Content -LiteralPath (Join-Path $Candidate "PACOTE.sha256") -Raw) -split "  ", 2)[0]
if ((Get-FileHash -LiteralPath $zip).Hash -ne $expectedZip) { throw "Hash do ZIP divergente." }
$hashes = @{}
foreach ($line in Get-Content -LiteralPath (Join-Path $Candidate "MANIFEST.sha256") -Encoding UTF8) {
    $expected, $relative = $line -split "  ", 2
    $path = [IO.Path]::GetFullPath((Join-Path $Candidate $relative))
    if (!$path.StartsWith($bundle + "\", [StringComparison]::OrdinalIgnoreCase) -or
        (Get-FileHash -LiteralPath $path).Hash -ne $expected) { throw "Arquivo da candidata divergente." }
    $hashes[$relative.Replace("\", "/")] = $expected
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::OpenRead($zip)
try {
    $entries = @($archive.Entries | Where-Object { $_.Name })
    if ($entries.Count -ne $hashes.Count) { throw "O ZIP tem entradas fora do manifesto." }
    $seen = @{}
    foreach ($entry in $entries) {
        if ($seen.ContainsKey($entry.FullName) -or !$hashes.ContainsKey($entry.FullName)) { throw "Entrada ZIP inesperada." }
        $seen[$entry.FullName] = $true
        $stream = $entry.Open()
        try { $digest = (Get-FileHash -InputStream $stream).Hash } finally { $stream.Dispose() }
        if ($digest -ne $hashes[$entry.FullName]) { throw "Arquivo no ZIP divergente." }
    }
} finally { $archive.Dispose() }

$previous = @{}
foreach ($key in "TMP", "TEMP", "LOCALAPPDATA", "QT_QPA_PLATFORM", "TCC_LIBRARY_ROOT", "TCC_STORAGE_PATH") {
    $previous[$key] = [Environment]::GetEnvironmentVariable($key, "Process")
}
$results = @()
$events = @()
$eventStatus = "consultado"
$failure = $null
try {
    $env:TMP = $proof
    $env:TEMP = $proof
    $env:LOCALAPPDATA = $proof
    Remove-Item Env:TCC_LIBRARY_ROOT,Env:TCC_STORAGE_PATH -ErrorAction SilentlyContinue

    function Invoke-Smoke {
        param([string]$Flag, [string]$Name, [string]$Platform, [int]$Minimum)
        $env:QT_QPA_PLATFORM = $Platform
        $file = Join-Path $proof ($Name + ".json")
        $proc = Start-Process -FilePath $exe -ArgumentList @($Flag, ('"{0}"' -f $file)) -WorkingDirectory $proof -PassThru -WindowStyle Hidden
        try {
            if (!$proc.WaitForExit(150000)) {
                Stop-Process -Id $proc.Id -ErrorAction SilentlyContinue
                $code = "timeout"
            } else { $code = $proc.ExitCode }
        } finally { $proc.Dispose() }
        $data = if (Test-Path -LiteralPath $file) { Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json }
        $last = if ($data.checks) { [string]$data.checks[-1] }
        $fault = Get-Item -LiteralPath ([IO.Path]::ChangeExtension($file, ".fault.txt")) -ErrorAction SilentlyContinue
        $pass = $code -eq 0 -and $data.ok -and $data.frozen -and $data.checks.Count -ge $Minimum -and
            ($Flag -eq "--self-test" -or $data.build -eq $meta.id) -and
            (!$fault -or $fault.Length -eq 0)
        [pscustomobject]@{ teste=$Name; plugin=$Platform; codigo=$code; ok=[bool]$pass;
            verificacoes=$data.checks.Count; ultimo_fluxo=$last; bytes_falha=$fault.Length }
    }

    $results += Invoke-Smoke -Flag "--self-test" -Name "self-test" -Platform "offscreen" -Minimum 6
    $results += Invoke-Smoke -Flag "--qa-smoke" -Name "offscreen" -Platform "offscreen" -Minimum 15
    for ($i=1; $i -le $Repeats; $i++) {
        $results += Invoke-Smoke -Flag "--qa-smoke" -Name "qwindows-$i" -Platform "windows" -Minimum 15
        if (!$results[-1].ok) { break }
    }
} catch {
    $failure = $_.Exception.GetType().Name
} finally {
    foreach ($key in $previous.Keys) { [Environment]::SetEnvironmentVariable($key, $previous[$key], "Process") }
    try {
        foreach ($item in Get-WinEvent -FilterHashtable @{LogName="Application";ProviderName="Application Error";Id=1000;StartTime=$started} -ErrorAction Stop) {
            $xml = [xml]$item.ToXml()
            $fields = @{}
            foreach ($field in $xml.Event.EventData.Data) { $fields[$field.Name] = $field.'#text' }
            if ($fields.AppPath -eq $exe) {
                $events += [pscustomobject]@{ UTC=$item.TimeCreated.ToUniversalTime().ToString("o");
                    modulo=[IO.Path]::GetFileName($fields.ModuleName); excecao=$fields.ExceptionCode }
            }
        }
    } catch {
        if ($_.FullyQualifiedErrorId -notlike "NoMatchingEventsFound*") { $eventStatus = "indisponível" }
    }
    [pscustomobject]@{ build=$meta.id; pacote_sha256=$expectedZip; exe_sha256=$hashes["BibliotecaTcc/BibliotecaTcc.exe"];
        execucoes=$results; eventos=$events; consulta_eventos=$eventStatus; interrupcao=$failure } |
        ConvertTo-Json -Depth 7 | Set-Content -LiteralPath (Join-Path $proof "stress.json") -Encoding UTF8
}
if ($failure -or $results.Count -ne ($Repeats + 2) -or @($results | Where-Object { !$_.ok }).Count -or $events.Count) {
    throw "A candidata falhou em verificação ou smoke. Consulte stress.json."
}
Write-Output (Join-Path $proof "stress.json")
