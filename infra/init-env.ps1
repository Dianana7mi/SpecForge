$path = Join-Path $PSScriptRoot '.env'
if (Test-Path -LiteralPath $path) {
    throw 'infra/.env already exists.'
}
$password = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
$signingKey = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
New-Item -ItemType File -Path $path -ErrorAction Stop | Out-Null
Set-Content -LiteralPath $path -Encoding ascii -Value "SF_POSTGRES_PASSWORD=$password", "SF_SIGNING_KEY=$signingKey"

