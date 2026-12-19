# Bedrock CLI login helper for IAM users with MFA.
# Prompts for the access key (first run only) and a 6-digit MFA code,
# then exchanges them for MFA-authenticated session credentials and writes
# them to the AWS 'framewise' profile. Re-run when credentials expire.

param(
    [string]$ProfileName = 'framewise',
    [string]$BaseProfile = 'framewise-base',
    [string]$Region = 'ap-south-1',
    [int]$DurationSeconds = 36000
)

$ErrorActionPreference = 'Stop'

function Aws([string[]]$AwsArgs) {
    & aws @AwsArgs 2>&1
    if ($LASTEXITCODE -ne 0) { throw "aws $($AwsArgs -join ' ') failed (exit $LASTEXITCODE)" }
}

# 1. Base long-term credentials (stored under profile framewise-base).
$haveKey = & aws configure get aws_access_key_id --profile $BaseProfile 2>$null
if (-not $haveKey) {
    Write-Host "No base access key for profile '$BaseProfile'."
    Write-Host "Create one in the AWS console: IAM -> Users -> <you> -> Security credentials -> Create access key."
    $keyId = Read-Host 'Access Key ID'
    $sec = Read-Host 'Secret Access Key' -AsSecureString
    $secret = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
        [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    Aws @('configure', 'set', 'aws_access_key_id', $keyId, '--profile', $BaseProfile)
    Aws @('configure', 'set', 'aws_secret_access_key', $secret, '--profile', $BaseProfile)
    $keyId = $null; $secret = $null; $sec = $null
}
Aws @('configure', 'set', 'region', $Region, '--profile', $BaseProfile)
Aws @('configure', 'set', 'output', 'json', '--profile', $BaseProfile)

# 2. Identify the caller and derive the MFA device ARN.
$identJson = Aws @('--profile', $BaseProfile, 'sts', 'get-caller-identity')
$ident = $identJson | ConvertFrom-Json
$arn = [string]$ident.Arn
Write-Host "Signed in as: $arn"

$userName = ($arn -split '/+')[-1]
$accountId = $ident.Account

$mfaSerial = $null
try {
    $mfaJson = Aws @('--profile', $BaseProfile, 'iam', 'list-mfa-devices', '--user-name', $userName)
    $mfa = $mfaJson | ConvertFrom-Json
    if ($mfa.MFADevices.Count -gt 0) { $mfaSerial = $mfa.MFADevices[0].SerialNumber }
} catch {
    Write-Host "Could not list MFA devices (iam:ListMFADevices missing); deriving ARN instead."
}
if (-not $mfaSerial) { $mfaSerial = "arn:aws:iam::${accountId}:mfa/${userName}" }
Write-Host "MFA device: $mfaSerial"

# 3. Exchange for MFA-authenticated session credentials.
$code = Read-Host 'Enter the 6-digit MFA code'
$tokJson = Aws @('--profile', $BaseProfile, 'sts', 'get-session-token',
    '--serial-number', $mfaSerial, '--token-code', $code,
    '--duration-seconds', $DurationSeconds)
$tok = ($tokJson | ConvertFrom-Json).Credentials

Aws @('configure', 'set', 'aws_access_key_id', $tok.AccessKeyId, '--profile', $ProfileName)
Aws @('configure', 'set', 'aws_secret_access_key', $tok.SecretAccessKey, '--profile', $ProfileName)
Aws @('configure', 'set', 'aws_session_token', $tok.SessionToken, '--profile', $ProfileName)
Aws @('configure', 'set', 'region', $Region, '--profile', $ProfileName)
Write-Host ("Session credentials valid until: {0} UTC" -f $tok.Expiration)

# 4. Verify identity and Bedrock access.
Aws @('--profile', $ProfileName, 'sts', 'get-caller-identity') | Out-Null
Write-Host "Caller identity OK."
$models = Aws @('--profile', $ProfileName, 'bedrock', 'list-foundation-models', '--region', $Region)
$modelIds = ($models | ConvertFrom-Json).modelSummaries | ForEach-Object { $_.modelId }
Write-Host ("Bedrock models available in {0}: {1}" -f $Region, ($modelIds -join ', '))
