#requires -Version 7.0
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$installer = Join-Path $repo 'installer.ps1'
$template = Join-Path $repo 'config/shell/powershell/profile.ps1'
$fixture = Join-Path ([IO.Path]::GetTempPath()) "dotfiles space ' $([guid]::NewGuid())"
$previousPoshConfig = $env:OH_MY_POSH_CONFIG

function Assert-Equal($Actual, $Expected, [string] $Message) {
    if ($Actual -cne $Expected) {
        throw "$Message : expected <$Expected>, got <$Actual>"
    }
}

try {
    New-Item -ItemType Directory -Path $fixture | Out-Null
    $fixtureRepo = Join-Path $fixture 'repo'
    New-Item -ItemType Directory -Path (Join-Path $fixtureRepo 'config/shell/powershell') | Out-Null
    Copy-Item -LiteralPath $installer -Destination $fixtureRepo
    Copy-Item -LiteralPath $template -Destination (Join-Path $fixtureRepo 'config/shell/powershell')
    $installer = Join-Path $fixtureRepo 'installer.ps1'
    Copy-Item -LiteralPath (Join-Path $repo 'poshthemes') -Destination $fixtureRepo -Recurse
    $template = Join-Path $fixtureRepo 'config/shell/powershell/profile.ps1'
    $target = Join-Path $fixture 'PowerShell/profile.ps1'
    & $installer -ProfilePath $target -WhatIf
    Assert-Equal (Test-Path $target) $false 'WhatIf must not create a profile'
    Assert-Equal (Test-Path (Split-Path $target)) $false 'WhatIf must not create directories'
    & $installer -ProfilePath $target
    $loader = Get-Content -LiteralPath $target -Raw
    & $installer -ProfilePath $target
    Assert-Equal (Get-Content -LiteralPath $target -Raw) $loader 'Reinstall must be idempotent'

    Set-Content -LiteralPath $target -Value '# existing user profile'
    $existing = [IO.File]::ReadAllBytes($target)
    $refused = $false
    try { & $installer -ProfilePath $target } catch { $refused = $true }
    Assert-Equal $refused $true 'Existing profiles must be refused'
    Assert-Equal ([Convert]::ToBase64String([IO.File]::ReadAllBytes($target))) `
        ([Convert]::ToBase64String($existing)) 'Existing profile bytes must survive'

    # Exercise the CMD launcher from outside the checkout, including failure propagation.
    if ($IsWindows) {
        Copy-Item -LiteralPath (Join-Path $repo 'installer.cmd') -Destination $fixtureRepo
        $launcher = Join-Path $fixtureRepo 'installer.cmd'
        $cmdTarget = Join-Path $fixture 'CMD profile/profile.ps1'
        $cmdArgs = '/d /s /c ""{0}" -ProfilePath "{1}" -OhMyPosh' -f $launcher, $cmdTarget
        $preview = Start-Process -FilePath $env:ComSpec -ArgumentList ($cmdArgs + ' -WhatIf"') `
            -WorkingDirectory $fixture -NoNewWindow -Wait -PassThru
        Assert-Equal $preview.ExitCode 0 'CMD preview exit code'
        Assert-Equal (Test-Path (Split-Path $cmdTarget)) $false 'CMD preview must not create directories'

        $install = Start-Process -FilePath $env:ComSpec -ArgumentList ($cmdArgs + '"') `
            -WorkingDirectory $fixture -NoNewWindow -Wait -PassThru
        Assert-Equal $install.ExitCode 0 'CMD install exit code'
        $cmdLoader = Get-Content -LiteralPath $cmdTarget -Raw
        Assert-Equal ($cmdLoader -match ' -OhMyPosh ') $true 'CMD must forward the theme option'

        Set-Content -LiteralPath $cmdTarget -Value '# existing user profile'
        $fail = Start-Process -FilePath $env:ComSpec -ArgumentList ($cmdArgs + '"') `
            -WorkingDirectory $fixture -NoNewWindow -Wait -PassThru
        Assert-Equal $fail.ExitCode 1 'CMD must propagate installer failure'
        Assert-Equal (Get-Content -LiteralPath $cmdTarget) '# existing user profile' 'CMD must preserve existing profiles'
    }

    # Mock optional tools so tests never activate the developer/runner toolchain.
    function mise {
        $global:LASTEXITCODE = 0
        switch ($args -join ' ') {
            'activate pwsh' { 'function Test-MiseActivation { "active" }' }
            'completion powershell' {
                'Register-ArgumentCompleter -Native -CommandName mise -ScriptBlock { param($wordToComplete, $commandAst, $cursorPosition) "mise-completion-probe" }'
            }
            default { throw "Unexpected mise arguments: $args" }
        }
    }
    function Register-ArgumentCompleter {
        param([switch] $Native, [string[]] $CommandName, [scriptblock] $ScriptBlock)
        Assert-Equal $Native.IsPresent $true 'mise must register a native completer'
        Assert-Equal ($CommandName -join ' ') 'mise' 'mise completer command'
        $script:miseCompleter = $ScriptBlock
    }
    function oh-my-posh {
        $script:poshArguments = @($args)
        $global:LASTEXITCODE = 0
        'function Test-PoshActivation { "active" }'
    }
    function zoxide {
        Assert-Equal ($args -join ' ') 'init powershell' 'zoxide initialization arguments'
        $global:LASTEXITCODE = 0
        'function Test-ZoxideActivation { "active" }'
    }
    function Set-PSReadLineOption { }
    function git { $args | ConvertTo-Json -Compress }
    $env:OH_MY_POSH_CONFIG = ''
    $localProfile = Join-Path $fixture 'local.ps1'
    Set-Content -LiteralPath $localProfile -Value 'function gs { "local override" }'
    . ([scriptblock]::Create($loader)) -LocalProfilePath $localProfile
    Assert-Equal $env:DOTFILES_DIR $fixtureRepo 'Loader must handle spaces and quotes in repository paths'
    Assert-Equal (Test-MiseActivation) 'active' 'mise definitions must survive initialization'
    Assert-Equal (& $script:miseCompleter '' $null 5) 'mise-completion-probe' 'mise completer must be registered'
    Assert-Equal (Test-PoshActivation) 'active' 'Prompt definitions must survive initialization'
    Assert-Equal ($script:poshArguments -join ' ') 'init pwsh' 'Oh My Posh uses its default without a theme'
    Assert-Equal (Test-ZoxideActivation) 'active' 'zoxide definitions must survive initialization'
    Assert-Equal (gs) 'local override' 'Local configuration must run last'
    Assert-Equal (gco 'branch with spaces') '["checkout","branch with spaces"]' 'Git argument boundaries'
    Assert-Equal ((Get-Alias gc).Definition) 'Get-Content' 'Native gc alias'
    Assert-Equal ((Get-Alias gp).Definition) 'Get-ItemProperty' 'Native gp alias'
    Assert-Equal ((Get-Alias gl).Definition) 'Get-Location' 'Native gl alias'

    # The option must persist in the loader and select the existing repository theme.
    $poshTarget = Join-Path $fixture 'Posh/profile.ps1'
    & $installer -ProfilePath $poshTarget -OhMyPosh -WhatIf
    Assert-Equal (Test-Path (Split-Path $poshTarget)) $false 'Oh My Posh preview must not create directories'
    & $installer -ProfilePath $poshTarget -OhMyPosh
    $poshLoader = Get-Content -LiteralPath $poshTarget -Raw
    & $installer -ProfilePath $poshTarget -OhMyPosh
    Assert-Equal (Get-Content -LiteralPath $poshTarget -Raw) $poshLoader 'Oh My Posh reinstall must be idempotent'
    . ([scriptblock]::Create($poshLoader)) -LocalProfilePath $localProfile
    Assert-Equal ($script:poshArguments[0..2] -join ' ') 'init pwsh --config' 'Repository theme flag'
    Assert-Equal $script:poshArguments[3] (Join-Path $fixtureRepo 'poshthemes/00_custom_shell.omp.json') 'Repository theme path'

    $script:failedMiseEvaluated = $false
    function mise {
        $global:LASTEXITCODE = 1
        '$script:failedMiseEvaluated = $true'
    }
    $env:OH_MY_POSH_CONFIG = Join-Path $fixture 'shared theme.omp.json'
    . ([scriptblock]::Create($poshLoader)) -LocalProfilePath $localProfile -WarningVariable activationWarnings
    Assert-Equal $script:failedMiseEvaluated $false 'Failed initializer output must not execute'
    Assert-Equal ($activationWarnings -match 'mise' | Measure-Object).Count 2 'Failed activation and completion must warn'
    Assert-Equal $script:poshArguments.Count 4 'Oh My Posh theme path must be a single argument'
    Assert-Equal ($script:poshArguments[0..2] -join ' ') 'init pwsh --config' 'Oh My Posh theme flag'
    Assert-Equal $script:poshArguments[3] $env:OH_MY_POSH_CONFIG 'Oh My Posh receives the configured theme path'
    Assert-Equal (gs) 'local override' 'Failed activation must not stop local configuration'

    # Test absent tools in the same process without depending on runner installations.
    function Get-Command {
        param([string] $Name, $ErrorAction)
        if ($Name -in @('mise', 'oh-my-posh', 'zoxide', 'Set-PSReadLineOption')) { return }
        Microsoft.PowerShell.Core\Get-Command $Name -ErrorAction $ErrorAction
    }
    . $template -LocalProfilePath (Join-Path $fixture 'missing.ps1')
    Assert-Equal (gs) '["status","--short","--branch"]' 'Profile without optional tools'
    Write-Output 'PowerShell profile and installer tests passed'
} finally {
    $env:OH_MY_POSH_CONFIG = $previousPoshConfig
    Remove-Item -LiteralPath $fixture -Recurse -Force
}
