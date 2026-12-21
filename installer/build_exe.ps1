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
& py "-$PythonVersion" --version
if ($LASTEXITCODE -ne 0) { throw "Python $PythonVersion não encontrado. Instale em python.org (64 bits, marque 'py launcher')." }
if (-not (Test-Path ".venv-build")) {
    & py "-$PythonVersion" -m venv .venv-build
    if ($LASTEXITCODE -ne 0) { throw "Não consegui criar .venv-build com Python $PythonVersion." }
}
$vpy = Join-Path $root ".venv-build\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $vpy)) { throw "Python do ambiente .venv-build não foi encontrado." }
$venvInfo = & $vpy -c "import struct,sys; print(str(sys.version_info.major)+'.'+str(sys.version_info.minor)+'|'+str(struct.calcsize('P')*8))"
if ($LASTEXITCODE -ne 0 -or $venvInfo.Trim() -ne "$PythonVersion|64") {
    throw ".venv-build não usa Python $PythonVersion de 64 bits. Apague somente .venv-build e execute novamente."
}
& $vpy -m pip install --upgrade pip wheel | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Falha ao atualizar pip/wheel no ambiente de build." }
Write-Host "Instalando dependências (pode demorar na primeira vez)..." -ForegroundColor Cyan
& $vpy -m pip install -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar as dependências." }
& $vpy -m pip install -r requirements-gpu.txt
if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar as bibliotecas CUDA do Faster-Whisper. Não vou gerar um executável sem o suporte de GPU solicitado." }

# 2) FFmpeg (com NVENC) — baixado uma vez e verificado por SHA-256
$ffDir = Join-Path $root "installer\ffmpeg"
if (-not ((Test-Path (Join-Path $ffDir "ffmpeg.exe")) -and (Test-Path (Join-Path $ffDir "ffprobe.exe")))) {
    New-Item -ItemType Directory -Force -Path $ffDir | Out-Null
    $zip = Join-Path $env:TEMP "ffmpeg-release-essentials.zip"
    Write-Host "Baixando o FFmpeg (gyan.dev, build 'essentials' com NVENC)..." -ForegroundColor Cyan
    try {
        Invoke-WebRequest -UseBasicParsing -Uri "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $zip
        $hashResponse = Invoke-WebRequest -UseBasicParsing -Uri "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256"
        $expected = ([regex]::Match($hashResponse.Content, '(?i)\b[0-9a-f]{64}\b')).Value
        if (-not $expected) { throw "O servidor não forneceu um SHA-256 válido." }
        $actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
        if ($expected -ine $actual) { throw "SHA-256 do FFmpeg não confere. Download rejeitado." }
        Write-Host "SHA-256 do FFmpeg verificado." -ForegroundColor Green

        # Valida os caminhos do ZIP antes de extrair (proteção contra Zip Slip/path traversal).
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $archive = [System.IO.Compression.ZipFile]::OpenRead($zip)
        try {
            foreach ($entry in $archive.Entries) {
                $base = [System.IO.Path]::GetFullPath((Join-Path $env:TEMP "ffmpeg_extract")) + [System.IO.Path]::DirectorySeparatorChar
                $dest = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($base, $entry.FullName))
                if (-not $dest.StartsWith($base, [System.StringComparison]::OrdinalIgnoreCase)) {
                    throw "Caminho inseguro no ZIP do FFmpeg: $($entry.FullName)"
                }
            }
        } finally { $archive.Dispose() }

        $tmp = Join-Path $env:TEMP "ffmpeg_extract"
        if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
        Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force
        $bin = Get-ChildItem -LiteralPath $tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1
        if (-not $bin) { throw "O ZIP não contém ffmpeg.exe." }
        $probe = Join-Path $bin.DirectoryName "ffprobe.exe"
        if (-not (Test-Path -LiteralPath $probe)) { throw "O ZIP não contém ffprobe.exe junto ao ffmpeg.exe." }
        Copy-Item -LiteralPath $bin.FullName -Destination $ffDir -Force
        Copy-Item -LiteralPath $probe -Destination $ffDir -Force
    } catch {
        if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue }
        throw "Download/validação/extração do FFmpeg falhou. Build interrompido: $_"
    }
    foreach ($lic in (Get-ChildItem $tmp -Recurse -Include "LICENSE*","README*" | Select-Object -First 2)) { Copy-Item $lic.FullName $ffDir }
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
& (Join-Path $app "AIAutoEditor.exe") --version
if ($LASTEXITCODE -ne 0) { throw "O executável não iniciou corretamente (--version)." }
Write-Host "Autoteste do executável (gera relatório em %APPDATA%\AIAutoEditor\logs\autoteste_relatorio.txt)..." -ForegroundColor Cyan
& (Join-Path $app "AIAutoEditor.exe") --selftest
if ($LASTEXITCODE -ne 0) { throw "O autoteste do executável falhou (código $LASTEXITCODE). O pacote não será criado." }
$report = Join-Path $env:APPDATA "AIAutoEditor\logs\autoteste_relatorio.txt"
if (-not (Test-Path -LiteralPath $report)) { throw "O executável terminou sem gerar o relatório de autoteste esperado: $report" }

# 6) Pacote portátil e instalador
$zipOut = Join-Path $root "dist\AIAutoEditor-portatil-$version.zip"
if (Test-Path $zipOut) { Remove-Item $zipOut }
Compress-Archive -Path $app -DestinationPath $zipOut
Write-Host "Portátil: $zipOut" -ForegroundColor Green
if (-not $NoInstaller) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($iscc) {
        & $iscc "/DAppVersion=$version" installer\installer.iss
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup falhou ao gerar o instalador." }
        Write-Host "Instalador em dist\" -ForegroundColor Green
    }
    else { Write-Warning "Inno Setup 6 não encontrado: gerei só a versão portátil. (jrsoftware.org/isinfo.php)" }
}
Write-Host "Pronto! Abra dist\AIAutoEditor\AIAutoEditor.exe" -ForegroundColor Green
