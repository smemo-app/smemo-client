<#
.SYNOPSIS
  Erzeugt Logo-Assets (PNG + ICO) aus logo\entwurf1.jpg.

.DESCRIPTION
  Erzeugt:
    client\smemo_client\assets\logo.png   (256x256, Fenster-/Taskleisten-Symbol)
    client\smemo_client\assets\smemo.ico  (16, 24, 32, 48, 64, 128, 256 - Verknuepfungen)

  Nur Windows (nutzt System.Drawing, keine Zusatzpakete). Erneut ausfuehren,
  wenn sich das Logo aendert.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\make_icons.ps1
#>
[CmdletBinding()]
param(
    [string]$Source = "",
    [int]$PngSize = 256
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing

$repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if (-not $Source) { $Source = Join-Path $repo "logo\entwurf1.jpg" }
if (-not (Test-Path -LiteralPath $Source)) { throw "Logo nicht gefunden: $Source" }

$assets = Join-Path $repo "client\smemo_client\assets"
New-Item -ItemType Directory -Force -Path $assets | Out-Null

$image = [System.Drawing.Image]::FromFile((Resolve-Path -LiteralPath $Source).Path)
Write-Host ("Vorlage: {0} ({1}x{2})" -f $Source, $image.Width, $image.Height)

function New-SquareBitmap([int]$Size) {
    $bitmap = New-Object System.Drawing.Bitmap($Size, $Size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $graphics.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
    $graphics.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality
    # "cover": Bild formatfuellend zuschneiden (mittig), Rest weiss hinterlegen.
    $scale = [Math]::Max($Size / $image.Width, $Size / $image.Height)
    $width = [int][Math]::Round($image.Width * $scale)
    $height = [int][Math]::Round($image.Height * $scale)
    $graphics.Clear([System.Drawing.Color]::White)
    $graphics.DrawImage($image, [int](($Size - $width) / 2), [int](($Size - $height) / 2), $width, $height)
    $graphics.Dispose()
    return $bitmap
}

# PNG fuer das Fenster-Symbol
$pngPath = Join-Path $assets "logo.png"
$bitmap = New-SquareBitmap $PngSize
$bitmap.Save($pngPath, [System.Drawing.Imaging.ImageFormat]::Png)
$bitmap.Dispose()
Write-Host "PNG:     $pngPath"

# ICO mit mehreren Groessen (PNG-Eintraege, Vista+)
$sizes = @(16, 24, 32, 48, 64, 128, 256)
$blobs = @()
foreach ($size in $sizes) {
    $bitmap = New-SquareBitmap $size
    $stream = New-Object System.IO.MemoryStream
    $bitmap.Save($stream, [System.Drawing.Imaging.ImageFormat]::Png)
    $blobs += , $stream.ToArray()
    $stream.Dispose()
    $bitmap.Dispose()
}

$icoPath = Join-Path $assets "smemo.ico"
$file = [System.IO.File]::Create($icoPath)
$writer = New-Object System.IO.BinaryWriter($file)
$writer.Write([uint16]0)              # reserviert
$writer.Write([uint16]1)              # Typ: Icon
$writer.Write([uint16]$sizes.Count)
$offset = 6 + 16 * $sizes.Count
for ($index = 0; $index -lt $sizes.Count; $index++) {
    $size = $sizes[$index]
    $dimension = if ($size -ge 256) { 0 } else { $size }
    $writer.Write([byte]$dimension)   # Breite
    $writer.Write([byte]$dimension)   # Hoehe
    $writer.Write([byte]0)            # Farbanzahl
    $writer.Write([byte]0)            # reserviert
    $writer.Write([uint16]1)          # Ebenen
    $writer.Write([uint16]32)         # Bit pro Pixel
    $writer.Write([uint32]$blobs[$index].Length)
    $writer.Write([uint32]$offset)
    $offset += $blobs[$index].Length
}
foreach ($blob in $blobs) { $writer.Write($blob) }
$writer.Flush()
$writer.Close()
$file.Close()
Write-Host ("ICO:     {0} ({1} Groessen)" -f $icoPath, $sizes.Count)

$image.Dispose()
Write-Host "Fertig."
