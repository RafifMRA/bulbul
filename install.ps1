# One-line install for Windows PowerShell:
#   irm https://raw.githubusercontent.com/RafifMRA/bulbul/main/install.ps1 | iex
# Downloads Bulbul into .\bulbul, creates a Python venv and installs the dependencies.
& {
    $ErrorActionPreference = "Stop"
    $dir = Join-Path (Get-Location) "bulbul"

    if (Test-Path $dir) {
        Write-Host "Folder $dir already exists, using it."
    } elseif (Get-Command git -ErrorAction SilentlyContinue) {
        git clone --depth 1 https://github.com/RafifMRA/bulbul.git $dir
    } else {
        $zip = Join-Path $env:TEMP "bulbul.zip"
        Invoke-WebRequest https://github.com/RafifMRA/bulbul/archive/refs/heads/main.zip -OutFile $zip
        Expand-Archive $zip $env:TEMP -Force
        Move-Item (Join-Path $env:TEMP "bulbul-main") $dir
    }

    if (Get-Command py -ErrorAction SilentlyContinue) { py -3.12 -m venv "$dir\.venv" }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { python -m venv "$dir\.venv" }
    else { throw "Python 3.12 not found. Install it from https://www.python.org/downloads/ and run this again." }
    if (-not (Test-Path "$dir\.venv\Scripts\python.exe")) { throw "Could not create the Python venv. Install Python 3.12 and run this again." }

    & "$dir\.venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r "$dir\requirements.txt"

    Write-Host ""
    if ([Environment]::GetEnvironmentVariable("GEMINI_API_KEY", "User")) {
        Write-Host "GEMINI_API_KEY is already set, keeping it."
    } else {
        # Typed input stays hidden; the key is saved for your Windows user only and never printed.
        $secure = Read-Host "Paste your Gemini API key (from Google AI Studio), or press Enter to skip" -AsSecureString
        $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
        if ($key.Trim()) {
            [Environment]::SetEnvironmentVariable("GEMINI_API_KEY", $key.Trim(), "User")
            $env:GEMINI_API_KEY = $key.Trim()
            Write-Host "Saved GEMINI_API_KEY."
        } else {
            Write-Host "Skipped. Set it later with: setx GEMINI_API_KEY your-key"
        }
    }

    Write-Host ""
    $creds = Join-Path $dir "credentials.json"
    if (Test-Path $creds) {
        Write-Host "credentials.json is already in place, keeping it."
    } else {
        # Google names the downloaded OAuth file client_secret_....json; offer the newest one from Downloads.
        $src = $null
        $found = Get-ChildItem (Join-Path $HOME "Downloads") -Filter "client_secret*.json" -ErrorAction SilentlyContinue |
                 Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($found -and (Read-Host "Use $($found.FullName) as credentials.json? [Y/n]") -notmatch '^[nN]') { $src = $found.FullName }
        if (-not $src) {
            $src = (Read-Host "Drag your Google OAuth JSON file here (or type its path), or press Enter to skip").Trim().Trim('"', "'")
        }
        if ($src -and (Test-Path $src)) {
            Copy-Item $src $creds
            if (-not (Get-Content $creds -Raw | ConvertFrom-Json).installed) {
                Write-Host "Warning: this file is not a Desktop app OAuth client. Create one of type Desktop app (see README, Setup)."
            }
            Write-Host "Copied to credentials.json."
        } else {
            Write-Host "Skipped. Put your Google OAuth file in $dir as credentials.json before the first run."
        }
    }

    Write-Host ""
    Write-Host "Bulbul is installed in $dir"
    Write-Host "On the first run your browser asks you to allow calendar access. Run:"
    Write-Host "  cd $dir"
    Write-Host "  .\.venv\Scripts\python.exe bulbul_ui.py --speak"
}
