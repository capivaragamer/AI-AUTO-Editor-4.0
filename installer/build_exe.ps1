<#
 Gera o AI AUTO EDITOR para Windows: dist\AIAutoEditor\AIAutoEditor.exe e ZIP portátil.
 Uso: .\installer\build_exe.ps1 [-SkipTests] [-NoInstaller] [-SkipGpuDeps]
 Requisitos: Windows 10/11 x64, Python 3.12 x64 + py launcher, internet na primeira compilação.
#>
param(
    [switch]$SkipTests,
    [switch]$NoInstaller,
    [switch]$SkipGpuDeps,
    [string]$PythonVersion = "3.12"
)
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root
$versionMatch = Select-String -Path "app\version.py" -Pattern '__version__ = "(.+)"'
if (-not $versionMatch) { throw "Não consegui identificar a versão em app\version.py." }
$version = $versionMatch.Matches[0].Groups[1].Value
Write-Host "== AI AUTO EDITOR $version ==" -ForegroundColor Cyan

# 1) Python e ambiente virtual
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "Python Launcher (py) não encontrado. Reinstale Python 3.12 x64 marcando 'Add python.exe to PATH' e 'py launcher'."
}
& py "-$PythonVersion" --version
if ($LASTEXITCODE -ne 0) { throw "Python $PythonVersion não encontrado. Instale a versão 64 bits." }
if (-not (Test-Path ".venv-build\Scripts\python.exe")) {
    & py "-$PythonVersion" -m venv .venv-build
    if ($LASTEXITCODE -ne 0) { throw "Não foi possível criar .venv-build." }
}
$vpy = Join-Path $root ".venv-build\Scripts\python.exe"
if (-not (Test-Path $vpy)) { throw "O ambiente .venv-build não foi criado corretamente." }
$venvInfo = & $vpy -c "import struct,sys; print(f'{sys.version_info.major}.{sys.version_info.minor}|{struct.calcsize(chr(80))*8}')"
if ($LASTEXITCODE -ne 0 -or $venvInfo.Trim() -ne "$PythonVersion|64") {
    throw ".venv-build não usa Python $PythonVersion de 64 bits. Apague somente a pasta .venv-build e execute novamente."
}
& $vpy -m pip install --upgrade pip wheel
if ($LASTEXITCODE -ne 0) { throw "Falha ao atualizar pip/wheel." }
Write-Host "Instalando dependências de execução e build..." -ForegroundColor Cyan
& $vpy -m pip install -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar requirements-dev.txt." }

if (-not $SkipGpuDeps) {
    Write-Host "Instalando bibliotecas CUDA opcionais do Faster-Whisper..." -ForegroundColor Cyan
    & $vpy -m pip install -r requirements-gpu.txt
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Bibliotecas CUDA do Whisper não instaladas. A transcrição usará CPU se cuBLAS/cuDNN não estiverem disponíveis."
    }
} else {
    Write-Host "Dependências CUDA opcionais ignoradas (build de validação/CPU)." -ForegroundColor Yellow
}

# O pacote avançado só é incluído se o ambiente foi preparado por INSTALAR_IA_GPU.bat.
$advancedAI = & $vpy -c "import importlib.util as u; print('SIM' if all(u.find_spec(x) for x in ('torch','torchaudio','silero_vad','ultralytics')) else 'NAO')"
if ($LASTEXITCODE -ne 0) { throw "Falha ao verificar os módulos opcionais de IA." }
if ($advancedAI.Trim() -eq "SIM") {
    Write-Host "IA avançada detectada: PyTorch, Torchaudio, Silero e Ultralytics serão empacotados." -ForegroundColor Green
} else {
    Write-Warning "IA avançada não detectada. Para incluí-la, execute INSTALAR_IA_GPU.bat antes de gerar o executável."
}

# 2) FFmpeg e ffprobe. O checksum é obrigatório: não empacotar binário sem validar integridade.
$ffDir = Join-Path $root "installer\ffmpeg"
$ffExe = Join-Path $ffDir "ffmpeg.exe"
$probeExe = Join-Path $ffDir "ffprobe.exe"
if (-not (Test-Path $ffExe) -or -not (Test-Path $probeExe)) {
    New-Item -ItemType Directory -Force -Path $ffDir | Out-Null
    $zip = Join-Path $env:TEMP "ffmpeg-release-essentials.zip"
    $url = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    Write-Host "Baixando FFmpeg essentials..." -ForegroundColor Cyan
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip
    $checksumResponse = Invoke-WebRequest -UseBasicParsing -Uri "$url.sha256"
    $hashMatch = [regex]::Match([string]$checksumResponse.Content, '(?i)\b[0-9a-f]{64}\b')
    if (-not $hashMatch.Success) { throw "O servidor não forneceu um SHA-256 válido para o FFmpeg. Build interrompido por segurança." }
    $expected = $hashMatch.Value.ToLowerInvariant()
    $actual = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($expected -ne $actual) { throw "SHA-256 do FFmpeg não confere. Arquivo baixado foi rejeitado." }
    Write-Host "SHA-256 do FFmpeg verificado." -ForegroundColor Green

    $tmp = Join-Path $env:TEMP "aae_ffmpeg_extract"
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    Expand-Archive $zip -DestinationPath $tmp -Force
    $bin = Get-ChildItem $tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1
    if (-not $bin) { throw "O pacote baixado não contém ffmpeg.exe." }
    $sourceProbe = Join-Path $bin.DirectoryName "ffprobe.exe"
    if (-not (Test-Path $sourceProbe)) { throw "O pacote baixado não contém ffprobe.exe ao lado do FFmpeg." }
    Copy-Item $bin.FullName $ffExe -Force
    Copy-Item $sourceProbe $probeExe -Force
    foreach ($lic in (Get-ChildItem $tmp -Recurse -Include "LICENSE*","README*" | Select-Object -First 2)) {
        Copy-Item $lic.FullName $ffDir -Force
    }
}
if (-not (Test-Path $ffExe) -or -not (Test-Path $probeExe)) { throw "FFmpeg/ffprobe não estão disponíveis para o pacote." }
$env:PATH = "$ffDir;$env:PATH"
& $ffExe -version | Select-Object -First 1
if ($LASTEXITCODE -ne 0) { throw "FFmpeg não inicia." }
& $probeExe -version | Select-Object -First 1
if ($LASTEXITCODE -ne 0) { throw "ffprobe não inicia." }

# 3) Testes automatizados antes de empacotar.
if (-not $SkipTests) {
    Write-Host "Rodando testes automatizados..." -ForegroundColor Cyan
    & $vpy -m unittest discover -s tests -t . 2>&1 | Tee-Object -FilePath "build_tests.log" | Select-Object -Last 12
    if ($LASTEXITCODE -ne 0) { throw "Há testes falhando. Consulte build_tests.log; o executável não será gerado." }
}

# 4) PyInstaller
Write-Host "Gerando executável com PyInstaller..." -ForegroundColor Cyan
& $vpy -m PyInstaller installer\AIAutoEditor.spec --noconfirm --clean --distpath dist --workpath build
if ($LASTEXITCODE -ne 0) { throw "PyInstaller falhou." }
$app = Join-Path $root "dist\AIAutoEditor"
$exe = Join-Path $app "AIAutoEditor.exe"
if (-not (Test-Path $exe)) { throw "PyInstaller terminou sem gerar dist\AIAutoEditor\AIAutoEditor.exe." }
New-Item -ItemType Directory -Force -Path (Join-Path $app "ffmpeg") | Out-Null
Copy-Item (Join-Path $ffDir "*") (Join-Path $app "ffmpeg") -Recurse -Force

# 5) Verificação do executável empacotado. Qualquer falha interrompe o build.
Write-Host "Validando versão do executável..." -ForegroundColor Cyan
$versionRun = Start-Process -FilePath $exe -ArgumentList "--version" -PassThru -WindowStyle Hidden
if (-not $versionRun.WaitForExit(60000)) {
    Stop-Process -Id $versionRun.Id -Force -ErrorAction SilentlyContinue
    throw "O executável não respondeu a --version em 60 segundos."
}
if ($versionRun.ExitCode -ne 0) { throw "O executável não iniciou com --version (código $($versionRun.ExitCode))." }

Write-Host "Executando autoteste com PySide6 real dentro do pacote..." -ForegroundColor Cyan
$selftestLog = Join-Path $root "selftest-live.log"
Remove-Item $selftestLog -Force -ErrorAction SilentlyContinue
$previousSelftestLog = $env:AIAE_SELFTEST_LOG
$env:AIAE_SELFTEST_LOG = $selftestLog
try {
    $selftestRun = Start-Process -FilePath $exe -ArgumentList "--selftest" -PassThru -WindowStyle Hidden
    # Start-Process não encaminha stdout do processo filho ao Actions. Ler o log
    # incremental evita que a etapa pareça congelada e mostra exatamente o passo atual.
    # Watchdog interno de 15 min; o último passo fica preservado no log.
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $lastLoggedLine = 0
    while (-not $selftestRun.WaitForExit(10000)) {
        if (Test-Path $selftestLog) {
            $lines = @(Get-Content $selftestLog)
            while ($lastLoggedLine -lt $lines.Count) {
                Write-Host "[AUTOTESTE] $($lines[$lastLoggedLine])"
                $lastLoggedLine++
            }
        }
        if ($watch.Elapsed.TotalMinutes -ge 15) {
            Write-Warning "Autoteste excedeu 15 minutos. Últimas linhas do diagnóstico:"
            if (Test-Path $selftestLog) { Get-Content $selftestLog -Tail 60 | Write-Host }
            & taskkill.exe /PID $selftestRun.Id /T /F | Out-Null
            throw "TIMEOUT: autoteste excedeu 15 minutos. Consulte selftest-live.log para identificar a última etapa."
        }
    }
    if (Test-Path $selftestLog) {
        $lines = @(Get-Content $selftestLog)
        while ($lastLoggedLine -lt $lines.Count) {
            Write-Host "[AUTOTESTE] $($lines[$lastLoggedLine])"
            $lastLoggedLine++
        }
    }
    if ($selftestRun.ExitCode -ne 0) {
        if (Test-Path $selftestLog) { Get-Content $selftestLog -Tail 80 | Write-Host }
        throw "O autoteste do executável falhou (código $($selftestRun.ExitCode)). Consulte selftest-live.log; pacote não será publicado."
    }
}
finally {
    $env:AIAE_SELFTEST_LOG = $previousSelftestLog
}

# 6) ZIP portátil e, opcionalmente, instalador Inno Setup.
$zipOut = Join-Path $root "dist\AIAutoEditor-portatil-$version.zip"
if (Test-Path $zipOut) { Remove-Item $zipOut -Force }
Compress-Archive -Path $app -DestinationPath $zipOut -CompressionLevel Optimal
if (-not (Test-Path $zipOut) -or (Get-Item $zipOut).Length -lt 1MB) { throw "O ZIP portátil não foi gerado corretamente." }
Write-Host "Pacote portátil validado: $zipOut" -ForegroundColor Green

if (-not $NoInstaller) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($iscc) {
        & $iscc "/DAppVersion=$version" installer\installer.iss
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup falhou ao gerar o instalador." }
        Write-Host "Instalador gerado em dist\." -ForegroundColor Green
    } else {
        Write-Warning "Inno Setup 6 não encontrado: foi gerado somente o ZIP portátil."
    }
}
Write-Host "BUILD CONCLUÍDO: dist\AIAutoEditor\AIAutoEditor.exe" -ForegroundColor Green
