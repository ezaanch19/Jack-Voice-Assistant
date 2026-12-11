# Builds:
#   dist\Jack\Jack.exe     - the app (a folder; nothing is unpacked to C: when it starts)
#   dist\JackSetup.exe     - one-file installer to share (default install folder D:\Jack)
# Run from this folder:  powershell -ExecutionPolicy Bypass -File build.ps1
# Pick a specific Python with:  build.ps1 -Python C:\Path\To\python.exe
param([string]$Python = "")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if ($Python) { $py = $Python }
elseif ($env:JACK_PYTHON) { $py = $env:JACK_PYTHON }
elseif (Get-Command py -ErrorAction SilentlyContinue) { $py = "py" }
else { $py = "python" }
Write-Host "Using Python: $py"

& $py -m pip install -q -r requirements.txt pyinstaller
& $py make_icon.py

# voice-lock model (WeSpeaker ResNet34, CC BY 4.0) - too big for the repo, downloaded once
$model = "assets\voxceleb_resnet34_LM.onnx"
if (-not (Test-Path $model)) {
    Write-Host "Downloading the voice-lock model (about 26 MB)..."
    curl.exe -sSL -f -o $model "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx"
    if ($LASTEXITCODE -ne 0) { Remove-Item $model -ErrorAction SilentlyContinue; throw "Model download failed - try again in a few minutes" }
}

$exclude = @("--exclude-module", "cv2", "--exclude-module", "matplotlib",
             "--exclude-module", "scipy", "--exclude-module", "pandas", "--exclude-module", "IPython")

# 1) the app, as a folder
& $py -m PyInstaller --noconfirm --clean --onedir --windowed `
    --name Jack `
    --icon assets\jack.ico `
    --add-data "assets\jack.ico;assets" `
    --collect-data speech_recognition `
    --hidden-import pyttsx3.drivers.sapi5 `
    --hidden-import pystray._win32 `
    --hidden-import comtypes.stream `
    --hidden-import ai_brain `
    --hidden-import voice_lock `
    --collect-submodules anthropic `
    --collect-binaries onnxruntime `
    --add-data "assets\voxceleb_resnet34_LM.onnx;assets" `
    @exclude `
    jack_app.py
if ($LASTEXITCODE -ne 0) { throw "Building Jack failed" }

# 2) zip the app folder
& $py -c "import shutil; shutil.make_archive(r'build\Jack', 'zip', r'dist\Jack')"

# 3) the installer, with the zip inside
& $py -m PyInstaller --noconfirm --onefile --windowed `
    --name JackSetup `
    --icon assets\jack.ico `
    --add-data "build\Jack.zip;." `
    --add-data "assets\jack.ico;." `
    @exclude --exclude-module numpy `
    jack_setup.py
if ($LASTEXITCODE -ne 0) { throw "Building JackSetup failed" }

if (Test-Path dist\Jack.exe) { Remove-Item dist\Jack.exe }  # old single-file build
Write-Host ""
Write-Host "Built: $PSScriptRoot\dist\JackSetup.exe"
