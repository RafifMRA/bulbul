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
    Write-Host "Bulbul is installed in $dir"
    Write-Host "Before the first run:"
    Write-Host "  1. Set your Gemini API key:  setx GEMINI_API_KEY your-key   (then open a new PowerShell)"
    Write-Host "  2. Put your Google OAuth file in the folder as credentials.json (see README, Setup)"
    Write-Host "Then run:"
    Write-Host "  cd $dir"
    Write-Host "  .\.venv\Scripts\python.exe bulbul_ui.py --speak"
}
