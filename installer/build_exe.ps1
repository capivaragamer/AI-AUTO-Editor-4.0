<#
 Gera o AI AUTO EDITOR para Windows:  dist\AIAutoEditor\AIAutoEditor.exe  (+ .zip portátil e, se o Inno Setup existir, o instalador).
 Uso (PowerShell):   .\installer\build_exe.ps1            # build completo
                     .\installer\build_exe.ps1 -SkipTests # pula os testes
 Requisitos: Windows 10/11 64 bits, Python 3.11 ou 3.12 (64 bits) com o launcher "py", internet na primeira vez (pip + FFmpeg).
#>
param([switch]$SkipTests, [switch]$NoInstaller, [string]$PythonVersion = "3.12")
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root
$version = (Select-String -Path "app\version.py" -Pattern '__version__ = "(.+)"').Matches[0].Groups[1].Value
Write-Host "== AI AUTO EDITOR $version ==" -ForegroundColor Cyan

# 1) Python e ambiente virtual
$py = "py -$PythonVersion"
try { & py "-$PythonVersion" --version } catch { throw "Python $PythonVersion não encontrado. Instale em python.org (64 bits, marque 'py launcher')." }
if (-not (Test-Path ".venv-build")) { & py "-$PythonVersion" -m venv .venv-build }
$vpy = Join-Path $root ".venv-build\Scripts\python.exe"
& $vpy -m pip install --upgrade pip wheel | Out-Null
Write-Host "Instalando dependências (pode demorar na primeira vez)..." -ForegroundColor Cyan
& $vpy -m pip install -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar as dependências." }
& $vpy -m pip install -r requirements-gpu.txt
if ($LASTEXITCODE -ne 0) { Write-Warning "Não consegui instalar as bibliotecas CUDA do Whisper (opcional). A transcrição usará a CPU." }

# 2) FFmpeg (com NVENC) — baixado uma vez e verificado por SHA-256
$ffDir = Join-Path $root "installer\ffmpeg"
if (-not (Test-Path (Join-Path $ffDir "ffmpeg.exe"))) {
    New-Item -ItemType Directory -Force -Path $ffDir | Out-Null
    $zip = Join-Path $env:TEMP "ffmpeg-release-essentials.zip"
    Write-Host "Baixando o FFmpeg (gyan.dev, build 'essentials' com NVENC)..." -ForegroundColor Cyan
    Invoke-WebRequest "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $zip
    $checksumResponse = Invoke-WebRequest "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256"
    $expected = [regex]::Match($checksumResponse.Content, "(?i)\\b[0-9a-f]{64}\\b").Value
    if (-not $expected) { throw "O servidor não forneceu um SHA-256 válido para o FFmpeg. Compilação cancelada." }
    $actual = (Get-FileHash $zip -Algorithm SHA256).Hash
    if ($expected -ine $actual) { throw "SHA-256 do FFmpeg não confere. O arquivo baixado foi rejeitado e a compilação foi cancelada." }
    Write-Host "SHA-256 do FFmpeg verificado." -ForegroundColor Green
    $tmp = Join-Path $env:TEMP "ffmpeg_extract"; if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    Expand-Archive $zip -DestinationPath $tmp
    $bin = Get-ChildItem $tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1
    if (-not $bin) { throw "O pacote verificado não contém ffmpeg.exe." }
    $probe = Join-Path $bin.DirectoryName "ffprobe.exe"
    if (-not (Test-Path $probe)) { throw "O pacote verificado não contém ffprobe.exe." }
    Copy-Item $bin.FullName $ffDir -Force
    Copy-Item $probe $ffDir -Force
    foreach ($lic in (Get-ChildItem $tmp -Recurse -Include "LICENSE*","README*" | Select-Object -First 2)) { Copy-Item $lic.FullName $ffDir -Force }
}

# 3) Testes (o núcleo roda inteiro, sem precisar de GPU)
if (-not $SkipTests) {
    Write-Host "Rodando os testes automatizados..." -ForegroundColor Cyan
    $env:PATH = "$ffDir;$env:PATH"
    & $vpy -m unittest discover -s tests -t . 2>&1 | Tee-Object -FilePath "build_tests.log" | Select-Object -Last 8
    if ($LASTEXITCODE -ne 0) { throw "Há testes falhando (veja build_tests.log). Corrija antes de gerar o executável." }
}

# 4) Executável
Write-Host "Gerando o executável (PyInstaller)..." -ForegroundColor Cyan
& $vpy -m PyInstaller installer\AIAutoEditor.spec --noconfirm --distpath dist --workpath build
if ($LASTEXITCODE -ne 0) { throw "PyInstaller falhou." }
$app = Join-Path $root "dist\AIAutoEditor"
New-Item -ItemType Directory -Force -Path (Join-Path $app "ffmpeg") | Out-Null
Copy-Item (Join-Path $ffDir "*") (Join-Path $app "ffmpeg") -Recurse -Force

# 5) Verificação do que foi gerado
$exe = Join-Path $app "AIAutoEditor.exe"
& $exe --version
if ($LASTEXITCODE -ne 0) { throw "O executável foi gerado, mas falhou ao consultar a versão (código $LASTEXITCODE)." }
Write-Host "Autoteste do executável (gera relatório em %APPDATA%\\AIAutoEditor\\logs\\autoteste_relatorio.txt)..." -ForegroundColor Cyan
$selftestLog = Join-Path $root "build_selftest.log"
& $exe --selftest 2>&1 | Tee-Object -FilePath $selftestLog | Select-Object -Last 12
if ($LASTEXITCODE -ne 0) { throw "O autoteste do executável falhou (código $LASTEXITCODE). Pacote/instalador NÃO serão gerados. Consulte build_selftest.log." }

# 6) Pacote portátil e instalador
$zipOut = Join-Path $root "dist\AIAutoEditor-portatil-$version.zip"
if (Test-Path $zipOut) { Remove-Item $zipOut }
Compress-Archive -Path $app -DestinationPath $zipOut
Write-Host "Portátil: $zipOut" -ForegroundColor Green
if (-not $NoInstaller) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($iscc) { & $iscc "/DAppVersion=$version" installer\installer.iss; Write-Host "Instalador em dist\" -ForegroundColor Green }
    else { Write-Warning "Inno Setup 6 não encontrado: gerei só a versão portátil. (jrsoftware.org/isinfo.php)" }
}
Write-Host "Pronto! Abra dist\AIAutoEditor\AIAutoEditor.exe" -ForegroundColor Green
