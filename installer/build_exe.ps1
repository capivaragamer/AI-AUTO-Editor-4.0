<#
 Gera o AI AUTO EDITOR para Windows: dist\AIAutoEditor\AIAutoEditor.exe (+ ZIP portátil e instalador opcional).
 Requisitos: Windows 10/11 64 bits, Python 3.12 64 bits com o launcher "py", internet na primeira execução.
#>
param([switch]$SkipTests, [switch]$NoInstaller, [string]$PythonVersion = "3.12")
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root

$versionMatch = Select-String -Path "app\version.py" -Pattern '__version__\s*=\s*"([^"]+)"'
if (-not $versionMatch -or -not $versionMatch.Matches.Count) { throw "Não consegui identificar a versão em app\version.py." }
$version = $versionMatch.Matches[0].Groups[1].Value
Write-Host "== AI AUTO EDITOR $version ==" -ForegroundColor Cyan

# 1) Python e ambiente virtual. Verifique explicitamente o código de saída de cada programa nativo.
& py "-$PythonVersion" --version
if ($LASTEXITCODE -ne 0) { throw "Python $PythonVersion não encontrado. Instale Python 3.12 (64 bits) e marque 'py launcher'." }

$vpy = Join-Path $root ".venv-build\Scripts\python.exe"
if (-not (Test-Path $vpy)) {
    & py "-$PythonVersion" -m venv .venv-build
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $vpy)) { throw "Não foi possível criar .venv-build." }
}
$venvVersion = & $vpy -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
if ($LASTEXITCODE -ne 0 -or $venvVersion.Trim() -ne $PythonVersion) {
    throw ".venv-build usa Python $($venvVersion.Trim()), mas foi solicitado $PythonVersion. Apague somente a pasta .venv-build e execute novamente."
}

& $vpy -m pip install --upgrade pip wheel
if ($LASTEXITCODE -ne 0) { throw "Falha ao atualizar pip/wheel." }
Write-Host "Instalando dependências..." -ForegroundColor Cyan
& $vpy -m pip install -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar requirements-dev.txt." }
& $vpy -m pip install -r requirements-gpu.txt
if ($LASTEXITCODE -ne 0) { Write-Warning "Bibliotecas CUDA do Whisper não foram instaladas. O aplicativo poderá usar a CPU para transcrição." }

# 2) FFmpeg. A verificação SHA-256 agora é obrigatória: nunca extrair um ZIP sem checksum válido.
$ffDir = Join-Path $root "installer\ffmpeg"
$ffmpegExe = Join-Path $ffDir "ffmpeg.exe"
$ffprobeExe = Join-Path $ffDir "ffprobe.exe"
if (-not (Test-Path $ffmpegExe) -or -not (Test-Path $ffprobeExe)) {
    New-Item -ItemType Directory -Force -Path $ffDir | Out-Null
    $zip = Join-Path $env:TEMP "ffmpeg-release-essentials.zip"
    $tmp = Join-Path $env:TEMP "aae_ffmpeg_extract"
    Write-Host "Baixando FFmpeg e checksum SHA-256..." -ForegroundColor Cyan
    Invoke-WebRequest -UseBasicParsing -Uri "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $zip
    $checksumResponse = Invoke-WebRequest -UseBasicParsing -Uri "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256"
    $checksumText = [string]$checksumResponse.Content
    if ($checksumText -notmatch '(?i)\b([0-9a-f]{64})\b') {
        Remove-Item $zip -Force -ErrorAction SilentlyContinue
        throw "O servidor não forneceu um SHA-256 válido para o FFmpeg. Download cancelado por segurança."
    }
    $expected = $Matches[1].ToLowerInvariant()
    $actual = (Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($expected -ne $actual) {
        Remove-Item $zip -Force -ErrorAction SilentlyContinue
        throw "SHA-256 do FFmpeg não confere. O ZIP foi descartado e nada foi extraído."
    }
    Write-Host "SHA-256 do FFmpeg verificado." -ForegroundColor Green

    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    $bin = Get-ChildItem $tmp -Recurse -Filter "ffmpeg.exe" | Select-Object -First 1
    if (-not $bin) { throw "O ZIP verificado não contém ffmpeg.exe." }
    $probe = Join-Path $bin.DirectoryName "ffprobe.exe"
    if (-not (Test-Path $probe)) { throw "O ZIP verificado não contém ffprobe.exe ao lado do FFmpeg." }
    Copy-Item $bin.FullName $ffmpegExe -Force
    Copy-Item $probe $ffprobeExe -Force
    foreach ($lic in (Get-ChildItem $tmp -Recurse -Include "LICENSE*","README*" | Select-Object -First 2)) {
        Copy-Item $lic.FullName $ffDir -Force
    }
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
if (-not (Test-Path $ffmpegExe) -or -not (Test-Path $ffprobeExe)) { throw "FFmpeg/FFprobe não estão presentes em installer\ffmpeg." }
& $ffmpegExe -hide_banner -version *> $null
if ($LASTEXITCODE -ne 0) { throw "ffmpeg.exe existe, mas não inicia corretamente." }
& $ffprobeExe -hide_banner -version *> $null
if ($LASTEXITCODE -ne 0) { throw "ffprobe.exe existe, mas não inicia corretamente." }

# 3) Testes automatizados: só continua se a suíte terminar com código zero.
if (-not $SkipTests) {
    Write-Host "Rodando os testes automatizados..." -ForegroundColor Cyan
    $env:PATH = "$ffDir;$env:PATH"
    $testLog = Join-Path $root "build_tests.log"
    & $vpy -m unittest discover -s tests -t . *> $testLog
    $testExit = $LASTEXITCODE
    Get-Content $testLog -Tail 12
    if ($testExit -ne 0) { throw "Há testes falhando (código $testExit). Veja build_tests.log. O executável não será gerado." }
}

# 4) Executável
Write-Host "Gerando o executável (PyInstaller)..." -ForegroundColor Cyan
& $vpy -m PyInstaller installer\AIAutoEditor.spec --noconfirm --distpath dist --workpath build
if ($LASTEXITCODE -ne 0) { throw "PyInstaller falhou (código $LASTEXITCODE)." }
$app = Join-Path $root "dist\AIAutoEditor"
if (-not (Test-Path (Join-Path $app "AIAutoEditor.exe"))) { throw "PyInstaller terminou sem criar AIAutoEditor.exe." }
New-Item -ItemType Directory -Force -Path (Join-Path $app "ffmpeg") | Out-Null
Copy-Item (Join-Path $ffDir "*") (Join-Path $app "ffmpeg") -Recurse -Force

# 5) Verificação do executável. Falha aqui impede ZIP/instalador.
$exe = Join-Path $app "AIAutoEditor.exe"
& $exe --version
if ($LASTEXITCODE -ne 0) { throw "O executável gerado não passou em --version." }
Write-Host "Autoteste do executável (Qt real)..." -ForegroundColor Cyan
$selftestLog = Join-Path $root "build_selftest.log"
& $exe --selftest *> $selftestLog
$selftestExit = $LASTEXITCODE
Get-Content $selftestLog -Tail 12
if ($selftestExit -ne 0) { throw "O autoteste do executável falhou (código $selftestExit). Veja build_selftest.log e o relatório do diagnóstico. O pacote final não será criado." }

# 6) Pacote portátil e instalador
$zipOut = Join-Path $root "dist\AIAutoEditor-portatil-$version.zip"
if (Test-Path $zipOut) { Remove-Item $zipOut -Force }
Compress-Archive -Path $app -DestinationPath $zipOut -Force
Write-Host "Portátil: $zipOut" -ForegroundColor Green
if (-not $NoInstaller) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($iscc) {
        & $iscc "/DAppVersion=$version" installer\installer.iss
        if ($LASTEXITCODE -ne 0) { throw "O Inno Setup falhou (código $LASTEXITCODE)." }
        Write-Host "Instalador gerado em dist\" -ForegroundColor Green
    } else {
        Write-Warning "Inno Setup 6 não encontrado: gerei só a versão portátil."
    }
}
Write-Host "Pronto! Abra dist\AIAutoEditor\AIAutoEditor.exe" -ForegroundColor Green
