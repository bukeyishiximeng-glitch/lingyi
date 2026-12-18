$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = @(
    $synth.GetInstalledVoices() |
        Where-Object { $_.Enabled } |
        ForEach-Object { $_.VoiceInfo }
)

function Reply([string]$line) {
    [Console]::Out.WriteLine($line)
    [Console]::Out.Flush()
}

function Encode-Error([string]$message) {
    return [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($message))
}

try {
    while ($true) {
        $line = [Console]::In.ReadLine()
        if ($null -eq $line -or $line -eq '__QUIT__') {
            break
        }

        $parts = $line.Split('|')
        if ($parts.Count -lt 3 -or $parts.Count -gt 4) {
            Reply ('ERR|' + (Encode-Error 'Bad TTS request'))
            continue
        }

        try {
            $text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[0]))
            $language = $parts[1]
            $outputPath = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[2]))
            if ([string]::IsNullOrWhiteSpace($text)) {
                throw 'Empty TTS text'
            }

            $requestedVoice = ''
            if ($parts.Count -eq 4 -and $parts[3]) {
                $requestedVoice = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[3]))
            }
            if ($requestedVoice) {
                $voice = $voices |
                    Where-Object { $_.Name -eq $requestedVoice } |
                    Select-Object -First 1
            } else {
                $voice = $voices |
                    Where-Object { $_.Culture.Name -like "${language}*" } |
                    Select-Object -First 1
            }
            if ($null -eq $voice) {
                if ($requestedVoice) {
                    throw "Voice not found: $requestedVoice"
                }
                throw "No local voice for language: $language"
            }

            $synth.SelectVoice($voice.Name)
            $synth.SetOutputToWaveFile($outputPath)
            $synth.Speak($text)
            $synth.SetOutputToNull()
            Reply 'OK'
        } catch {
            try {
                $synth.SetOutputToNull()
            } catch {
            }
            Reply ('ERR|' + (Encode-Error $_.Exception.Message))
        }
    }
} finally {
    $synth.Dispose()
}
