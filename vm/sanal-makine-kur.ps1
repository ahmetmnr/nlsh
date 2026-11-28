#Requires -Version 5.1
<#
.SYNOPSIS
    Creates a Hyper-V Ubuntu 24.04 desktop VM for testing the nlsh .deb, or removes it (-Remove).

.DESCRIPTION
    Safe to run repeatedly:
      1. Relaunches itself elevated (UAC) when needed.
      2. Enables Hyper-V if it is off, asks before restarting (default: no) and stops.
      3. If the VM already exists it is left untouched; the script only offers to open its console.
      4. Otherwise it checks the "Default Switch" and the ISO (SHA256), creates and starts the VM,
         opens the console and prints the next steps.
    The VM mimics the project's target hardware: 8 GB static RAM, 4 vCPUs, no GPU.
    Messages are English, or Turkish when the Windows display language is Turkish.
    This file contains Turkish characters, so it must stay UTF-8 with BOM for
    Windows PowerShell 5.1.

.PARAMETER Name
    VM name. Default: nlsh-ubuntu.

.PARAMETER IsoPath
    Ubuntu desktop ISO to install from.
    Default: ubuntu-24.04.5.1-desktop-amd64.iso in the current user's Downloads folder.

.PARAMETER IsoSha256
    Expected SHA256 of the ISO.

.PARAMETER Remove
    Deletes the VM and its virtual disk files after the VM name is typed as confirmation.
    Nothing else (the ISO included) is ever deleted.

.PARAMETER KeepOpen
    Waits for Enter before exiting so the window stays readable. Passed by the .cmd launcher
    and by the elevated relaunch.
#>
[CmdletBinding()]
param(
    [string]$Name = 'nlsh-ubuntu',
    [string]$IsoPath = (Join-Path $env:USERPROFILE 'Downloads\ubuntu-24.04.5.1-desktop-amd64.iso'),
    [string]$IsoSha256 = '4da4a0c9035da8e68a59a838674f403f0a54472c78a83b4fb7f78d03588f85a7',
    [switch]$Remove,
    [switch]$KeepOpen
)

$ErrorActionPreference = 'Stop'

# Target hardware of the project.
$VmMemoryBytes = 8GB        # static, dynamic memory off
$VmProcessorCount = 4
$VmDiskBytes = 40GB         # dynamically expanding VHDX
# Fixed ID of the Hyper-V "Default Switch" (Microsoft Virtualization blog); used only as a
# fallback in case the switch name ever differs.
$DefaultSwitchId = 'c08cb7b8-9b3c-408e-8e30-5e16a3aeb444'

# ---------------------------------------------------------------- language

# English by default; Turkish when the Windows display language is Turkish.
$script:Turkish = $false
try { $script:Turkish = ((Get-UICulture).TwoLetterISOLanguageName -eq 'tr') } catch { $script:Turkish = $false }

function L([string]$En, [string]$Tr) {
    # The message in the user's language.
    if ($script:Turkish) { return $Tr }
    return $En
}

# What the script is doing; used in the error line ("... went wrong while <step>").
$script:Step = L 'starting up' 'Başlarken'
$script:ExitCode = 0
$script:NoPause = $false

# ---------------------------------------------------------------- output helpers

function Write-Ok([string]$Text) { Write-Host $Text -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host $Text -ForegroundColor Yellow }
function Write-Fail([string]$Text) { Write-Host $Text -ForegroundColor Red }
function Write-Title([string]$Text) { Write-Host $Text -ForegroundColor Cyan }

function Write-ErrorLine($Record) {
    # One line plus the system message collapsed to one line; never a stack trace.
    $message = ''
    if ($Record -and $Record.Exception) { $message = [string]$Record.Exception.Message }
    $lines = @($message -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    Write-Fail ((L 'ERROR: something went wrong while {0}.' 'HATA: {0} bir sorun çıktı.') -f $script:Step)
    if ($lines.Count -gt 0) {
        Write-Host ((L 'Details: ' 'Ayrıntı: ') + ($lines -join ' ')) -ForegroundColor DarkGray
    }
}

function Read-YesNo([string]$Question, [bool]$Default) {
    if ($Default) {
        $hint = L '(Enter = yes, n = no)' '(Enter = evet, h = hayır)'
    } else {
        $hint = L '(y = yes, Enter = no)' '(e = evet, Enter = hayır)'
    }
    $answer = ([string](Read-Host ('{0} {1}' -f $Question, $hint))).Trim()
    if ($answer -eq '') { return $Default }
    # Both languages' answers are accepted whatever the display language.
    if ($Default) { return (-not ($answer -in @('h', 'hayır', 'hayir', 'n', 'no'))) }
    # Default "no": only an explicit yes counts.
    return ($answer -in @('e', 'evet', 'y', 'yes'))
}

function Get-StateText($State) {
    switch ([string]$State) {
        'Off'     { return (L 'off' 'kapalı') }
        'Running' { return (L 'running' 'çalışıyor') }
        'Saved'   { return (L 'saved' 'kaydedilmiş') }
        'Paused'  { return (L 'paused' 'duraklatılmış') }
        default   { return [string]$State }
    }
}

# ---------------------------------------------------------------- elevation

function Test-IsAdmin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal $identity
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function ConvertTo-QuotedArgument([string]$Value) {
    # Quote one argument per the Windows command-line rules (CommandLineToArgvW):
    # backslashes before a quote are doubled and the quote escaped; trailing backslashes
    # are doubled so they do not escape the closing quote.
    $escaped = [regex]::Replace($Value, '(\\*)"', { param($m) $m.Groups[1].Value + $m.Groups[1].Value + '\"' })
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Start-Elevated {
    # Relaunch this script elevated in a new window. -ExecutionPolicy Bypass affects only
    # that process; the machine's policy is not changed. -IsoPath is passed explicitly, so
    # the elevated process uses the same ISO even if it runs under another account.
    if (-not $PSCommandPath) { throw (L 'The path of the script file was not found.' 'Betik dosyasının yolu bulunamadı.') }
    if ($PSVersionTable.PSEdition -eq 'Core') {
        $exe = Join-Path $PSHOME 'pwsh.exe'
    } else {
        $exe = Join-Path $PSHOME 'powershell.exe'
    }
    $arguments = @(
        '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-File', (ConvertTo-QuotedArgument $PSCommandPath),
        '-Name', (ConvertTo-QuotedArgument $Name),
        '-IsoPath', (ConvertTo-QuotedArgument $IsoPath),
        '-IsoSha256', (ConvertTo-QuotedArgument $IsoSha256),
        '-KeepOpen'
    )
    if ($Remove) { $arguments += '-Remove' }
    # Windows PowerShell 5.1 joins an -ArgumentList array without quoting, so pass one string.
    Start-Process -FilePath $exe -ArgumentList ($arguments -join ' ') -Verb RunAs
}

# ---------------------------------------------------------------- Hyper-V feature

function Get-VMConnectPath { return (Join-Path $env:SystemRoot 'System32\vmconnect.exe') }

function Test-HyperVUsable {
    # The management service, the PowerShell module and vmconnect must all be present.
    $service = Get-Service -Name 'vmms' -ErrorAction SilentlyContinue
    $module = Get-Module -ListAvailable -Name 'Hyper-V'
    $vmconnect = Test-Path -LiteralPath (Get-VMConnectPath)
    return [bool]($service -and $module -and $vmconnect)
}

function Get-HyperVState {
    # Returns 'Ready', 'Incomplete', 'Disabled', 'RestartPending' or 'Missing'.
    $feature = Get-WindowsOptionalFeature -Online -FeatureName 'Microsoft-Hyper-V-All'
    if ($null -eq $feature) { return 'Missing' }
    switch ([string]$feature.State) {
        'Enabled' {
            if (Test-HyperVUsable) { return 'Ready' }
            return 'Incomplete'
        }
        'EnablePending' { return 'RestartPending' }
        default { return 'Disabled' }
    }
}

function Request-Restart {
    # Never restarts without an explicit "yes"; the default answer is no.
    $script:ExitCode = 3010
    Write-Host (L 'The computer has to restart before Hyper-V can be used.' 'Kullanabilmek için bilgisayarın yeniden başlaması gerekiyor.')
    Write-Host (L 'After the restart, run this file (sanal-makine-kur.cmd) again.' 'Yeniden başladıktan sonra bu dosyayı (sanal-makine-kur.cmd) tekrar çalıştırın.')
    Write-Host (L 'Save your open work first.' 'Önce açık işlerinizi kaydedin.')
    if (Read-YesNo (L 'Restart the computer now?' 'Bilgisayar şimdi yeniden başlatılsın mı?') $false) {
        Write-Host (L 'Restarting the computer...' 'Bilgisayar yeniden başlatılıyor...')
        $script:NoPause = $true
        # No -Force: programs with unsaved work may still stop the restart.
        Restart-Computer
    } else {
        Write-Host (L 'Not restarted. Restart the computer yourself when you are ready.' 'Yeniden başlatılmadı. Hazır olduğunuzda bilgisayarı kendiniz yeniden başlatın.')
    }
}

function Enable-HyperV {
    # Returns $true if Hyper-V is usable right away, $false if a restart is needed first.
    $script:Step = L 'enabling Hyper-V' 'Hyper-V açılırken'
    Write-Host (L 'Hyper-V is not enabled; enabling it now (this can take a few minutes)...' 'Hyper-V açık değil; şimdi açılıyor (birkaç dakika sürebilir)...')
    # -All also enables the parent/child features: platform, PowerShell module, vmconnect.
    $result = Enable-WindowsOptionalFeature -Online -FeatureName 'Microsoft-Hyper-V-All' -All -NoRestart
    Write-Ok (L 'Hyper-V enabled.' 'Hyper-V açıldı.')
    if ($result.RestartNeeded -or -not (Test-HyperVUsable)) {
        Request-Restart
        return $false
    }
    return $true
}

function Initialize-HyperV {
    $script:Step = L 'preparing Hyper-V' 'Hyper-V hazırlanırken'
    Import-Module -Name 'Hyper-V'
    $service = Get-Service -Name 'vmms'
    if ([string]$service.Status -ne 'Running') { Start-Service -Name 'vmms' }
}

# ---------------------------------------------------------------- VM helpers

function Get-NamedVM {
    # Hyper-V allows duplicate names, so callers get every match (wrap the call in @()).
    return @(Get-VM | Where-Object { $_.Name -eq $Name })
}

function Find-DefaultSwitch {
    $switch = $null
    try { $switch = Get-VMSwitch -Name 'Default Switch' | Select-Object -First 1 } catch { $switch = $null }
    if (-not $switch) {
        try { $switch = Get-VMSwitch -Id $DefaultSwitchId | Select-Object -First 1 } catch { $switch = $null }
    }
    return $switch
}

function Get-HostSwitchAddress([string]$SwitchName) {
    # Windows' own IPv4 address on the switch; this is the VM's default gateway.
    try {
        $ip = Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias ('vEthernet ({0})' -f $SwitchName) |
            Select-Object -First 1
        if ($ip) { return [string]$ip.IPAddress }
    } catch { }
    return $null
}

function Get-NewVhdPath {
    # The host's default virtual hard disk folder (the one Hyper-V Manager offers).
    $folder = [string](Get-VMHost).VirtualHardDiskPath
    if ([string]::IsNullOrWhiteSpace($folder)) {
        $folder = Join-Path $env:ProgramData 'Microsoft\Windows\Virtual Hard Disks'
    }
    return (Join-Path $folder ($Name + '.vhdx'))
}

function Open-Console {
    $script:Step = L 'opening the console window' 'Konsol penceresi açılırken'
    Start-Process -FilePath (Get-VMConnectPath) -ArgumentList ('localhost ' + (ConvertTo-QuotedArgument $Name))
}

# ---------------------------------------------------------------- ISO check

function Get-Sha256([string]$Path) {
    # Chunked SHA256 with a progress bar. FileShare.ReadWrite: never blocks a running download.
    $activity = L 'Verifying the ISO' 'ISO doğrulanıyor'
    $sha = New-Object System.Security.Cryptography.SHA256CryptoServiceProvider
    $stream = New-Object System.IO.FileStream($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        $buffer = New-Object byte[] (4MB)
        $total = $stream.Length
        $done = 0
        $lastPercent = -1
        while (($read = $stream.Read($buffer, 0, $buffer.Length)) -gt 0) {
            [void]$sha.TransformBlock($buffer, 0, $read, $null, 0)
            $done += $read
            if ($total -gt 0) {
                $percent = [Math]::Min(100, [int][Math]::Floor(100 * $done / $total))
                if ($percent -ne $lastPercent) {
                    Write-Progress -Activity $activity -PercentComplete $percent
                    $lastPercent = $percent
                }
            }
        }
        [void]$sha.TransformFinalBlock($buffer, 0, 0)
        return ([BitConverter]::ToString($sha.Hash) -replace '-', '').ToLowerInvariant()
    } finally {
        $stream.Dispose()
        $sha.Dispose()
        Write-Progress -Activity $activity -Completed
    }
}

function Test-Iso {
    $expected = $IsoSha256.Trim().ToLowerInvariant()
    if ($expected -notmatch '^[0-9a-f]{64}$') {
        Write-Fail (L 'IsoSha256 is not a valid SHA256 value (it must be 64 hexadecimal characters).' 'IsoSha256 geçerli bir SHA256 değeri değil (64 onaltılık karakter olmalı).')
        return $false
    }
    if (-not (Test-Path -LiteralPath $IsoPath -PathType Leaf)) {
        foreach ($suffix in @('.crdownload', '.part', '.partial', '.download')) {
            if (Test-Path -LiteralPath ($IsoPath + $suffix)) {
                Write-Fail (L 'The ISO has not finished downloading yet. When it has, run this file again.' 'ISO henüz inmemiş: indirme sürüyor. Bitince bu dosyayı tekrar çalıştırın.')
                return $false
            }
        }
        Write-Fail ((L 'ISO file not found: {0}' 'ISO dosyası bulunamadı: {0}') -f $IsoPath)
        Write-Host (L 'When the download has finished, run this file again (another location: -IsoPath).' 'İndirme bitince bu dosyayı tekrar çalıştırın (başka bir yer için: -IsoPath).')
        return $false
    }
    $before = Get-Item -LiteralPath $IsoPath
    Write-Host ((L 'Verifying the ISO ({0:N1} GB), this can take a while...' 'ISO doğrulanıyor ({0:N1} GB), biraz sürebilir...') -f ($before.Length / 1GB))
    $actual = Get-Sha256 $IsoPath
    if ($actual -eq $expected) {
        Write-Ok (L 'ISO verified.' 'ISO doğrulandı.')
        return $true
    }
    $after = Get-Item -LiteralPath $IsoPath
    if ($after.Length -ne $before.Length -or $after.LastWriteTime -gt (Get-Date).AddMinutes(-2)) {
        Write-Fail (L 'The ISO still seems to be downloading. When the download has finished, run this file again.' 'ISO hâlâ indiriliyor gibi görünüyor. İndirme bitince bu dosyayı tekrar çalıştırın.')
    } else {
        Write-Fail ((L 'The ISO is not the expected file: incomplete or damaged ({0:N1} GB).' 'ISO beklenen dosya değil: eksik ya da bozuk ({0:N1} GB).') -f ($after.Length / 1GB))
        Write-Host ((L '  Expected SHA256: {0}' '  Beklenen SHA256: {0}') -f $expected)
        Write-Host ((L '  Found SHA256   : {0}' '  Bulunan SHA256 : {0}') -f $actual)
        Write-Host (L 'Download the ISO file again, then run this file again.' 'ISO dosyasını yeniden indirip bu dosyayı tekrar çalıştırın.')
    }
    return $false
}

# ---------------------------------------------------------------- create / show / remove

function Undo-NewVM([string]$VhdPath) {
    # Rolls back only what this run created: a VM with this name and the VHDX did not exist
    # before (both were checked), so anything found now is ours.
    try {
        foreach ($vm in @(Get-NamedVM)) {
            if ([string]$vm.State -ne 'Off') { Stop-VM -VM $vm -TurnOff -Force -Confirm:$false }
            Remove-VM -VM $vm -Force
        }
        if (Test-Path -LiteralPath $VhdPath) { Remove-Item -LiteralPath $VhdPath -Force }
        Write-Warn (L 'The half-created VM was rolled back.' 'Yarım kalan sanal makine geri alındı.')
    } catch {
        Write-Warn (L 'The half-created VM could not be rolled back; you can delete it with "sanal-makine-kur.cmd -Remove".' 'Yarım kalan sanal makine geri alınamadı; "sanal-makine-kur.cmd -Remove" ile silebilirsiniz.')
    }
}

function New-NlshVM($Switch, [string]$VhdPath) {
    Write-Host (L 'Creating the VM...' 'Sanal makine oluşturuluyor...')
    try {
        $script:Step = L 'preparing the disk folder' 'Disk klasörü hazırlanırken'
        $folder = Split-Path -Parent $VhdPath
        if (-not (Test-Path -LiteralPath $folder)) {
            [void](New-Item -ItemType Directory -Path $folder -Force)
        }

        $script:Step = L 'creating the VM' 'Sanal makine oluşturulurken'
        # Generation 2 (UEFI). -NewVHDPath creates a new dynamically expanding VHDX.
        $vm = New-VM -Name $Name -Generation 2 -MemoryStartupBytes $VmMemoryBytes `
            -NewVHDPath $VhdPath -NewVHDSizeBytes $VmDiskBytes -SwitchName $Switch.Name

        $script:Step = L 'setting the memory' 'Bellek ayarlanırken'
        Set-VMMemory -VM $vm -DynamicMemoryEnabled $false -StartupBytes $VmMemoryBytes

        $script:Step = L 'setting the processors' 'İşlemci ayarlanırken'
        Set-VMProcessor -VM $vm -Count $VmProcessorCount

        $script:Step = L 'adding the DVD drive' 'DVD sürücüsü eklenirken'
        $dvd = Add-VMDvdDrive -VM $vm -Path $IsoPath -Passthru

        $script:Step = L 'setting Secure Boot' 'Secure Boot ayarlanırken'
        # Ubuntu's shim is signed by the Microsoft UEFI CA, not by the Windows CA that the
        # default template ("MicrosoftWindows") trusts.
        Set-VMFirmware -VM $vm -EnableSecureBoot On -SecureBootTemplate 'MicrosoftUEFICertificateAuthority'

        $script:Step = L 'setting the boot order' 'Açılış sırası ayarlanırken'
        Set-VMFirmware -VM $vm -FirstBootDevice $dvd

        $script:Step = L 'turning off automatic checkpoints' 'Otomatik denetim noktaları kapatılırken'
        Set-VM -VM $vm -AutomaticCheckpointsEnabled $false

        # Deliberately not done:
        # - No GPU: no GPU partition or DDA device is added (Hyper-V's synthetic video only).
        # - Enhanced session is left as Hyper-V creates it. For a Linux guest it needs
        #   EnhancedSessionTransportType = HvSocket plus xrdp in the guest; a new VM uses the
        #   default transport and stock Ubuntu has no xrdp, so vmconnect shows the plain
        #   console with the real GNOME session. The host-wide Set-VMHost
        #   -EnableEnhancedSessionMode is not touched because it affects every VM.
    } catch {
        $failure = $_
        Undo-NewVM $VhdPath
        throw $failure
    }
    return $vm
}

function Write-CopyHelp($Switch) {
    $distDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'dist'
    $debName = L 'nlsh_<version>_all.deb' 'nlsh_<sürüm>_all.deb'
    if (Test-Path -LiteralPath $distDir) {
        $deb = Get-ChildItem -LiteralPath $distDir -Filter 'nlsh_*_all.deb' |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($deb) { $debName = $deb.Name }
    }
    $address = $null
    if ($Switch) { $address = Get-HostSwitchAddress $Switch.Name }
    if ($address) { $shown = $address } else { $shown = (L '<WINDOWS-ADDRESS>' '<WINDOWS-ADRESİ>') }

    Write-Host ''
    Write-Title (L 'To copy the .deb file into the VM:' '.deb dosyasını sanal makineye almak için:')
    Write-Host (L ' 1. On Windows, open a new PowerShell window and type (keep the window open):' ' 1. Windows''ta yeni bir PowerShell penceresi açıp şunları yazın (pencere açık kalsın):')
    Write-Host ('      cd "{0}"' -f $distDir)
    Write-Host '      python -m http.server 8000'
    Write-Host (L '    If Windows Firewall asks, allow it (tick both "Private" and "Public" networks).' '    Windows Güvenlik Duvarı sorarsa izin verin ("Özel" ve "Ortak" ağların ikisini de işaretleyin).')
    Write-Host (L ' 2. In Ubuntu, open Terminal and type:' ' 2. Ubuntu''da Terminal''i açıp şunu yazın:')
    Write-Host ('      wget http://{0}:8000/{1}' -f $shown, $debName)
    if ($address) {
        Write-Host ((L "    {0} is Windows' address on the Default Switch; it can change when Windows restarts." "    {0}, Windows'un Default Switch üzerindeki adresi; Windows yeniden başlayınca değişebilir.") -f $address)
    }
    Write-Host (L '    In Ubuntu the command "ip route" shows the current address: the one after "default via".' '    Güncel adresi Ubuntu''da "ip route" komutu gösterir: "default via" sonrasındaki adres.')
    Write-Host ((L ' 3. Then continue with the checklist in the README:  sudo apt install ./{0}' ' 3. Sonra README''deki denetim listesine geçin:  sudo apt install ./{0}') -f $debName)
    Write-Host (L '    When you are done, stop the server with Ctrl+C in its window on Windows.' '    Bitince Windows''taki sunucu penceresinde Ctrl+C ile sunucuyu kapatın.')
}

function Write-NextSteps($Switch) {
    Write-Host ''
    Write-Ok ((L 'The VM was created and started: {0}' 'Sanal makine oluşturuldu ve açıldı: {0}') -f $Name)
    Write-Host ((L '  {0} GB memory (static), {1} processors, {2} GB disk, no graphics card, network: {3}' '  {0} GB bellek (sabit), {1} işlemci, {2} GB disk, ekran kartı yok, ağ: {3}') -f `
        ($VmMemoryBytes / 1GB), $VmProcessorCount, ($VmDiskBytes / 1GB), $Switch.Name)
    Write-Host ''
    Write-Title (L 'Next steps (in the window that opened):' 'Sonraki adımlar (açılan pencerede):')
    Write-Host (L ' 1. The Ubuntu installer starts. Choose the language and the keyboard, then choose "Install Ubuntu".' ' 1. Ubuntu kurulumu açılır. Dili ve klavyeyi seçin, sonra "Install Ubuntu" seçeneğini seçin.')
    Write-Host (L ' 2. At the disk step choose "Erase disk and install Ubuntu".' ' 2. Disk adımında "Erase disk and install Ubuntu" seçin.')
    Write-Host (L '    This erases only the VM''s own disk; it does not touch Windows or your files.' '    Bu yalnızca sanal makinenin kendi diskini siler; Windows''a ve dosyalarınıza dokunmaz.')
    Write-Host (L ' 3. When the installation finishes, press "Restart now". If it says "Remove the installation medium", press Enter.' ' 3. Kurulum bitince "Restart now" düğmesine basın. "Remove the installation medium" yazarsa Enter''a basın.')
    Write-Host (L '    If the installer comes back after the restart: in the window''s menu Media > DVD Drive > Eject, then Action > Reset.' '    Yeniden başlayınca yine kurulum ekranı gelirse: pencerenin menüsünden Media > DVD Drive > Eject, sonra Action > Reset.')
    Write-Host (L ' 4. When Ubuntu starts, log in, open Terminal and type:' ' 4. Ubuntu açılınca giriş yapın, Terminal''i açın ve şunu yazın:')
    Write-Host '      echo $XDG_SESSION_TYPE'
    Write-Host (L '    The output must be "wayland".' '    Çıktı "wayland" olmalı.')
    Write-CopyHelp $Switch
}

function Show-ExistingVM($VM) {
    Write-Warn ((L "A VM named '{0}' already exists (state: {1}). It was left untouched." "'{0}' adlı sanal makine zaten var (durumu: {1}). Ona dokunulmadı.") -f $Name, (Get-StateText $VM.State))
    if (Read-YesNo (L 'Open the console window?' 'Konsol penceresi açılsın mı?') $true) {
        Open-Console
        if ([string]$VM.State -ne 'Running') {
            Write-Host (L 'The VM is not running: press the "Start" button in the window that opened.' 'Makine çalışmıyor: açılan pencerede "Start" ("Başlat") düğmesine basın.')
        }
    }
    Write-CopyHelp (Find-DefaultSwitch)
    Write-Host ''
    Write-Host (L 'To delete it and start over, in a command window:' 'Silip baştan kurmak için bir komut penceresinde:')
    Write-Host ('      "{0}" -Remove' -f (Join-Path $PSScriptRoot 'sanal-makine-kur.cmd'))
}

function Get-VMDiskFiles($VM) {
    # Virtual disk files of the VM and of its checkpoints, including differencing-disk parents.
    $drives = @(Get-VMHardDiskDrive -VM $VM)
    foreach ($snapshot in @(Get-VMSnapshot -VMName $VM.Name)) {
        $drives += @(Get-VMHardDiskDrive -VMSnapshot $snapshot)
    }
    $files = New-Object System.Collections.Generic.List[string]
    foreach ($drive in $drives) {
        $path = [string]$drive.Path
        while ($path) {
            $isDiskFile = [IO.Path]::GetExtension($path) -in @('.vhdx', '.avhdx', '.vhd', '.avhd')
            if ($isDiskFile -and -not $files.Contains($path) -and (Test-Path -LiteralPath $path -PathType Leaf)) {
                $files.Add($path)
            }
            $parent = $null
            if ($isDiskFile) {
                try { $parent = [string](Get-VHD -Path $path).ParentPath } catch { $parent = $null }
            }
            $path = $parent
        }
    }
    return $files.ToArray()
}

function Remove-DiskFile([string]$Path) {
    # Hyper-V may still hold the file briefly after Remove-VM (checkpoint merge); retry ~2 min.
    for ($i = 0; $i -lt 60; $i++) {
        if (-not (Test-Path -LiteralPath $Path)) { return $true }
        try {
            Remove-Item -LiteralPath $Path -Force
            return $true
        } catch {
            Start-Sleep -Seconds 2
        }
    }
    Write-Warn ((L 'Could not delete (still in use): {0}' 'Silinemedi (hâlâ kullanımda): {0}') -f $Path)
    return $false
}

function Remove-NlshVM {
    $script:Step = L 'looking for the VM' 'Sanal makine aranırken'
    $found = @(Get-NamedVM)
    if ($found.Count -eq 0) {
        Write-Host ((L "There is no VM named '{0}'; nothing to delete." "'{0}' adlı bir sanal makine yok; silinecek bir şey yok.") -f $Name)
        return
    }
    if ($found.Count -gt 1) {
        Write-Fail ((L "There is more than one VM named '{0}'; it is not clear which one to delete. Nothing was deleted." "'{0}' adlı birden fazla sanal makine var; hangisinin silineceği belli değil. Hiçbir şey silinmedi.") -f $Name)
        $script:ExitCode = 1
        return
    }
    $vm = $found[0]
    $disks = @(Get-VMDiskFiles $vm)

    Write-Warn (L 'These will be deleted permanently:' 'Şunlar kalıcı olarak silinecek:')
    Write-Host ((L '  VM: {0} (state: {1})' '  Sanal makine: {0} (durumu: {1})') -f $Name, (Get-StateText $vm.State))
    foreach ($disk in $disks) { Write-Host ((L '  Disk file: {0}' '  Disk dosyası: {0}') -f $disk) }
    Write-Host (L 'The ISO file and everything else are left alone.' 'ISO dosyasına ve başka hiçbir şeye dokunulmaz.')
    $typed = ([string](Read-Host ((L 'Type the VM name ({0}) to confirm, or press Enter to cancel' 'Onaylamak için sanal makinenin adını yazın ({0}); vazgeçmek için Enter') -f $Name))).Trim()
    if ($typed -cne $Name) {
        Write-Host (L 'The name did not match; nothing was deleted.' 'Ad eşleşmedi; hiçbir şey silinmedi.')
        $script:ExitCode = 1
        return
    }

    $script:Step = L 'deleting the VM' 'Sanal makine silinirken'
    $vm = Get-VM -Id $vm.Id
    if (@('Off', 'Saved') -notcontains [string]$vm.State) {
        Stop-VM -VM $vm -TurnOff -Force -Confirm:$false
    }
    # Remove-VM deletes the configuration only; the disk files are deleted below.
    Remove-VM -VM $vm -Force

    $script:Step = L 'deleting the disk files' 'Disk dosyaları silinirken'
    $allRemoved = $true
    foreach ($disk in $disks) {
        if (-not (Remove-DiskFile $disk)) { $allRemoved = $false }
    }
    if ($allRemoved) {
        Write-Ok ((L "'{0}' and its disk files were deleted." "'{0}' ve disk dosyaları silindi.") -f $Name)
    } else {
        Write-Warn ((L "'{0}' was deleted; the file(s) above remain, you can delete them by hand later." "'{0}' silindi; yukarıdaki dosya(lar) kaldı, sonra elle silebilirsiniz.") -f $Name)
        $script:ExitCode = 1
    }
}

# ---------------------------------------------------------------- main

function Invoke-Main {
    if ([string]::IsNullOrWhiteSpace($Name) -or $Name.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0) {
        Write-Fail ((L "Invalid VM name: '{0}'" "Geçersiz sanal makine adı: '{0}'") -f $Name)
        $script:ExitCode = 1
        return
    }

    if (-not (Test-IsAdmin)) {
        Write-Host (L 'Asking for administrator rights (UAC)...' 'Yönetici izni isteniyor (UAC)...')
        try {
            Start-Elevated
            # The elevated window takes over; this one closes.
            $script:NoPause = $true
        } catch {
            Write-Fail (L 'Administrator rights were not granted; nothing was changed.' 'Yönetici izni alınamadı; hiçbir şey değiştirilmedi.')
            Write-Host (L 'Run the file again and answer "Yes" in the permission window.' 'Dosyayı yeniden çalıştırıp izin penceresinde "Evet" deyin.')
            $script:ExitCode = 1
        }
        return
    }

    $script:Step = L 'checking Hyper-V' 'Hyper-V denetlenirken'
    Write-Host (L 'Checking Hyper-V...' 'Hyper-V denetleniyor...')
    $state = Get-HyperVState

    if ($Remove) {
        if ($state -ne 'Ready') {
            Write-Host (L 'Hyper-V is not enabled; there is no VM to delete.' 'Hyper-V açık değil; silinecek bir sanal makine yok.')
            return
        }
        Initialize-HyperV
        Remove-NlshVM
        return
    }

    switch ($state) {
        'Missing' {
            Write-Fail (L 'This Windows has no Hyper-V feature (Windows 11 Pro or Enterprise is required).' 'Bu Windows''ta Hyper-V özelliği bulunamadı (Windows 11 Pro ya da Enterprise gerekir).')
            $script:ExitCode = 1
            return
        }
        'RestartPending' {
            Write-Warn (L 'Hyper-V has been enabled, but the computer has not been restarted yet.' 'Hyper-V açılmış ama bilgisayar henüz yeniden başlatılmamış.')
            Request-Restart
            return
        }
        'Ready' { }
        default {
            if (-not (Enable-HyperV)) { return }
        }
    }

    Initialize-HyperV

    $script:Step = L 'reading the VMs' 'Sanal makineler okunurken'
    $existing = @(Get-NamedVM)
    if ($existing.Count -gt 1) {
        Write-Fail ((L "There is more than one VM named '{0}'; none of them was touched." "'{0}' adlı birden fazla sanal makine var; hiçbirine dokunulmadı.") -f $Name)
        $script:ExitCode = 1
        return
    }
    if ($existing.Count -eq 1) {
        Show-ExistingVM $existing[0]
        return
    }

    $script:Step = L 'checking the network' 'Ağ denetlenirken'
    $switch = Find-DefaultSwitch
    if (-not $switch) {
        Write-Fail (L 'Hyper-V''s "Default Switch" network was not found; the VM cannot connect to the network.' 'Hyper-V''nin "Default Switch" ağı bulunamadı; sanal makine ağa bağlanamaz.')
        Write-Host (L 'Windows creates this network by itself. Restart the computer and run this file again.' 'Windows bu ağı kendisi kurar. Bilgisayarı yeniden başlatıp bu dosyayı tekrar çalıştırın.')
        $script:ExitCode = 1
        return
    }

    $script:Step = L 'choosing the disk path' 'Disk yolu belirlenirken'
    $vhdPath = Get-NewVhdPath
    if (Test-Path -LiteralPath $vhdPath) {
        Write-Fail ((L 'A disk file with this name already exists: {0}' 'Bu adla bir disk dosyası zaten var: {0}') -f $vhdPath)
        Write-Host (L 'It was left alone because it may belong to something else. If you are sure it is unused, delete it and run this again.' 'Başka bir şeye ait olabileceği için dokunulmadı. Kullanılmadığından eminseniz silip tekrar çalıştırın.')
        $script:ExitCode = 1
        return
    }

    $script:Step = L 'verifying the ISO' 'ISO doğrulanırken'
    if (-not (Test-Iso)) {
        $script:ExitCode = 1
        return
    }

    $vm = New-NlshVM $switch $vhdPath

    $script:Step = L 'starting the VM' 'Sanal makine başlatılırken'
    try {
        Start-VM -VM $vm
    } catch {
        Write-ErrorLine $_
        Write-Host (L 'The VM was created but could not be started. Run this file again, open the console and press "Start".' 'Sanal makine oluşturuldu ama başlatılamadı. Bu dosyayı tekrar çalıştırıp konsolu açın ve "Start" düğmesine basın.')
        $script:ExitCode = 1
        return
    }
    Open-Console
    Write-NextSteps $switch
}

function Invoke-Script {
    try {
        Invoke-Main
    } catch {
        Write-ErrorLine $_
        $script:ExitCode = 1
    } finally {
        if ($KeepOpen -and -not $script:NoPause) {
            Write-Host ''
            [void](Read-Host (L 'Press Enter to close this window' 'Pencereyi kapatmak için Enter tuşuna basın'))
        }
    }
}

# ---------------------------------------------------------------- entry point
Invoke-Script
exit $script:ExitCode
