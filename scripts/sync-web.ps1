$root = Split-Path -Parent $PSScriptRoot
$www = Join-Path $root 'www'
$androidPublic = Join-Path $root 'android\app\src\main\assets\public'
$files = @(
  'index.html',
  'Login.html',
  'Script.js',
  'login.js',
  'style.css',
  'login.css',
  'motionBridge.js'
)

foreach ($file in $files) {
  Copy-Item -LiteralPath (Join-Path $root $file) -Destination (Join-Path $www $file) -Force
  Copy-Item -LiteralPath (Join-Path $root $file) -Destination (Join-Path $androidPublic $file) -Force
}

Copy-Item -LiteralPath (Join-Path $root 'img\LogoFinal.jpg') -Destination (Join-Path $www 'img\LogoFinal.jpg') -Force
Copy-Item -LiteralPath (Join-Path $root 'img\LogoFinal.jpg') -Destination (Join-Path $androidPublic 'img\LogoFinal.jpg') -Force
Write-Output 'Frontend sincronizado a www/ y android assets/public.'
