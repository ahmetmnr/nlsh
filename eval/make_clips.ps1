# Speaks the sentences of eval/voice.toml with the local Windows OneCore voices
# (Windows.Media.SpeechSynthesis; offline, nothing leaves the machine) and writes
# one WAV per clip: <OutDir>\<id>.wav (the voice's own format; eval/run_voice.py
# converts it to 16 kHz mono like a recording).
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File eval\make_clips.ps1 -OutDir <dir> [-Rate 1.0]
#
# The voices must be installed: Settings > Time & language > Speech (English:
# Mark, Zira, David; Turkish: Tolga comes with the Turkish language pack).
param(
    [Parameter(Mandatory = $true)][string]$OutDir,
    [string]$Clips = "",
    [double]$Rate = 1.0
)
$ErrorActionPreference = "Stop"
if (-not $Clips) { $Clips = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "voice.toml" }

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]

function Wait-WinRT($operation, [Type]$resultType) {
    $task = $asTaskGeneric.MakeGenericMethod($resultType).Invoke($null, @($operation))
    $null = $task.Wait(-1)
    return $task.Result
}

# The clip list: id / voice / text lines of each [[clip]] table (a fixed, simple layout).
$clipsText = [IO.File]::ReadAllText($Clips, [Text.Encoding]::UTF8)
$entries = @()
foreach ($block in ($clipsText -split "\[\[clip\]\]") | Select-Object -Skip 1) {
    $id = [regex]::Match($block, '(?m)^id = "([^"]+)"').Groups[1].Value
    $voice = [regex]::Match($block, '(?m)^voice = "([^"]+)"').Groups[1].Value
    $text = [regex]::Match($block, '(?m)^text = "([^"]+)"').Groups[1].Value
    if ($id -and $voice -and $text) { $entries += , @($id, $voice, $text) }
}

New-Item -ItemType Directory -Force $OutDir | Out-Null
$synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
$synth.Options.SpeakingRate = $Rate
$voices = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices
foreach ($e in $entries) {
    $id, $voiceName, $text = $e
    $voice = $voices | Where-Object { $_.DisplayName -like "*$voiceName*" } | Select-Object -First 1
    if (-not $voice) { Write-Warning "voice '$voiceName' is not installed; $id skipped"; continue }
    $synth.Voice = $voice
    $stream = Wait-WinRT ($synth.SynthesizeTextToStreamAsync($text)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
    $size = [uint32]$stream.Size
    $reader = New-Object Windows.Storage.Streams.DataReader($stream.GetInputStreamAt(0))
    $null = Wait-WinRT ($reader.LoadAsync($size)) ([uint32])
    $bytes = New-Object byte[] $size
    $reader.ReadBytes($bytes)
    $path = Join-Path $OutDir "$id.wav"
    [IO.File]::WriteAllBytes($path, $bytes)
    Write-Output ("{0}  {1,-6} {2}" -f $id, $voiceName, $text)
}
