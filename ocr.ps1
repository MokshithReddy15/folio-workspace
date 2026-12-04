param([string]$ImagePath)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$engineType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Length -eq 1 -and $_.GetParameters().Length -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1' } | Select-Object -First 1
function Resolve-Operation($operation, $type) {
  $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
  try {
    $task.Wait()
  } catch {
    $inner = $_.Exception
    while ($inner.InnerException) { $inner = $inner.InnerException }
    throw $inner
  }
  $task.Result
}
if (-not $ImagePath) {
  [Console]::Error.WriteLine("Windows OCR failed: ImagePath argument is required.")
  exit 2
}
if (-not [System.IO.Path]::IsPathRooted($ImagePath)) {
  $ImagePath = Join-Path (Get-Location).Path $ImagePath
}
$ImagePath = [System.IO.Path]::GetFullPath($ImagePath)
if (-not (Test-Path -LiteralPath $ImagePath -PathType Leaf)) {
  [Console]::Error.WriteLine("Windows OCR failed: image file not found at '$ImagePath'.")
  exit 2
}
$engine = $engineType::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
  $available = $engineType::AvailableRecognizerLanguages
  if ($available) {
    $lang = $available | Where-Object { $_.LanguageTag -like 'en*' } | Select-Object -First 1
    if ($null -eq $lang) {
      $lang = $available | Select-Object -First 1
    }
    if ($null -ne $lang) {
      $engine = $engineType::TryCreateFromLanguage($lang)
    }
  }
}
if ($null -eq $engine) {
  [Console]::Error.WriteLine("Windows OCR language pack unavailable: TryCreateFromUserProfileLanguages() returned null and AvailableRecognizerLanguages is empty. Install a Windows OCR language pack or Tesseract.")
  exit 2
}
$fileStream = $null
$stream = $null
$bitmap = $null
try {
  $fileStream = [System.IO.File]::OpenRead($ImagePath)
  $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fileStream)
  $decoder = Resolve-Operation ($decoderType::CreateAsync($stream)) $decoderType
  $bitmap = Resolve-Operation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
  $result = Resolve-Operation ($engine.RecognizeAsync($bitmap)) $resultType
  $result.Lines | ForEach-Object { $_.Text }
} finally {
  if ($null -ne $bitmap) { $bitmap.Dispose() }
  if ($null -ne $stream) { $stream.Dispose() }
  if ($null -ne $fileStream) { $fileStream.Dispose() }
}
