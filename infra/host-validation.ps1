# Dot-source to run the API and Windows Celery worker against the real Compose dependencies.
$composeEnv = ConvertFrom-StringData (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot '.env'))
$env:SF_DATABASE_URL = "postgresql+psycopg://specforge:$($composeEnv.SF_POSTGRES_PASSWORD)@127.0.0.1:15432/specforge"
$env:SF_SIGNING_KEY = $composeEnv.SF_SIGNING_KEY
$env:SF_REDIS_URL = 'redis://127.0.0.1:16379/0'
$env:SF_QDRANT_URL = 'http://127.0.0.1:16333'
$env:SF_TEST_API_URL = 'http://127.0.0.1:8011'
foreach ($name in 'SF_MODEL_API_KEY', 'SF_MODEL_BASE_URL', 'SF_MODEL_NAME') {
    if (-not [Environment]::GetEnvironmentVariable($name) -and $composeEnv.ContainsKey($name)) {
        [Environment]::SetEnvironmentVariable($name, $composeEnv[$name])
    }
}
if (-not $env:SF_WORKSPACE_DIR) {
    $env:SF_WORKSPACE_DIR = Join-Path $PSScriptRoot '../var/host-workspaces'
}
