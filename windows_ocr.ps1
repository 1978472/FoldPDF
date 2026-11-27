param(
    [Parameter(Mandatory=$true)][string]$ImagePath,
    [Parameter(Mandatory=$true)][string]$ResultPath,
    [Parameter(Mandatory=$true)][string]$LanguageTag
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Wait-OcrOperation($operation, [Type]$resultType) {
    $task = $asTask.MakeGenericMethod($resultType).Invoke($null, @($operation))
    return $task.GetAwaiter().GetResult()
}

$fileType = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$accessMode = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType=WindowsRuntime]
$streamType = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$engineType = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$ocrResultType = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$languageType = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$engine = $engineType::TryCreateFromLanguage($languageType::new($LanguageTag))
if ($null -eq $engine) { throw "OCR language unavailable: $LanguageTag" }
$file = Wait-OcrOperation ($fileType::GetFileFromPathAsync($ImagePath)) $fileType
$stream = Wait-OcrOperation ($file.OpenAsync($accessMode::Read)) $streamType
try {
    $decoder = Wait-OcrOperation ($decoderType::CreateAsync($stream)) $decoderType
    $bitmap = Wait-OcrOperation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
    try {
        $recognized = Wait-OcrOperation ($engine.RecognizeAsync($bitmap)) $ocrResultType
        $lines = @(
            foreach ($line in $recognized.Lines) {
                $boxes = @($line.Words | ForEach-Object { $_.BoundingRect })
                if (!$boxes.Count) { continue }
                $x0 = ($boxes | Measure-Object -Property X -Minimum).Minimum
                $y0 = ($boxes | Measure-Object -Property Y -Minimum).Minimum
                $x1 = ($boxes | ForEach-Object { $_.X + $_.Width } | Measure-Object -Maximum).Maximum
                $y1 = ($boxes | ForEach-Object { $_.Y + $_.Height } | Measure-Object -Maximum).Maximum
                [pscustomobject]@{ Text = $line.Text; Box = @($x0, $y0, $x1, $y1) }
            }
        )
        ConvertTo-Json -InputObject $lines -Depth 4 -Compress | Set-Content -LiteralPath $ResultPath -Encoding UTF8
    } finally {
        $bitmap.Dispose()
    }
} finally {
    $stream.Dispose()
}
