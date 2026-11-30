[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "GoData"),
    [switch]$RotateApiKey,
    [ValidateSet("auto", "relay", "local", "cloudflare", "ssh-auto", "localhostrun", "serveo")]
    [string]$TunnelProvider
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$repoArchive = "https://github.com/wanbnn/godata/archive/refs/heads/main.zip"
$pythonInstallerUrls = @{
    "AMD64" = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"
    "ARM64" = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-arm64.exe"
    "x86"   = "https://www.python.org/ftp/python/3.12.10/python-3.12.10.exe"
}
$jdbcVersion = "13.2.1"

function Write-Step([string]$Message) {
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Download-File([string]$Uri, [string]$Destination) {
    $errors = @()
    try {
        Invoke-WebRequest -Uri $Uri -OutFile $Destination -UseBasicParsing
        return
    } catch { $errors += $_.Exception.Message }

    try {
        (New-Object Net.WebClient).DownloadFile($Uri, $Destination)
        return
    } catch { $errors += $_.Exception.Message }

    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curl) {
        & $curl.Source -fL $Uri -o $Destination
        if ($LASTEXITCODE -eq 0) { return }
        $errors += "curl.exe retornou $LASTEXITCODE"
    }
    throw "Falha ao baixar $Uri. $($errors -join ' | ')"
}

function Get-CompatiblePython {
    $candidates = @()
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python) { $candidates += $python.Source }
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        foreach ($selector in @("-3.13", "-3.12", "-3.11")) {
            try {
                $resolved = & $py.Source $selector -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $resolved) { $candidates += $resolved.Trim() }
            } catch {}
        }
    }
    $known = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe")
    )
    $candidates += $known

    foreach ($candidate in ($candidates | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        try {
            & $candidate -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
            if ($LASTEXITCODE -eq 0) { return $candidate }
        } catch {}
    }
    return $null
}



function New-ApiKey {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Register-GoDataStartup([string]$PythonExe, [string]$Launcher) {
    $command = '"{0}" "{1}"' -f $PythonExe, $Launcher

    Write-Step "Configurando inicialização automática"
    try {
        & schtasks.exe /Create /TN "GoData" /SC ONLOGON /TR $command /RL LIMITED /IT /F 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) {
            & schtasks.exe /Query /TN "GoData" | Out-Null
            if ($LASTEXITCODE -eq 0) { return "Agendador de Tarefas" }
        }
    } catch { Write-Host "Agendador indisponível; tentando Registro..." -ForegroundColor Yellow }

    try {
        $runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
        New-Item -Path $runKey -Force | Out-Null
        New-ItemProperty -Path $runKey -Name "GoData" -Value $command -PropertyType String -Force | Out-Null
        if ((Get-ItemPropertyValue -Path $runKey -Name "GoData") -eq $command) { return "Registro Run do usuário" }
    } catch { Write-Host "Registro Run indisponível; tentando pasta Startup..." -ForegroundColor Yellow }

    try {
        $startup = [Environment]::GetFolderPath("Startup")
        if (-not $startup) { throw "Pasta Startup não localizada" }
        $startupLink = Join-Path $startup "GoData.lnk"
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($startupLink)
        $shortcut.TargetPath = $PythonExe
        $shortcut.Arguments = '"{0}"' -f $Launcher
        $shortcut.WorkingDirectory = Split-Path -Parent (Split-Path -Parent $Launcher)
        $shortcut.Description = "GoData"
        $shortcut.Save()
        if (Test-Path -LiteralPath $startupLink) { return "Atalho na pasta Startup do usuário" }
    } catch { throw "Nenhum método de inicialização foi permitido por este Windows: $($_.Exception.Message)" }

    throw "Não foi possível registrar a inicialização automática."
}

$tempDir = Join-Path ([IO.Path]::GetTempPath()) ("godata-install-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tempDir -Force | Out-Null

try {
    Write-Step "Baixando o GoData"
    $archive = Join-Path $tempDir "godata.zip"
    Download-File $repoArchive $archive
    Expand-Archive -LiteralPath $archive -DestinationPath $tempDir -Force
    $sourceDir = Get-ChildItem -LiteralPath $tempDir -Directory | Where-Object { $_.Name -like "godata-*" } | Select-Object -First 1
    if (-not $sourceDir) { throw "Conteúdo do GoData não encontrado no pacote baixado." }
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Get-ChildItem -LiteralPath $sourceDir.FullName -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $InstallDir -Recurse -Force
    }

    Write-Step "Verificando Python 3.11+"
    $pythonExe = Get-CompatiblePython
    if (-not $pythonExe) {
        $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
        if ($winget) {
            & $winget.Source install --id Python.Python.3.12 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
            $pythonExe = Get-CompatiblePython
        }
    }
    if (-not $pythonExe) {
        Write-Host "Python não encontrado via PATH/winget; usando instalador oficial por usuário." -ForegroundColor Yellow
        $pythonInstaller = Join-Path $tempDir "python-installer.exe"
        $pythonArchitecture = $env:PROCESSOR_ARCHITECTURE
        if (-not $pythonInstallerUrls.ContainsKey($pythonArchitecture)) { $pythonArchitecture = "x86" }
        Download-File $pythonInstallerUrls[$pythonArchitecture] $pythonInstaller
        $process = Start-Process -FilePath $pythonInstaller -ArgumentList @(
            "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_launcher=1", "Include_pip=1"
        ) -Wait -PassThru
        if ($process.ExitCode -ne 0) { throw "Instalador do Python retornou $($process.ExitCode)." }
        $pythonExe = Get-CompatiblePython
    }
    if (-not $pythonExe) { throw "Não foi possível instalar/localizar Python 3.11 ou superior." }
    Write-Host "Python: $pythonExe" -ForegroundColor Green

    Write-Step "Instalando Java 21 e Microsoft JDBC Driver"
    $architecture = & $pythonExe -c "import platform,struct; print('x64' if struct.calcsize('P') == 8 and platform.machine().lower() in ('amd64','x86_64') else 'unsupported')"
    if ($architecture -ne "x64") { throw "O instalador JDBC requer Python Windows x64 para autenticação integrada." }
    $jdbcDir = Join-Path $InstallDir "bin\jdbc"
    $javaDir = Join-Path $InstallDir "bin\java"
    New-Item -ItemType Directory -Path $jdbcDir -Force | Out-Null
    $jvmDll = Join-Path $javaDir "bin\server\jvm.dll"
    if (-not (Test-Path -LiteralPath $jvmDll)) {
        $javaZip = Join-Path $tempDir "java.zip"
        Download-File "https://api.adoptium.net/v3/binary/latest/21/ga/windows/x64/jre/hotspot/normal/eclipse" $javaZip
        $javaExtract = Join-Path $tempDir "java"
        Expand-Archive -LiteralPath $javaZip -DestinationPath $javaExtract -Force
        $javaSource = Get-ChildItem -LiteralPath $javaExtract -Directory | Where-Object { Test-Path (Join-Path $_.FullName "bin\server\jvm.dll") } | Select-Object -First 1
        if (-not $javaSource) { throw "Java runtime não localizado." }
        New-Item -ItemType Directory -Path $javaDir -Force | Out-Null
        Copy-Item -Path (Join-Path $javaSource.FullName "*") -Destination $javaDir -Recurse -Force
    }
    if (-not (Test-Path -LiteralPath $jvmDll)) { throw "JVM não localizada." }
    $maven = "https://repo.maven.apache.org/maven2/com/microsoft/sqlserver"
    $jar = Join-Path $jdbcDir "mssql-jdbc.jar"
    $auth = Join-Path $jdbcDir "mssql-jdbc_auth-$jdbcVersion.x64.dll"
    Download-File "$maven/mssql-jdbc/$jdbcVersion.jre11/mssql-jdbc-$jdbcVersion.jre11.jar" $jar
    Download-File "$maven/mssql-jdbc_auth/$jdbcVersion.x64/mssql-jdbc_auth-$jdbcVersion.x64.dll" $auth

    $envFile = Join-Path $InstallDir ".env"
    $oldTunnel = @{}
    if (Test-Path -LiteralPath $envFile) {
        Get-Content -LiteralPath $envFile | ForEach-Object {
            if ($_ -match '^(GODATA_(TUNNEL_PROVIDER|RELAY_URL|RELAY_AGENT_ID|RELAY_TOKEN))=(.*)$') {
                $oldTunnel[$Matches[1]] = $Matches[3]
            }
        }
    }
    if (-not $TunnelProvider) {
        $TunnelProvider = $oldTunnel["GODATA_TUNNEL_PROVIDER"]
        if ($TunnelProvider -notin @("auto", "relay", "local", "cloudflare", "ssh-auto", "localhostrun", "serveo")) { $TunnelProvider = "auto" }
        if ($TunnelProvider -eq "auto" -and -not $oldTunnel["GODATA_RELAY_URL"]) {
            Write-Warning "Tunel publico de terceiros: use apenas para testes e em rede autorizada. O provedor pode ler trafego HTTP, incluindo dados SQL e API key."
            $TunnelProvider = "local"
            try {
                $answer = Read-Host "Autoriza localhost.run e Serveo neste ambiente? [s/N]"
                if ($answer -match "^(s|sim)$") { $TunnelProvider = "ssh-auto" }
            } catch { Write-Warning "Sem confirmacao interativa; mantendo modo local." }
        }
    }
    if ($TunnelProvider -in @("ssh-auto", "localhostrun", "serveo")) {
        Write-Warning "Tunel publico autorizado: nao use com dados corporativos sensiveis sem aprovacao."
        if (-not (Get-Command ssh.exe -ErrorAction SilentlyContinue)) {
            Write-Warning "OpenSSH Client nao encontrado. GoData funcionara localmente; solicite instalacao autorizada do recurso Windows."
        }
    }
    if ($TunnelProvider -eq "cloudflare") {
        try {
            Write-Step "Instalando cloudflared (opcional)"
            $binDir = Join-Path $InstallDir "bin"
            New-Item -ItemType Directory -Path $binDir -Force | Out-Null
            $cloudflaredExe = Join-Path $binDir "cloudflared.exe"
            if (-not (Test-Path -LiteralPath $cloudflaredExe)) {
                $download = Join-Path $tempDir "cloudflared.exe"
                Download-File "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" $download
                Move-Item -LiteralPath $download -Destination $cloudflaredExe -Force
            }
            & $cloudflaredExe --version
            if ($LASTEXITCODE -ne 0) { throw "cloudflared indisponível." }
        } catch {
            Write-Warning "Cloudflared indisponível. O GoData continuará em modo local."
        }
    }

    Write-Step "Criando ambiente Python isolado"
    $venvDir = Join-Path $InstallDir ".venv"
    if (-not (Test-Path -LiteralPath (Join-Path $venvDir "Scripts\python.exe"))) {
        & $pythonExe -m venv $venvDir
        if ($LASTEXITCODE -ne 0) { throw "Falha ao criar ambiente virtual Python." }
    }
    $venvPython = Join-Path $venvDir "Scripts\python.exe"
    & $venvPython -m pip install --disable-pip-version-check --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "Falha ao atualizar pip." }
    & $venvPython -m pip install --disable-pip-version-check $InstallDir
    if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar dependências do GoData." }

    Write-Step "Validando runtime JDBC"
    & $venvPython -c "import jpype,sys; jpype.startJVM(sys.argv[1], classpath=[sys.argv[2]]); jpype.JClass('com.microsoft.sqlserver.jdbc.SQLServerDataSource')" $jvmDll $jar
    if ($LASTEXITCODE -ne 0) { throw "Falha ao carregar o driver JDBC." }

    Write-Step "Gerando configuração segura"
    $envFile = Join-Path $InstallDir ".env"
    $existingKey = $null
    if ((Test-Path -LiteralPath $envFile) -and -not $RotateApiKey) {
        $line = Get-Content -LiteralPath $envFile | Where-Object { $_ -match '^GODATA_API_KEY=' } | Select-Object -First 1
        if ($line) { $existingKey = $line.Substring("GODATA_API_KEY=".Length).Trim() }
    }
    $apiKey = if ($existingKey) { $existingKey } else { New-ApiKey }
    @(
        "GODATA_API_KEY=$apiKey",
        "GODATA_TUNNEL_PROVIDER=$TunnelProvider",
        "GODATA_RELAY_URL=$($oldTunnel['GODATA_RELAY_URL'])",
        "GODATA_RELAY_AGENT_ID=$($oldTunnel['GODATA_RELAY_AGENT_ID'])",
        "GODATA_RELAY_TOKEN=$($oldTunnel['GODATA_RELAY_TOKEN'])",
        "GODATA_JDBC_JAR=bin/jdbc/mssql-jdbc.jar",
        "GODATA_JDBC_AUTH_DIR=bin/jdbc",
        "GODATA_JVM_PATH=bin/java/bin/server/jvm.dll",
        "GODATA_ENCRYPT=true",
        "GODATA_TRUST_SERVER_CERTIFICATE=true",
        "GODATA_CONNECTION_TIMEOUT_SECONDS=2048",
        "GODATA_QUERY_TIMEOUT_SECONDS=0",
        "GODATA_MAX_CONCURRENT_QUERIES=10",
        "GODATA_QUERY_JOB_TTL_SECONDS=3600",
        "GODATA_SSE_HEARTBEAT_SECONDS=15"
    ) | Set-Content -LiteralPath $envFile -Encoding ASCII

    $launcher = Join-Path $InstallDir "scripts\start-godata.py"
    if (-not (Test-Path -LiteralPath $launcher)) { throw "Launcher não encontrado: $launcher" }
    $startupMethod = Register-GoDataStartup $venvPython $launcher

    Write-Step "Iniciando GoData"
    Write-Host "`n============================================================" -ForegroundColor Green
    Write-Host "GoData instalado com sucesso" -ForegroundColor Green
    Write-Host "Pasta:    $InstallDir"
    Write-Host "Startup:  $startupMethod"
    Write-Host "API Key:  $apiKey" -ForegroundColor Yellow
    Write-Host "A URL local e o status do provedor aparecerão na janela do GoData." -ForegroundColor Cyan
    Write-Host "============================================================"

    try {
        Start-Process -FilePath $venvPython -ArgumentList ('"{0}"' -f $launcher) -WorkingDirectory $InstallDir
    } catch {
        Write-Host "O Windows bloqueou Start-Process; iniciando na janela atual." -ForegroundColor Yellow
        & $venvPython $launcher
    }
} finally {
    Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
}
