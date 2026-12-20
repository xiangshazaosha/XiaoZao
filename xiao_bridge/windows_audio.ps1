param(
    [Parameter(Mandatory=$true)][ValidateSet('check','listen','speak')][string]$Mode,
    [ValidateRange(1,45)][int]$Seconds = 10
)
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$culture = [Globalization.CultureInfo]::GetCultureInfo('zh-CN')

if ($Mode -eq 'speak') {
    $synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        $voice = $synth.GetInstalledVoices($culture) | Where-Object Enabled | Select-Object -First 1
        if (!$voice) { throw 'Chinese speech synthesis unavailable' }
        $synth.SelectVoice($voice.VoiceInfo.Name)
        $synth.Speak([Console]::In.ReadToEnd())
    } finally { $synth.Dispose() }
    exit
}

$engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($culture)
try {
    $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    if ($Mode -eq 'check') {
        # No capture or audible output in check mode.
        $synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
        try {
            if (!($synth.GetInstalledVoices($culture) | Where-Object Enabled)) {
                throw 'Chinese speech synthesis unavailable'
            }
        } finally { $synth.Dispose() }
        'zh-CN recognition and synthesis ready'
    } else {
        $engine.SetInputToDefaultAudioDevice()
        $engine.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(650)
        $engine.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds(950)
        $result = $engine.Recognize([TimeSpan]::FromSeconds($Seconds))
        if ($result -and $result.Confidence -ge 0.30) { [Console]::WriteLine($result.Text) }
    }
} finally { $engine.Dispose() }
