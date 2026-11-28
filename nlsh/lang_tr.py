"""Turkish catalogue: English message -> Turkish (see nlsh/i18n.py).

Each section belongs to a group of modules; keep entries in the section of the
module that uses them. tests/test_i18n.py fails on a missing, stale or duplicate
entry and on placeholders that differ from the English message.
"""

NAME = "Turkish"

MESSAGES = {
    # --- core: i18n, cli.py, shell/nlsh.bash (via shell-env), prompts, suggest, explain,
    # --- broker, service, client, safety, config, ui ---
    "y|yes": "e|evet",
    'Cannot reach the model server ({url}): is Ollama running? To set it up and check: nlsh setup':
        'Model sunucusuna bağlanılamadı ({url}): Ollama çalışıyor mu? Kurulum ve denetim için: nlsh setup',
    "The model did not answer within {seconds} seconds. The model may be too big or the server busy; you can raise the 'timeout' setting.":
        "Model {seconds} saniye içinde yanıt vermedi. Model çok büyük olabilir veya sunucu meşgul; 'timeout' ayarını artırabilirsiniz.",
    'The model is not installed: {name}. To download it: nlsh setup (or ollama pull {name})':
        'Model kurulu değil: {name}. İndirmek için: nlsh setup (ya da ollama pull {name})',
    "Endpoint not found ({url}/chat/completions). The 'endpoint' setting must end in .../v1 (e.g. http://localhost:11434/v1).":
        "Uç nokta bulunamadı ({url}/chat/completions). 'endpoint' ayarı .../v1 ile bitmeli (ör. http://localhost:11434/v1).",
    "The model server refused the request (authorisation). Check the 'api_key' setting.":
        "Model sunucusu isteği reddetti (yetki). 'api_key' ayarını kontrol edin.",
    'The model server returned an error (HTTP {code}): {detail}':
        'Model sunucusu hata döndürdü (HTTP {code}): {detail}',
    "The model server's answer has no 'choices' field.":
        "Model sunucusunun yanıtında beklenen 'choices' alanı yok.",
    'Lost the connection to the model server ({url}): {error}':
        'Model sunucusuyla bağlantı koptu ({url}): {error}',
    'The model server did not accept the warm-up request.': 'Model sunucusu ısıtma isteğini kabul etmedi.',
    "'endpoint' is the http address of the model server; for the level 2 service (nlshd) use the 'socket' and 'daemon' settings.":
        "'endpoint' model sunucusunun http adresidir; seviye 2 servis (nlshd) için 'socket' ve 'daemon' ayarlarını kullanın.",
    "Invalid 'endpoint' setting: {value} (expected http://...).":
        "Geçersiz 'endpoint' ayarı: {value} (http://... bekleniyordu).",
    'The model server sent an answer that could not be understood ({url}).':
        'Model sunucusundan anlaşılmayan yanıt geldi ({url}).',
    'rm -r: permanently deletes folders with everything in them (no trash).':
        'rm -r: klasörleri içindekilerle birlikte kalıcı olarak siler (çöp kutusu yok).',
    'rm: targets the whole root, home or current directory!':
        'rm: kök, ev veya geçerli dizinin tamamını hedefliyor!',
    'rm -f: deletes without asking.': 'rm -f: onay sormadan siler.',
    'Destroys data beyond recovery.': 'Verileri geri getirilemez şekilde yok eder.',
    'Formats a disk/partition: all data on it is erased.':
        'Diski/bölümü biçimlendirir: üzerindeki tüm veriler silinir.',
    'Changes disk partitions: data may be lost.': 'Disk bölümlerini değiştirir: veri kaybına yol açabilir.',
    "dd: writes raw data to the target; a wrong 'of=' can wipe a whole disk.":
        "dd: hedefe ham veri yazar; yanlış 'of=' tüm diski silebilir.",
    'Writes directly to a device file (/dev/...).': 'Doğrudan bir aygıt dosyasına (/dev/...) yazar.',
    'Runs a script downloaded from the internet directly.':
        'İnternetten indirilen bir betiği doğrudan çalıştırır.',
    'Changes permissions/ownership of system directories recursively; the system may break.':
        'Sistem dizinlerinin izinlerini/sahipliğini toplu değiştirir; sistem bozulabilir.',
    'chmod 777: makes the file writable by everyone.': 'chmod 777: dosyayı herkes için yazılabilir yapar.',
    'Fork bomb: locks up the system.': 'Çatal bombası: sistemi kilitler.',
    'find deletes the files it finds.': 'find bulduğu dosyaları siler.',
    'Destroys the file by moving it to /dev/null.': "Dosyayı /dev/null'a taşıyarak yok eder.",
    'Irreversible git operation: uncommitted or remote changes may be lost.':
        'Geri alınamayan git işlemi: kaydedilmemiş/uzak değişiklikler kaybolabilir.',
    'Deletes all scheduled (cron) jobs.': 'Tüm zamanlanmış (cron) görevleri siler.',
    'Deletes or disables the firewall rules.': 'Güvenlik duvarı kurallarını siler veya kapatır.',
    'Overwrites an important configuration file (its content is lost).':
        'Önemli bir yapılandırma dosyasının üzerine yazar (içeriği silinir).',
    'Truncates file contents.': 'Dosya içeriğini keser.',
    'Shuts down, restarts or suspends the system.': 'Sistemi kapatır, yeniden başlatır veya uyku moduna alır.',
    'Kills processes (unsaved data may be lost).':
        'Süreçleri sonlandırır (kaydedilmemiş veriler kaybolabilir).',
    'Removes packages.': 'Paket kaldırır.',
    'Stops or disables a system service.': 'Bir sistem servisini durdurur/devre dışı bırakır.',
    'Deletes a user or group.': 'Kullanıcı veya grup siler.',
    'Deletes the command history.': 'Komut geçmişini siler.',
    'Runs with administrator (root) privileges.': 'Yönetici (root) yetkisiyle çalışır.',
    'Python 3.11+ is needed; the configuration file was ignored.':
        'Python 3.11+ gerekli; yapılandırma dosyası yok sayıldı.',
    'Cannot read the configuration file ({path}): {error}': 'Yapılandırma dosyası okunamadı ({path}): {error}',
    'Unknown setting ignored{where}: {key}': 'Bilinmeyen ayar yok sayıldı{where}: {key}',
    'Invalid value ignored{where}: {key} = {value}': 'Geçersiz değer yok sayıldı{where}: {key} = {value}',
    'Invalid environment variable ignored: {name}={value}':
        'Geçersiz ortam değişkeni yok sayıldı: {name}={value}',
    'Lost the connection to nlshd; it is not known whether the action was done.':
        'nlshd ile bağlantı koptu; eylemin yapılıp yapılmadığı bilinmiyor.',
    'Lost the connection to nlshd (daemon = "on").': 'nlshd ile bağlantı koptu (daemon = "on").',
    'nlshd did not answer within {seconds} seconds.': 'nlshd {seconds} saniye içinde yanıt vermedi.',
    'unknown error': 'bilinmeyen hata',
    'frontend': 'ön yüz',
    'Cannot connect to nlshd ({socket}): {error}. Service: systemctl --user start nlshd.socket':
        "nlshd'ye bağlanılamadı ({socket}): {error}. Servis: systemctl --user start nlshd.socket",
    "I can't do that: this request does not match any of the defined desktop actions (list: nlsh actions).":
        'Bunu yapamam: bu istek tanımlı masaüstü eylemlerinden birine uymuyor (liste için: nlsh actions).',
    'The request must be a JSON object.': 'İstek bir JSON nesnesi olmalı.',
    'Unsupported protocol version: {got} (nlshd {version} expects version {protocol}).':
        'Desteklenmeyen protokol sürümü: {got} (nlshd {version} sürüm {protocol} bekliyor).',
    'Unknown request: {op}.': 'Bilinmeyen istek: {op}.',
    'unexpected error: {kind}: {error}': 'beklenmeyen hata: {kind}: {error}',
    "'settings' must be an object.": "'settings' bir nesne olmalı.",
    'nlshd uses another model server ({endpoint}).': 'nlshd başka bir model sunucusu kullanıyor ({endpoint}).',
    'Invalid setting: {key}': 'Geçersiz ayar: {key}',
    "'{key}' must be text.": "'{key}' metin olmalı.",
    "'{key}' is empty.": "'{key}' boş.",
    "'{key}' is too long (at most {limit} characters).": "'{key}' çok uzun (en fazla {limit} karakter).",
    "I can't do that: the model's answer could not be understood.":
        'Bunu yapamam: modelin yanıtı anlaşılamadı.',
    "I can't do that: {reason}": 'Bunu yapamam: {reason}',
    'This action needs confirmation: {preview}': 'Bu eylem onay gerektiriyor: {preview}',
    'Dry run: nothing was run.': 'Deneme: hiçbir şey çalıştırılmadı.',
    'The action failed: {error}': 'Eylem başarısız oldu: {error}',
    '{n} file was skipped because it is already there: {names}.':
        '{n} dosya hedefte zaten olduğu için atlandı: {names}.',
    'This suggestion is no longer valid (it expired or was already used); write the request again.':
        'Bu öneri artık geçerli değil (süresi doldu veya zaten kullanıldı); isteği yeniden yazın.',
    'Shows the current time.': 'Şu anki saati gösterir.',
    'Shows the lines containing TODO with their line numbers.':
        'TODO içeren satırları satır numarasıyla gösterir.',
    'This is not a job for a shell command.': 'Bu, bir kabuk komutuyla yapılabilecek bir iş değil.',
    'nlsh (short name: ai) - natural language for the shell and the desktop\n\nUsage:\n  ai <request...>                 If the request is one of the desktop actions, do it\n                                  (like "ai do"); otherwise put a shell command for it\n                                  on your prompt (auto_action = false: always a command)\n  ai do [--dry-run] [--json] "<request>"\n                                  Only desktop actions: preview, confirmation for the\n                                  risky ones, then run (--dry-run: only show what would run)\n  ai suggest [options] -- <request...>\n                                  Only a shell command, never an action (for scripts)\n        --print                   Print the command on standard output (default)\n        --pending FILE            Write the command to FILE (shell integration)\n        --json                    Print the whole result as JSON\n        --timing                  Show how long each stage took\n        --pipeline two-call|single, --model NAME   Change a setting for this run\n  ai voice [--dry-run] [--file F.wav] [--lang auto|en|tr] [--transcribe]\n                                  Say the request: Enter starts, Enter (or a pause) stops.\n                                  What was heard is shown, then handled like ai <request>\n                                  (--file: a recording instead of the microphone;\n                                  --transcribe: only print what was heard). Alias: listen\n  ai voice setup [--yes] [--model NAME]\n                                  Download the speech engine and model (asks first)\n  ai actions [--json]             List the desktop actions\n  ai undo [--dry-run] [--json]    Undo the most recent action that can be undone\n  ai history [--json]             The last actions, and which ones can be undone\n  ai window                       One-line desktop window (GTK 4; tkinter on Windows)\n  ai shortcut install [--binding KEY] | remove | status\n                                  Keyboard shortcut for the window: GNOME, or a Start-menu\n                                  shortcut on Windows (default <Control><Alt>space)\n  ai explain --cmd COMMAND --status CODE [--stderr-file F | --pane-file F | --output-file F]\n                                  Explain why a command returned a non-zero exit code\n  ai check -- <command>           Safety warnings for a command\n  ai doctor                       Check the installation and the model connection\n  ai config                       Show the current settings\n  ai setup [--yes]                Check Ollama and the model, download the model (asks\n                                  first), turn on the shortcut and the shell integration\n  ai setup --undo                 Remove this user\'s shortcut and ~/.bashrc block\n  ai setup --first-login          (package) Runs once by itself at the first login\n  ai cache-clear                  Delete the man page cache\n  ai daemon [--foreground] [--socket PATH] [--idle-exit SEC]\n                                  Run the nlshd service (normally started by systemd)\n  ai help | ai version\n\nIn the shell (bash, and PowerShell on Windows): type a sentence and press Enter for\na command (never an action); Alt+Enter (PowerShell also Ctrl+Alt+Enter) rewrites the\nline in place. After a command that failed, `why` explains it.\n':
        'nlsh (kısa adı: ai) - kabuk ve masaüstü için doğal dil\n\nKullanım:\n  ai <istek...>                   İstek masaüstü eylemlerinden biriyse onu yapar ("ai do"\n                                  gibi); değilse onun için bir kabuk komutunu isteminize\n                                  koyar (auto_action = false: her zaman komut)\n  ai do [--dry-run] [--json] "<istek>"\n                                  Yalnızca masaüstü eylemleri: önizleme, riskli olanlarda\n                                  onay, sonra çalıştırma (--dry-run: yalnızca ne çalışacağını gösterir)\n  ai suggest [seçenekler] -- <istek...>\n                                  Yalnızca kabuk komutu, asla eylem değil (betikler için)\n        --print                   Komutu standart çıktıya yazar (varsayılan)\n        --pending DOSYA           Komutu DOSYA\'ya yazar (kabuk entegrasyonu için)\n        --json                    Tüm sonucu JSON olarak yazar\n        --timing                  Aşama sürelerini gösterir\n        --pipeline two-call|single, --model AD   Ayarı bu çalıştırma için değiştirir\n  ai voice [--dry-run] [--file F.wav] [--lang auto|en|tr] [--transcribe]\n                                  İsteği söyleyin: Enter başlatır, Enter (ya da bir duraklama)\n                                  bitirir. Duyulan gösterilir, sonra ai <istek> gibi işlenir\n                                  (--file: mikrofon yerine bir kayıt; --transcribe: yalnızca\n                                  duyulanı yazar). Diğer adları: listen, dinle\n  ai voice setup [--yes] [--model AD]\n                                  Konuşma motorunu ve modelini indirir (önce sorar)\n  ai actions [--json]             Masaüstü eylemlerinin listesi\n  ai undo [--dry-run] [--json]    Geri alınabilen en son eylemi geri alır\n  ai history [--json]             Son eylemler ve hangilerinin geri alınabileceği\n  ai window                       Tek satırlık masaüstü penceresi (GTK 4; Windows\'ta tkinter)\n  ai shortcut install [--binding TUŞ] | remove | status\n                                  Pencere için klavye kısayolu: GNOME ya da Windows\'ta Başlat\n                                  menüsü kısayolu (varsayılan <Control><Alt>space)\n  ai explain --cmd KOMUT --status KOD [--stderr-file D | --pane-file D | --output-file D]\n                                  Bir komutun neden sıfır dışı çıkış koduyla döndüğünü açıklar\n  ai check -- <komut>             Komut için güvenlik uyarılarını gösterir\n  ai doctor                       Kurulumu ve model bağlantısını denetler\n  ai config                       Geçerli ayarları gösterir\n  ai setup [--yes]                Ollama ve modeli denetler, modeli (sorarak) indirir,\n                                  kısayolu ve kabuk entegrasyonunu açar\n  ai setup --undo                 Bu kullanıcının kısayolunu ve ~/.bashrc bloğunu kaldırır\n  ai setup --first-login          (paket) İlk oturumda bir kez, kendiliğinden çalışır\n  ai cache-clear                  man önbelleğini siler\n  ai daemon [--foreground] [--socket YOL] [--idle-exit SN]\n                                  nlshd servisini çalıştırır (normalde systemd başlatır)\n  ai help | ai version\n\nTürkçe adlar da çalışır: yap (do), pencere (window), neden (why), yardım (help),\nsürüm (version), shortcut kur | kaldır | durum.\n\nKabukta (bash, Windows\'ta PowerShell): cümleyi yazıp Enter\'a basın, komut gelir\n(asla eylem değil); Alt+Enter (PowerShell\'de Ctrl+Alt+Enter da) satırı yerinde\nkomuta çevirir. Başarısız olan bir komuttan sonra `neden` (ya da `why`) açıklar.\n',
    '{option} needs a value': '{option} bir değer bekliyor',
    'unknown option: {option}': 'bilinmeyen seçenek: {option}',
    'invalid value: {key} = {value}': 'geçersiz değer: {key} = {value}',
    'WARNING: {message}': 'UYARI: {message}',
    'Caution: {message}': 'Dikkat: {message}',
    'action selection': 'eylem seçimi',
    'plan': 'plan',
    'man': 'man',
    'generation': 'üretim',
    'retry': 'yeniden',
    'total': 'toplam',
    '{stage} {seconds} s': '{stage} {seconds} sn',
    'time: {stages}': 'süre: {stages}',
    'the request is empty': 'istek metni boş',
    'The model did not suggest a command.': 'Model bir komut önermedi.',
    'Could not turn this into a command: {reason}': 'Bunu bir komuta çeviremedim: {reason}',
    'the command returned exit code {status}. To explain it: {why}':
        'komut çıkış kodu {status} ile döndü. Açıklama için: {why}',
    'why': 'neden',
    '--cmd is required': '--cmd gerekli',
    'preparing an explanation…': 'açıklama hazırlanıyor…',
    "(without the command's output: a guess from the command and its exit code only)":
        '(komutun çıktısı olmadan, yalnızca komut ve çıkış koduna göre tahmin)',
    'Cause: ': 'Şu yüzden oldu: ',
    'Try: ': 'Şunu deneyin: ',
    'The model gave no explanation.': 'Model bir açıklama üretemedi.',
    'present': 'var',
    'missing': 'yok',
    '# system-wide settings: {path} ({state})': '# sistem geneli ayarlar: {path} ({state})',
    '# user settings:        {path} ({state})': '# kullanıcı ayarları:   {path} ({state})',
    '# precedence: NLSH_* environment variable > user file > system file > built-in default':
        '# öncelik: NLSH_* ortam değişkeni > kullanıcı dosyası > sistem dosyası > yerleşik varsayılan',
    '# warning: {problem}': '# uyarı: {problem}',
    'Cache deleted: {path}': 'Önbellek silindi: {path}',
    'bash 4.4 or newer is needed (this shell: %s); shell integration not loaded.':
        'bash 4.4 veya üstü gerekli (bu kabuk: %s); entegrasyon yüklenmedi.',
    'cannot create a safe runtime directory (%s); shell integration not loaded.':
        'güvenli çalışma dizini oluşturulamadı (%s); entegrasyon yüklenmedi.',
    '%s: command not found': '%s: komut bulunamadı',
    'the command returned exit code %s. To explain it: %s': 'komut çıkış kodu %s ile döndü. Açıklama için: %s',
    'the command returned exit code %s.': 'komut çıkış kodu %s ile döndü.',
    'the suggested command could not be put on the command line: %s':
        'önerilen komut satıra yerleştirilemedi: %s',
    'nothing to explain (no command returned a non-zero exit code).':
        'açıklanacak bir komut yok (sıfır dışı çıkış koduyla dönen komut olmadı).',
    'command to explain (exit code %s):': 'açıklanacak komut (çıkış kodu %s):',
    'run the command again to see its output? [y/N] ':
        'çıktısını görmek için komut yeniden çalıştırılsın mı? [e/H] ',
    '  (needs confirmation)': '  (onay gerekir)',
    'What would run (dry run, nothing was done):': 'Çalıştırılacaklar (deneme, hiçbir şey yapılmadı):',
    'Do you confirm? [y/N] ': 'Onaylıyor musunuz? [e/H] ',
    'Cancelled; nothing was done.': 'Vazgeçildi; hiçbir şey yapılmadı.',
    'working…': 'yapılıyor…',
    'the request is empty (e.g. ai do "turn on dark mode")': 'istek metni boş (ör. ai do "karanlık moda geç")',
    ' [confirm]': ' [onay]',
    'unexpected argument: {arg}': 'beklenmeyen argüman: {arg}',
    '--idle-exit must be a number (seconds)': '--idle-exit bir sayı (saniye) olmalı',
    'nlsh shortcut: {binding} -> {command}': 'nlsh kısayolu: {binding} -> {command}',
    'The nlsh shortcut is not installed (to install it: ai shortcut install).':
        'nlsh kısayolu kurulu değil (kurmak için: ai shortcut install).',
    'unknown shortcut operation: {op} (install | remove | status)':
        'bilinmeyen kısayol işlemi: {op} (install | remove | status)',
    '--first-login and --undo cannot be used together': '--first-login ve --undo birlikte kullanılamaz',
    'usage error: {error}  (help: ai --help)': 'hatalı kullanım: {error}  (yardım için: ai --help)',
    'unexpected error: {kind}: {error}  (details: NLSH_DEBUG=1)':
        'beklenmeyen hata: {kind}: {error}  (ayrıntı için NLSH_DEBUG=1)',
    'Python 3.11 or newer is needed.': 'Python 3.11 veya üstü gerekli.',
    "'{name}' is not installed on this system (or not on PATH).":
        "'{name}' bu sistemde kurulu değil (veya PATH'te yok).",
    'The command has a syntax error: {error}': 'Komutta sözdizimi hatası var: {error}',
    'this action handles every file of one type, but the request names a file ({names}).':
        'bu eylem bir türdeki bütün dosyalarla çalışır, ama istek bir dosyayı adıyla anıyor ({names}).',
    'this action works on the known folders, but the request is about the current directory.':
        'bu eylem bilinen klasörlerde çalışır, ama istek bulunulan dizinle ilgili.',
    # --- end core ---

    # --- desktop actions: desktop.py, actions.py, act.py, gui.py ---
    # actions.py: parameter checks
    "'{name}' must be true or false.": "'{name}' doğru/yanlış (true/false) olmalı.",
    "'{name}' must be a whole number.": "'{name}' bir tam sayı olmalı.",
    "'{name}' must be between {lo} and {hi} (got {value}).": "'{name}' {lo} ile {hi} arasında olmalı (gelen: {value}).",
    "Invalid value for '{name}': {value}.": "'{name}' için geçersiz değer: {value}.",
    "'{name}' must be a name.": "'{name}' bir ad olmalı.",
    "Invalid application name: {text}.": "Geçersiz uygulama adı: {text}.",
    "'{name}' matches more than one application ({names}); write which one you mean.":
        "'{name}' birden fazla uygulama ile eşleşiyor ({names}); hangisi olduğunu yazın.",
    "Cannot find an installed application named '{name}'.": "'{name}' adlı kurulu bir uygulama bulunamadı.",
    "Invalid name: {text}.": "Geçersiz seçenek adı: {text}.",
    "'{name}' matches more than one option ({names}); write which one you mean.":
        "'{name}' birden fazla seçenek ile eşleşiyor ({names}); hangisi olduğunu yazın.",
    "Cannot find an option named '{name}'.": "'{name}' adlı bir seçenek bulunamadı.",
    "image files": "resim dosyası",
    "video files": "video dosyası",
    "audio files": "ses dosyası",
    "document files": "belge dosyası",
    "archive files": "arşiv dosyası",
    "{ext} files": "{ext} dosyası",
    "{n} image file": "{n} resim dosyası",
    "{n} video file": "{n} video dosyası",
    "{n} audio file": "{n} ses dosyası",
    "{n} document file": "{n} belge dosyası",
    "{n} archive file": "{n} arşiv dosyası",
    "{n} {ext} file": "{n} {ext} dosyası",
    "A file extension is needed (e.g. pdf).": "Dosya uzantısı belirtilmeli (ör. pdf).",
    "Invalid file type: {value} (e.g. pdf, jpg or images).": "Geçersiz dosya türü: {value} (ör. pdf, jpg veya resimler).",
    "A specific file type is needed (e.g. pdf, jpg or images); nlsh never acts on all files at once.":
        "Belirli bir dosya türü gerekli (ör. pdf, jpg veya resimler); tüm dosyalar üzerinde toplu işlem yapılmaz.",
    # actions.py: steps, runners, registry
    "(nlsh, move without overwriting) {src} -> {dst}": "(nlsh, üzerine yazmadan taşı) {src} -> {dst}",
    "(nlsh, copy without overwriting) {src} -> {dst}": "(nlsh, üzerine yazmadan kopyala) {src} -> {dst}",
    "program not found: {program}": "program bulunamadı: {program}",
    "unknown operation: {op}": "bilinmeyen işlem: {op}",
    "a file with the same name is already there": "hedefte aynı adla bir dosya var",
    "did not finish in {seconds} seconds": "{seconds} saniyede bitmedi",
    "Done.": "Tamam.",
    "Nothing to do.": "Yapılacak bir şey yok.",
    "Unknown action: {action}.": "Bilinmeyen eylem: {action}.",
    "The action parameters must be an object.": "Eylem parametreleri bir nesne olmalı.",
    "Unknown parameter for '{action}': {names}.": "'{action}' için bilinmeyen parametre: {names}.",
    "'{action}' needs '{param}'.": "'{action}' için '{param}' gerekli.",
    "exit status {rc}": "çıkış kodu {rc}",
    "(the program this action needs is not installed)": "(bu eylem için gereken program kurulu değil)",
    # desktop.py: folders, files, checks
    "Desktop": "Masaüstü",
    "Documents": "Belgeler",
    "Downloads": "İndirilenler",
    "Music": "Müzik",
    "Pictures": "Resimler",
    "Videos": "Videolar",
    "Templates": "Şablonlar",
    "Public": "Genel",
    "Home folder": "Ev klasörü",
    "Trash": "Çöp kutusu",
    "Cannot read the screen brightness (the GNOME power service did not answer).":
        "Ekran parlaklığı okunamadı (GNOME güç servisi yanıt vermedi).",
    "The brightness of this screen cannot be changed (no backlight found).":
        "Bu ekranın parlaklığı ayarlanamıyor (arka ışık bulunamadı).",
    "The application no longer seems to be installed.": "Uygulama artık kurulu görünmüyor.",
    "This system has no '{folder}' folder.": "Bu sistemde '{folder}' klasörü tanımlı değil.",
    "Cannot read the folder {path} ({error}).": "Klasör okunamadı: {path} ({error}).",
    "{names} and {n} more file": "{names} ve {n} dosya daha",
    "There are no {kind} in '{folder}'; nothing to do.": "'{folder}' klasöründe {kind} yok; yapılacak bir şey yok.",
    "{n} files matched; for safety at most {max} files are handled at once.":
        "{n} dosya eşleşti; güvenlik için tek seferde en fazla {max} dosya işlenir.",
    "{n} matching file is already in '{folder}' and is never overwritten; nothing to do.":
        "Eşleşen {n} dosyanın hepsi '{folder}' klasöründe zaten var; üzerine yazılmaz, yapılacak bir şey yok.",
    "The source and destination folders are the same.": "Kaynak ve hedef klasör aynı.",
    "{files} in '{source}' will be moved to '{dest}': {names}.":
        "'{source}' klasöründeki {files} '{dest}' klasörüne taşınacak: {names}.",
    "{files} in '{source}' will be copied to '{dest}': {names}.":
        "'{source}' klasöründeki {files} '{dest}' klasörüne kopyalanacak: {names}.",
    "{n} file with the same name is already there and will be skipped (never overwritten): {names}.":
        "Hedefte aynı adla bulunan {n} dosya atlanacak (üzerine yazılmaz): {names}.",
    "The files were moved to '{dest}'.": "Dosyalar '{dest}' klasörüne taşındı.",
    "The files were copied to '{dest}'.": "Dosyalar '{dest}' klasörüne kopyalandı.",
    "{files} in '{source}' will be moved to the trash: {names}.":
        "'{source}' klasöründeki {files} çöp kutusuna atılacak: {names}.",
    # desktop.py: the registry (titles, descriptions, parameters, previews, done messages, docs)
    "true: turn on, false: turn off": "true: aç, false: kapat",
    "Wi-Fi": "Wi-Fi",
    "Turns Wi-Fi (the wireless network) on or off.": "Wi-Fi'ı (kablosuz ağı) açar veya kapatır.",
    "Wi-Fi will be turned on.": "Wi-Fi açılacak.",
    "Wi-Fi will be turned off.": "Wi-Fi kapatılacak.",
    "Wi-Fi was turned on.": "Wi-Fi açıldı.",
    "Wi-Fi was turned off.": "Wi-Fi kapatıldı.",
    "nmcli radio wifi on|off (NetworkManager; polkit allows it for the active local session)":
        "nmcli radio wifi on|off (NetworkManager; polkit izin verir: etkin yerel oturum)",
    "documented, not run": "belgelenmiş, çalıştırılmadı",
    "Bluetooth": "Bluetooth",
    "Turns Bluetooth on or off.": "Bluetooth'u açar veya kapatır.",
    "Bluetooth will be turned on.": "Bluetooth açılacak.",
    "Bluetooth will be turned off.": "Bluetooth kapatılacak.",
    "Bluetooth was turned on.": "Bluetooth açıldı.",
    "Bluetooth was turned off.": "Bluetooth kapatıldı.",
    "gdbus: gsd-rfkill BluetoothAirplaneMode (the same property as the GNOME 46 quick settings toggle)":
        "gdbus: gsd-rfkill BluetoothAirplaneMode (GNOME 46 hızlı ayarlar düğmesiyle aynı özellik)",
    "checked in the source (gsd 46.0, gnome-shell 46.0), not run":
        "kaynakta doğrulandı (gsd 46.0, gnome-shell 46.0), çalıştırılmadı",
    "Theme": "Tema",
    "Switches the desktop between the dark and the light theme (dark mode).":
        "Masaüstü temasını koyu veya açık yapar (karanlık mod).",
    "dark: dark theme, light: light theme": "dark: koyu tema, light: açık tema",
    "dark": "koyu",
    "light": "açık",
    "The dark theme will be applied.": "Koyu tema uygulanacak.",
    "The light theme will be applied.": "Açık tema uygulanacak.",
    "The dark theme was applied.": "Koyu tema uygulandı.",
    "The light theme was applied.": "Açık tema uygulandı.",
    "gsettings org.gnome.desktop.interface color-scheme (+ the Yaru gtk-theme -dark suffix, like Ubuntu's own toggle)":
        "gsettings org.gnome.desktop.interface color-scheme (+ Yaru gtk-theme -dark eki, Ubuntu'nun kendi düğmesi gibi)",
    "key checked in the schema (gsettings-desktop-schemas 46.1); Yaru mapping from Ubuntu's patch, not run":
        "anahtar şemada doğrulandı (gsettings-desktop-schemas 46.1); Yaru eşlemesi Ubuntu yamasından, çalıştırılmadı",
    "Volume": "Ses düzeyi",
    "Sets the volume to the given percentage.": "Ses düzeyini verilen yüzdeye ayarlar.",
    "percent, 0-100": "yüzde, 0-100",
    "The volume will be set to {level}%.": "Ses düzeyi %{level} yapılacak.",
    "The volume was set to {level}%.": "Ses düzeyi %{level} yapıldı.",
    "checked in the source (wireplumber 0.4.17 wpctl), not run":
        "kaynakta doğrulandı (wireplumber 0.4.17 wpctl), çalıştırılmadı",
    "Volume up": "Sesi artır",
    "Turns the volume up a little (and unmutes).": "Sesi biraz yükseltir (açar).",
    "how many points, default 10": "kaç puan, varsayılan 10",
    "The volume will be turned up by {step}%.": "Ses %{step} artırılacak.",
    "The volume was turned up by {step}%.": "Ses %{step} artırıldı.",
    "wpctl set-volume -l 1.0 @DEFAULT_AUDIO_SINK@ N%+ (at most 100%)":
        "wpctl set-volume -l 1.0 @DEFAULT_AUDIO_SINK@ N%+ (en çok %100)",
    "Volume down": "Sesi azalt",
    "Turns the volume down a little.": "Sesi biraz kısar.",
    "The volume will be turned down by {step}%.": "Ses %{step} azaltılacak.",
    "The volume was turned down by {step}%.": "Ses %{step} azaltıldı.",
    "Mute": "Sessiz",
    "Mutes the sound completely, or unmutes it.": "Sesi tamamen kapatır (sessiz) veya sessiz modu kaldırır.",
    "true: mute, false: unmute": "true: sessize al, false: sesi geri aç",
    "The sound will be muted.": "Ses kapatılacak (sessiz).",
    "The sound will be unmuted.": "Sessiz mod kaldırılacak.",
    "The sound was muted.": "Ses kapatıldı (sessiz).",
    "The sound was unmuted.": "Sessiz mod kaldırıldı.",
    "Brightness": "Parlaklık",
    "Sets the screen brightness to the given percentage.": "Ekran parlaklığını verilen yüzdeye ayarlar.",
    "percent, 1-100": "yüzde, 1-100",
    "The screen brightness will be set to {level}%.": "Ekran parlaklığı %{level} yapılacak.",
    "The screen brightness was set to {level}%.": "Ekran parlaklığı %{level} yapıldı.",
    "gdbus: gsd-power org.gnome.SettingsDaemon.Power.Screen Brightness (the same as the GNOME 46 slider)":
        "gdbus: gsd-power org.gnome.SettingsDaemon.Power.Screen Brightness (GNOME 46 kaydırıcısıyla aynı)",
    "checked in the source (gsd 46.0; removed in GNOME 49), not run; does not work on external monitors":
        "kaynakta doğrulandı (gsd 46.0; GNOME 49'da kaldırıldı), çalıştırılmadı; harici monitörde çalışmaz",
    "Brightness up": "Parlaklığı artır",
    "Makes the screen a little brighter.": "Ekranı biraz aydınlatır.",
    "The screen brightness will be raised by {step}%.": "Ekran parlaklığı %{step} artırılacak.",
    "The screen brightness was raised.": "Ekran parlaklığı artırıldı.",
    "gdbus: read Brightness, add N, write it (gsd-power)": "gdbus: Brightness oku, +N, yaz (gsd-power)",
    "checked in the source (gsd 46.0), not run": "kaynakta doğrulandı (gsd 46.0), çalıştırılmadı",
    "Brightness down": "Parlaklığı azalt",
    "Makes the screen a little darker.": "Ekranı biraz karartır.",
    "The screen brightness will be lowered by {step}%.": "Ekran parlaklığı %{step} azaltılacak.",
    "The screen brightness was lowered.": "Ekran parlaklığı azaltıldı.",
    "gdbus: read Brightness, subtract N, write it (at least 1%)": "gdbus: Brightness oku, -N, yaz (en az %1)",
    "Do Not Disturb": "Rahatsız Etmeyin",
    "Do Not Disturb mode: when on, notifications are silenced; when off, they are shown again.":
        "Rahatsız Etmeyin kipi: açınca bildirimler susturulur, kapatınca bildirimler yeniden gösterilir.",
    "true: silence notifications, false: show notifications again":
        "true: bildirimleri sustur, false: bildirimleri yeniden göster",
    "Do Not Disturb will be turned on.": "Rahatsız Etmeyin açılacak.",
    "Do Not Disturb will be turned off.": "Rahatsız Etmeyin kapatılacak.",
    "Do Not Disturb was turned on.": "Rahatsız Etmeyin açıldı.",
    "Do Not Disturb was turned off.": "Rahatsız Etmeyin kapatıldı.",
    "gsettings org.gnome.desktop.notifications show-banners (inverted: on = false)":
        "gsettings org.gnome.desktop.notifications show-banners (ters: açık = false)",
    "key checked in the schema (gsettings-desktop-schemas 46.1), not run":
        "anahtar şemada doğrulandı (gsettings-desktop-schemas 46.1), çalıştırılmadı",
    "Night Light": "Gece Işığı",
    "Turns Night Light (the blue light filter) on or off.": "Gece ışığını (mavi ışık filtresi) açar veya kapatır.",
    "Night Light will be turned on.": "Gece ışığı açılacak.",
    "Night Light will be turned off.": "Gece ışığı kapatılacak.",
    "Night Light was turned on.": "Gece ışığı açıldı.",
    "Night Light was turned off.": "Gece ışığı kapatıldı.",
    "gsettings org.gnome.settings-daemon.plugins.color night-light-enabled (follows the schedule)":
        "gsettings org.gnome.settings-daemon.plugins.color night-light-enabled (zamanlamaya uyar)",
    "schema checked in the source (gsd 46.0), not run": "şema kaynakta doğrulandı (gsd 46.0), çalıştırılmadı",
    "Lock screen": "Ekranı kilitle",
    "Locks the screen.": "Ekranı kilitler.",
    "The screen will be locked.": "Ekran kilitlenecek.",
    "The screen was locked.": "Ekran kilitlendi.",
    "gdbus: org.gnome.ScreenSaver.Lock (gnome-shell; also works from outside the session)":
        "gdbus: org.gnome.ScreenSaver.Lock (gnome-shell; oturum dışından da çalışır)",
    "checked in the source (gnome-shell 46.0), not run": "kaynakta doğrulandı (gnome-shell 46.0), çalıştırılmadı",
    "Open application": "Uygulama aç",
    "Starts an installed application (one of the listed names).":
        "Kurulu bir uygulamayı başlatır (listedeki adlardan biri).",
    "installed application name, from the list": "kurulu uygulama adı, listeden",
    "'{app}' will be opened.": "'{app}' açılacak.",
    "'{app}' was started.": "'{app}' başlatıldı.",
    "gio launch <.desktop file> (through systemd-run --user --scope under systemd)":
        "gio launch <.desktop dosyası> (systemd altında systemd-run --user --scope ile)",
    "gio launch run here (GLib 2.80); not run in a GNOME session":
        "gio launch burada (GLib 2.80) çalıştırıldı; GNOME oturumunda çalıştırılmadı",
    "Open folder": "Klasör aç",
    "Opens a known folder (Desktop, Documents, Downloads, the home folder, the trash...) in the file manager.":
        "Bilinen bir klasörü (Masaüstü, Belgeler, İndirilenler, ev klasörü, çöp kutusu...) dosya yöneticisinde açar.",
    "folder": "klasör",
    "The folder '{folder}' will be opened.": "'{folder}' klasörü açılacak.",
    "The folder '{folder}' was opened.": "'{folder}' klasörü açıldı.",
    "gio open <folder> (the default file manager; trash: trash:///)":
        "gio open <klasör> (varsayılan dosya yöneticisi; çöp: trash:///)",
    "Move files": "Dosya taşı",
    "Moves the files of a given type from one folder to another.":
        "Bir klasördeki belirli türdeki dosyaları başka bir klasöre taşır.",
    "Copy files": "Dosya kopyala",
    "Copies the files of a given type from one folder to another.":
        "Bir klasördeki belirli türdeki dosyaları başka bir klasöre kopyalar.",
    "source folder": "kaynak klasör",
    "destination folder": "hedef klasör",
    "file extension (e.g. pdf, jpg) or group: images, videos, audio, documents, archives":
        "dosya uzantısı (ör. pdf, jpg) veya grup: images, videos, audio, documents, archives",
    "Python inside nlsh: link+unlink / copy with exclusive create; skipped when the target exists, never overwritten":
        "nlsh içinde Python: link+unlink / özel oluşturmayla kopya; hedefte varsa atlanır, asla üzerine yazılmaz",
    "tested here with real files (temporary HOME)": "burada gerçek dosyalarla test edildi (geçici HOME)",
    "Move to trash": "Çöpe at",
    "Moves the files of a given type from a folder to the trash.":
        "Bir klasördeki belirli türdeki dosyaları çöp kutusuna atar.",
    "file extension (e.g. tmp, log) or group: images, videos, audio, documents, archives":
        "dosya uzantısı (ör. tmp, log) veya grup: images, videos, audio, documents, archives",
    "The files were moved to the trash.": "Dosyalar çöp kutusuna atıldı.",
    "gio trash -- <files> (can be undone)": "gio trash -- <dosyalar> (geri alınabilir)",
    "gio trash run here (GLib 2.80) on temporary files": "gio trash burada (GLib 2.80) geçici dosyalarla çalıştırıldı",
    "Suspend": "Uyku",
    "Puts the computer to sleep (suspend).": "Bilgisayarı uyku (askıya alma) moduna geçirir.",
    "The computer will go to sleep.": "Bilgisayar uyku moduna geçecek.",
    "Going to sleep.": "Uyku moduna geçiliyor.",
    "systemctl suspend (logind; polkit: the active session)": "systemctl suspend (logind; polkit: etkin oturum)",
    "documented, not run (polkit 124 ties services to the user's graphical session)":
        "belgelenmiş, çalıştırılmadı (polkit 124 servisleri kullanıcının ekran oturumuna bağlar)",
    "Restart": "Yeniden başlat",
    "Restarts the computer.": "Bilgisayarı yeniden başlatır.",
    "The computer will restart; unsaved work may be lost.":
        "Bilgisayar yeniden başlatılacak; kaydedilmemiş işler kaybolabilir.",
    "Restarting.": "Yeniden başlatılıyor.",
    "systemctl reboot (logind; asks for a password when another user is logged in)":
        "systemctl reboot (logind; başka kullanıcı oturumu varsa parola ister)",
    "Power off": "Kapat",
    "Shuts the computer down.": "Bilgisayarı kapatır.",
    "The computer will shut down; unsaved work may be lost.":
        "Bilgisayar kapatılacak; kaydedilmemiş işler kaybolabilir.",
    "Shutting down.": "Kapatılıyor.",
    "systemctl poweroff (logind; asks for a password when another user is logged in)":
        "systemctl poweroff (logind; başka kullanıcı oturumu varsa parola ister)",
    # gui.py
    "window opened": "pencere açıldı",
    "thinking…": "düşünüyorum…",
    "I can't do that.": "Bunu yapamam.",
    "Press Enter again to confirm, or Esc to cancel.": "Onaylamak için yeniden Enter'a, vazgeçmek için Esc'e basın.",
    "The action failed.": "Eylem başarısız oldu.",
    "Cancelled; type a new request and press Enter.": "Vazgeçildi; yeni isteği yazıp Enter'a basın.",
    "GTK 4 (PyGObject) was not found: {error}. It comes with the Ubuntu desktop; "
    "otherwise: sudo apt install python3-gi gir1.2-gtk-4.0":
        "GTK 4 (PyGObject) bulunamadı: {error}. Ubuntu masaüstünde hazır gelir; "
        "yoksa: sudo apt install python3-gi gir1.2-gtk-4.0",
    "No graphical session found (no WAYLAND_DISPLAY/DISPLAY); cannot open the window.":
        "Grafik oturum bulunamadı (WAYLAND_DISPLAY/DISPLAY yok); pencere açılamaz.",
    "What should I do? e.g. turn off Wi-Fi, set the volume to 30%, move the PDFs in Downloads to the desktop":
        "Ne yapayım? ör. wifi'yi kapat, sesi %30 yap, indirilenlerdeki pdf'leri masaüstüne taşı",
    # --- end desktop ---

    # --- setup and service: usersetup.py, doctor.py, shortcut.py, daemon.py, warmup.py,
    # --- manpages.py, shparse.py, protocol.py ---
    # usersetup.py
    "nlsh shell integration (added by nlsh setup; to remove it: nlsh setup --undo).":
        "nlsh kabuk entegrasyonu (nlsh setup ekledi; kaldırmak için: nlsh setup --undo).",
    "If there is a per-user install (install.sh), this block is skipped and that one is used.":
        "Kullanıcı düzeyinde kurulum (install.sh) varsa bu blok atlanır; o kullanılır.",
    "{whole}.{tenth} GB": "{whole},{tenth} GB",
    "Download failed: {error}": "İndirme başarısız: {error}",
    "downloading: {pct:3d}%  ({done} / {total})": "indiriliyor: %{pct:3d}  ({done} / {total})",
    "downloading: {pct}% ({done} / {total})": "indiriliyor: %{pct} ({done} / {total})",
    "The download did not finish (Ollama did not report 'success').":
        "İndirme tamamlanmadı (Ollama 'success' demedi).",
    "The model server (Ollama) was not found or is not running; to set it up, run in a terminal: nlsh setup":
        "Model sunucusu (Ollama) bulunamadı ya da çalışmıyor; kurulum için terminalde: nlsh setup",
    "The model has not been downloaded yet ({model}); to download it, run in a terminal: nlsh setup":
        "Model henüz indirilmedi ({model}); indirmek için terminalde: nlsh setup",
    "natural language in new terminals (a marked block in ~/.bashrc)":
        "yeni terminallerde doğal dil (~/.bashrc'ye işaretli blok)",
    "The ~/.bashrc block is already there.": "~/.bashrc bloğu zaten var.",
    "~/.bashrc has the install.sh block; it was left alone.": "~/.bashrc'de install.sh bloğu var; ona dokunulmadı.",
    "For the shell integration (per-user install): ./install.sh":
        "Kabuk entegrasyonu için (kullanıcı kurulumu): ./install.sh",
    "A GNOME shortcut is already set ({binding}); it was not changed.":
        "GNOME kısayolu zaten var ({binding}); değiştirilmedi.",
    "{key} is already used by the '{other}' shortcut; the nlsh shortcut was not added "
    "(to use another key: nlsh shortcut install --binding '<Super>n').":
        "{key} zaten '{other}' kısayolunda; nlsh kısayolu eklenmedi "
        "(başka bir tuşla: nlsh shortcut install --binding '<Super>n').",
    "the {key} shortcut (nlsh window)": "{key} kısayolu (nlsh penceresi)",
    "The GNOME shortcut was not added: {error}": "GNOME kısayolu eklenmedi: {error}",
    "the nlshd service, started in this session": "nlshd servisi bu oturumda başlatıldı",
    "nlshd.socket is masked for this user; nlsh works without the service (directly).":
        "nlshd.socket bu kullanıcı için maskelenmiş; nlsh servissiz (doğrudan) çalışır.",
    "nlshd.socket could not be started; nlsh works without the service (directly).":
        "nlshd.socket başlatılamadı; nlsh servissiz (doğrudan) çalışır.",
    "Turned on for this user: {items}.": "Bu kullanıcı için açıldı: {items}.",
    "To undo, run in a terminal: nlsh setup --undo": "Geri almak için terminalde: nlsh setup --undo",
    "nlsh is ready": "nlsh hazır",
    "nlsh is installed": "nlsh kuruldu",
    "first-login setup failed: {error}": "ilk oturum ayarı yapılamadı: {error}",
    "the ~/.bashrc block": "~/.bashrc bloğu",
    "the GNOME shortcut": "GNOME kısayolu",
    "Could not check the shortcut: {error}": "Kısayola bakılamadı: {error}",
    "Removed: {items}. Terminals opened from now on are affected.":
        "Kaldırıldı: {items}. Açık terminaller yeni açılınca etkilenir.",
    "There is no nlsh block or shortcut to remove for this user.":
        "Bu kullanıcı için kaldırılacak bir nlsh bloğu ya da kısayolu yok.",
    "The install.sh block in ~/.bashrc is still there; to remove it: ./install.sh --uninstall":
        "~/.bashrc'deki install.sh bloğu duruyor; kaldırmak için: ./install.sh --uninstall",
    "nlshd only runs when it is used; to turn it off completely: systemctl --user mask nlshd.socket":
        "nlshd yalnızca kullanılınca çalışır; tamamen kapatmak için: systemctl --user mask nlshd.socket",
    "To turn it back on: nlsh setup": "Yeniden açmak için: nlsh setup",
    "Ollama was not found.": "Ollama bulunamadı.",
    "nlsh runs the model on a local Ollama server. Ollama is not in the Ubuntu archive,\n"
    "so the package cannot install it. Follow the steps on Ollama's official Linux page:\n"
    "    {url}\n"
    "Download the install script there and read it first, then run it yourself;\n"
    "nlsh never runs a remote script for you.":
        "nlsh modeli yerel bir Ollama sunucusunda çalıştırır; Ollama Ubuntu arşivinde\n"
        "olmadığı için paket onu kuramaz. Ollama'nın resmî Linux sayfasındaki adımları izleyin:\n"
        "    {url}\n"
        "Oradaki kurulum betiğini önce indirip okuyun, sonra kendiniz çalıştırın;\n"
        "nlsh uzaktan bir betiği sizin yerinize çalıştırmaz.",
    "Once Ollama is installed and running, run again: nlsh setup": "Ollama kurulup çalışınca yeniden: nlsh setup",
    "If you use another server (e.g. llama.cpp's llama-server), change the 'endpoint' setting "
    "(now: {endpoint}; see nlsh config).":
        "Başka bir sunucu kullanıyorsanız (ör. llama.cpp llama-server) 'endpoint' ayarını değiştirin "
        "(şu an: {endpoint}; bkz. nlsh config).",
    "nlsh {version} setup": "nlsh {version} kurulumu",
    "1/4 Model server: {endpoint}": "1/4 Model sunucusu: {endpoint}",
    "Ollama is installed ({exe}) but {endpoint} does not answer.": "Ollama kurulu ({exe}) ama {endpoint} yanıt vermiyor.",
    "Start the service: sudo systemctl start ollama   (or in a terminal: ollama serve)":
        "Servisi başlatın: sudo systemctl start ollama   (ya da bir terminalde: ollama serve)",
    "Then run again: nlsh setup": "Sonra yeniden: nlsh setup",
    "answering (Ollama {version})": "yanıt veriyor (Ollama {version})",
    "answering": "yanıt veriyor",
    "2/4 Model": "2/4 Model",
    "ready: {name}": "hazır: {name}",
    "{name} is not on this server and the server is not Ollama; load the model onto the server yourself.":
        "{name} bu sunucuda yok ve sunucu Ollama değil; modeli sunucuya kendiniz yükleyin.",
    "{name} has not been downloaded. Download size: {size}; it uses ~3.2 GB of RAM while running.":
        "{name} indirilmemiş. İndirme boyutu: {size}; çalışırken ~3,2 GB RAM kullanır.",
    "unknown (4B models are ~2.5-3.5 GB)": "bilinmiyor (4B modeller ~2,5-3,5 GB)",
    "free disk space ({where}): {free}": "boş disk alanı ({where}): {free}",
    "it may not be enough!": "yetmeyebilir!",
    "Download {name} with Ollama now? [y/N] ": "{name} şimdi Ollama ile indirilsin mi? [e/H] ",
    "Not downloaded. Without the model nlsh cannot suggest commands or carry out actions; later: nlsh setup":
        "İndirilmedi. Model olmadan nlsh öneri ve eylem üretemez; daha sonra: nlsh setup",
    "downloaded: {name}": "indirildi: {name}",
    "3/4 Activation for this user": "3/4 Bu kullanıcı için etkinleştirme",
    "You are running as root: the shortcut and ~/.bashrc steps were skipped. Each user should run "
    "nlsh setup in their own session (without sudo).":
        "root olarak çalışıyorsunuz: kısayol ve ~/.bashrc adımı atlandı. Her kullanıcı kendi "
        "oturumunda (sudo'suz) nlsh setup çalıştırmalı.",
    "turned on: {item}": "açıldı: {item}",
    "To undo: nlsh setup --undo": "Geri almak için: nlsh setup --undo",
    "4/4 Check (nlsh doctor)": "4/4 Denetim (nlsh doctor)",
    # doctor.py
    "[  OK  ]": "[ TAMAM ]",
    "[ WARN ]": "[ UYARI ]",
    "[ FAIL ]": "[ HATA  ]",
    "Python {version} (3.11+ required)": "Python {version} (3.11+ gerekli)",
    "bash {version}: works, but 5.1+ is recommended": "bash {version}: çalışır, ancak 5.1+ önerilir",
    "bash {version}: at least 4.4 is required": "bash {version}: en az 4.4 gerekli",
    "bash not found": "bash bulunamadı",
    "Installation: system package ({root})": "Kurulum: sistem paketi ({root})",
    "This user also has an install.sh installation (~/.local/share/nlsh); the terminal and nlshd use "
    "that one, not the package":
        "Bu kullanıcıda install.sh kurulumu da var (~/.local/share/nlsh); terminalde ve nlshd'de o "
        "kullanılır, paket değil",
    "Installation: per-user / source tree ({root})": "Kurulum: kullanıcı düzeyi / kaynak ağacı ({root})",
    "The system package is installed too; for this user this installation takes precedence":
        "Sistem paketi de kurulu; bu kullanıcı için bu kurulum önceliklidir",
    "Configuration: {files}": "Yapılandırma: {files}",
    "No configuration file ({path}); using the defaults": "Yapılandırma dosyası yok ({path}); varsayılanlar kullanılıyor",
    "Model server is answering: {endpoint}": "Model sunucusu yanıt veriyor: {endpoint}",
    "Model not installed: {model}  (to download it: nlsh setup)": "Model kurulu değil: {model}  (indirmek için: nlsh setup)",
    "Model available: {model}": "Model mevcut: {model}",
    "Test request succeeded ({seconds:.1f} s; the first request loads the model into memory)":
        "Deneme isteği başarılı ({seconds:.1f} sn; ilk istek modeli belleğe yükler)",
    "The model answered, but not with the expected JSON ({seconds:.1f} s): {reply}":
        "Model yanıt verdi ama beklenen JSON gelmedi ({seconds:.1f} sn): {reply}",
    "Test request failed: {error}": "Deneme isteği başarısız: {error}",
    "nlshd is running (version {version}, socket {socket}, systemd socket activation)":
        "nlshd çalışıyor (sürüm {version}, soket {socket}, systemd soket etkinleştirmesi)",
    "nlshd is running (version {version}, socket {socket})": "nlshd çalışıyor (sürüm {version}, soket {socket})",
    "nlshd uses another model server ({info}); connecting directly with these settings":
        "nlshd başka bir model sunucusu kullanıyor ({info}); bu ayarlarla doğrudan bağlanılıyor",
    'Cannot connect to nlshd ({socket}): {error} (daemon = "on")':
        'nlshd\'ye bağlanılamadı ({socket}): {error} (daemon = "on")',
    "./install.sh or nlsh daemon --foreground": "./install.sh veya nlsh daemon --foreground",
    "nlshd is not running ({socket}); connecting to the model server directly (for the service: {how})":
        "nlshd çalışmıyor ({socket}); model sunucusuna doğrudan bağlanılıyor (servis için: {how})",
    "man pages available": "man sayfaları mevcut",
    "man pages not found (e.g. 'man ls' does not work)": "man sayfaları bulunamadı (ör. 'man ls' çalışmıyor)",
    "This system was installed 'minimized'; man pages may be missing (fix: sudo unminimize)":
        "Bu sistem 'minimized' kurulmuş; man sayfaları eksik olabilir (çözüm: sudo unminimize)",
    "No man command; suggestions cannot be checked against man pages (sudo apt install man-db)":
        "man komutu yok; öneriler man sayfalarıyla doğrulanamaz (sudo apt install man-db)",
    "apropos index works": "apropos dizini çalışıyor",
    "apropos returns nothing; the man index may be missing (fix: sudo mandb)":
        "apropos sonuç vermiyor; man dizini eksik olabilir (çözüm: sudo mandb)",
    "No apropos (man-db package)": "apropos yok (man-db paketi)",
    "Cache directory is writable: {path}": "Önbellek dizini yazılabilir: {path}",
    "Cannot write to the cache directory ({path}): {error}": "Önbellek dizinine yazılamıyor ({path}): {error}",
    "~/.bashrc loads the shell integration": "~/.bashrc kabuk entegrasyonunu yüklüyor",
    "nlsh is not in ~/.bashrc; to set it up: {how}": "~/.bashrc içinde nlsh yok; kurmak için: {how}",
    "Ubuntu's command-not-found is available (used for one-word typos)":
        "Ubuntu command-not-found mevcut (tek kelimelik yazım hatalarında kullanılır)",
    "No command-not-found package; one-word mistakes get no package suggestion":
        "command-not-found paketi yok; tek kelimelik hatalarda paket önerisi çıkmaz",
    "tmux available (inside tmux, explaining a failed command can read its output from the screen)":
        "tmux mevcut ('neden' tmux içinde çıktıyı ekrandan okuyabilir)",
    "nlsh {version} - health check": "nlsh {version} - durum denetimi",
    "endpoint: {endpoint}   model: {model}   pipeline: {pipeline}":
        "uç nokta: {endpoint}   model: {model}   hat: {pipeline}",
    "{n} warning": "{n} uyarı",
    "{n} error": "{n} hata",
    "{errors}, {warnings}.": "{errors}, {warnings}.",
    "Everything is ready ({warnings}).": "Her şey hazır ({warnings}).",
    # shortcut.py
    "Warning: {binding} is already used by the '{other}' shortcut; GNOME runs only one of them.":
        "Uyarı: {binding} zaten '{other}' kısayolunda kullanılıyor; GNOME ikisinden yalnızca birini çalıştırır.",
    "gsettings not found (libglib2.0-bin); is this a GNOME desktop?":
        "gsettings bulunamadı (libglib2.0-bin); bu bir GNOME masaüstü mü?",
    "Could not run gsettings: {error}": "gsettings çalıştırılamadı: {error}",
    "Unexpected gsettings output: {output}": "Beklenmeyen gsettings çıktısı: {output}",
    "{what} failed: {detail}": "{what} başarısız: {detail}",
    "exit code {rc}": "çıkış kodu {rc}",
    "GNOME shortcut schema not found ({schema}); this is not a GNOME desktop or gnome-settings-daemon is "
    "not installed.":
        "GNOME kısayol şeması bulunamadı ({schema}); bu bir GNOME masaüstü değil ya da gnome-settings-daemon "
        "kurulu değil.",
    "Reading the shortcut list": "Kısayol listesi okunması",
    "Writing the shortcut name": "Kısayol adı yazılması",
    "Writing the shortcut command": "Kısayol komutu yazılması",
    "Writing the shortcut key": "Kısayol tuşu yazılması",
    "Writing the shortcut list": "Kısayol listesi yazılması",
    "Invalid key combination: {binding} (e.g. <Control><Alt>space, <Super>n).":
        "Geçersiz tuş kombinasyonu: {binding} (ör. <Control><Alt>space, <Super>n).",
    "Shortcut added: {binding} -> {command}": "Kısayol eklendi: {binding} -> {command}",
    "Shortcut updated: {binding} -> {command}": "Kısayol güncellendi: {binding} -> {command}",
    "There is no nlsh shortcut (nothing to remove).": "nlsh kısayolu zaten yok.",
    "nlsh shortcut removed (other shortcuts were left alone).":
        "nlsh kısayolu kaldırıldı (diğer kısayollara dokunulmadı).",
    "Space": "Boşluk",
    # daemon.py
    "Could not create the socket directory ({directory}): {error}": "Soket dizini oluşturulamadı ({directory}): {error}",
    "The socket directory is not safe (you do not own it, or it is a symlink): {directory}":
        "Soket dizini güvenli değil (sahibi siz değilsiniz ya da bağlantı): {directory}",
    "{path} is not a socket; not deleting it.": "{path} bir soket değil; silmeyeceğim.",
    "nlshd is already running ({path}).": "nlshd zaten çalışıyor ({path}).",
    "Could not bind the socket ({path}): {error}": "Sokete bağlanılamadı ({path}): {error}",
    "idle for {seconds:g} s, exiting (socket activation starts it again)":
        "{seconds:g} sn boşta kaldı, çıkılıyor (soket etkinleştirme yeniden başlatır)",
    "refused a connection from another user (uid {uid})": "başka bir kullanıcıdan (uid {uid}) bağlantı reddedildi",
    "Request too large.": "İstek çok büyük.",
    "Invalid request: {error}": "Geçersiz istek: {error}",
    "{op} {outcome}{extra} ({seconds:.2f} s)": "{op} {outcome}{extra} ({seconds:.2f} sn)",
    "systemd socket": "systemd soketi",
    "nlsh {version} started (pid {pid}, {where}; model server {endpoint}, model {model}, "
    "action model {action_model}, keep_alive {keep_alive}, {warmup})":
        "nlsh {version} başladı (pid {pid}, {where}; model sunucusu {endpoint}, model {model}, "
        "eylem modeli {action_model}, keep_alive {keep_alive}, {warmup})",
    "server default": "sunucu varsayılanı",
    "warm-up on": "ısıtma açık",
    "warm-up off": "ısıtma kapalı",
    "nlshd started": "nlshd başladı",
    "stopped": "durdu",
    # warmup.py
    "application list changed": "uygulama listesi değişti",
    "action prompt warm-up interrupted by a request ({reason}); left until the next trigger":
        "eylem istemi ısıtması bir istek gelince durduruldu ({reason}); bir sonraki tetiklemeye kadar bırakıldı",
    "action prompt warm-up interrupted by a request ({reason})":
        "eylem istemi ısıtması bir istek gelince durduruldu ({reason})",
    "could not warm up the action prompt ({reason}): {error}": "eylem istemi ısıtılamadı ({reason}): {error}",
    "{n} token": "{n} token",
    "{n} from the cache": "{n} önbellekten",
    "action prompt warmed up ({reason}): {seconds:.1f} s{detail}":
        "eylem istemi ısıtıldı ({reason}): {seconds:.1f} sn{detail}",
    "{reason}; terminal prompt": "{reason}; terminal istemi",
    # protocol.py
    "line too long": "satır çok uzun",
    "not JSON": "JSON değil",
    "not a JSON object": "bir JSON nesnesi değil",
    "unix sockets are not available": "unix soketleri kullanılamıyor",
    "connection closed": "bağlantı kapandı",
    "bad response: {error}": "geçersiz yanıt: {error}",
    # --- end setup ---

    # --- 0.5.0: new actions (desktop.py, sysinfo.py, reminders.py), parameter types (actions.py),
    # --- chains, undo and history (broker.py, cli.py, journal.py), user-defined actions (plugins.py) ---
    # actions.py
    "'{name}' must be text.": "'{name}' metin olmalı.",
    "'{name}' contains characters that are not allowed.": "'{name}' izin verilmeyen karakterler içeriyor.",
    "'{name}' is too long (at most {limit} characters).": "'{name}' çok uzun (en fazla {limit} karakter).",
    "'{name}' must not be empty.": "'{name}' boş olamaz.",
    "'{name}' must be a web address.": "'{name}' bir web adresi olmalı.",
    "Invalid web address: {value}.": "Geçersiz web adresi: {value}.",
    "Only http and https web addresses can be opened (got {value}).":
        "Yalnızca http ve https web adresleri açılabilir (gelen: {value}).",
    "(nlsh) {what}": "(nlsh) {what}",
    # broker.py
    "step {n}: {reason}": "{n}. adım: {reason}",
    "(read-only) {how}": "(yalnızca okur) {how}",
    "The action '{action}' is not available any more.": "'{action}' eylemi artık yok.",
    "Nothing to undo.": "Geri alınacak bir şey yok.",
    "This will undo: {what} ({when})": "Şu geri alınacak: {what} ({when})",
    "The action history is off (history = false).": "Eylem geçmişi kapalı (history = false).",
    "Cannot undo: {reason}": "Geri alınamıyor: {reason}",
    "Undo": "Geri al",
    "The undo failed: {error}": "Geri alma başarısız oldu: {error}",
    "Undone: {what}": "Geri alındı: {what}",
    # cli.py
    "read-only": "yalnızca okur",
    "can be undone": "geri alınabilir",
    "user-defined: {path}": "kullanıcı tanımlı: {path}",
    "user-defined action skipped: {error}": "kullanıcı tanımlı eylem atlandı: {error}",
    "--limit must be a number": "--limit bir sayı olmalı",
    "No actions yet.": "Henüz eylem yok.",
    "[undone]": "[geri alındı]",
    "[ai undo reverts this]": "[ai undo bunu geri alır]",
    "[can be undone]": "[geri alınabilir]",
    # desktop.py: undo
    "The saved state of this action cannot be used any more.": "Bu eylemin kaydedilmiş durumu artık kullanılamıyor.",
    "Nothing can be undone: the files are no longer where they were put, or something else is now in their old place.":
        "Hiçbir şey geri alınamıyor: dosyalar konuldukları yerde değil ya da eski yerlerinde artık başka bir şey var.",
    "{n} file will be moved back: {names}.": "{n} dosya geri taşınacak: {names}.",
    "{n} file is skipped (moved again, or its old place is taken): {names}.":
        "{n} dosya atlanacak (yeniden taşınmış ya da eski yerinde başka bir dosya var): {names}.",
    "Nothing can be undone: the copies are gone or were changed since.":
        "Hiçbir şey geri alınamıyor: kopyalar silinmiş ya da o zamandan beri değiştirilmiş.",
    "{n} copy will be moved to the trash: {names}.": "{n} kopya çöp kutusuna atılacak: {names}.",
    "{n} copy was changed or removed since and is left alone.":
        "{n} kopya o zamandan beri değiştirilmiş ya da silinmiş; ona dokunulmayacak.",
    "Cannot read the trash (gio trash --list).": "Çöp kutusu okunamıyor (gio trash --list).",
    "Nothing can be undone: the files are no longer in the trash, or something else is now in their old place.":
        "Hiçbir şey geri alınamıyor: dosyalar artık çöp kutusunda değil ya da eski yerlerinde başka bir şey var.",
    "{n} file will be restored from the trash.": "{n} dosya çöp kutusundan geri getirilecek.",
    "{n} file is skipped: {names}.": "{n} dosya atlanacak: {names}.",
    # desktop.py: media
    "Cannot reach the session bus (D-Bus).": "Oturum veri yoluna (D-Bus) ulaşılamıyor.",
    "No media player is running (players and browsers that play media show up here through MPRIS).":
        "Çalışan bir medya oynatıcı yok (medya çalan oynatıcılar ve tarayıcılar burada MPRIS ile görünür).",
    "Playback will start (or resume).": "Çalma başlayacak (ya da kaldığı yerden sürecek).",
    "Playback started.": "Çalma başladı.",
    "Playback will be paused.": "Çalma duraklatılacak.",
    "Playback paused.": "Çalma duraklatıldı.",
    "Playback will be paused or resumed.": "Çalma duraklatılacak ya da sürdürülecek.",
    "Playback paused or resumed.": "Çalma duraklatıldı ya da sürdürüldü.",
    "The player will skip to the next track.": "Oynatıcı sonraki parçaya geçecek.",
    "Skipped to the next track.": "Sonraki parçaya geçildi.",
    "The player will go back to the previous track.": "Oynatıcı önceki parçaya dönecek.",
    "Went back to the previous track.": "Önceki parçaya dönüldü.",
    "Media": "Medya",
    "Controls the media player that is playing: play, pause, next or previous track.":
        "Çalan medya oynatıcıyı denetler: çal, duraklat, sonraki veya önceki parça.",
    "what to do": "ne yapılacak",
    "play": "çal",
    "pause": "duraklat",
    "play/pause": "çal/duraklat",
    "next track": "sonraki parça",
    "previous track": "önceki parça",
    "gdbus: org.freedesktop.DBus.ListNames -> the org.mpris.MediaPlayer2.* player that is playing (else paused) "
    "-> org.mpris.MediaPlayer2.Player.Play/Pause/PlayPause/Next/Previous":
        "gdbus: org.freedesktop.DBus.ListNames -> çalan (yoksa duraklatılmış) org.mpris.MediaPlayer2.* oynatıcı "
        "-> org.mpris.MediaPlayer2.Player.Play/Pause/PlayPause/Next/Previous",
    "MPRIS 2.2 specification; argv tested here, not run against a player":
        "MPRIS 2.2 belirtimi; argv burada sınandı, bir oynatıcıya karşı çalıştırılmadı",
    # desktop.py: microphone, power mode, settings, web, trash, close, keep awake
    "Microphone": "Mikrofon",
    "Mutes or unmutes the microphone.": "Mikrofonu sessize alır veya yeniden açar.",
    "The microphone will be muted.": "Mikrofon sessize alınacak.",
    "The microphone will be unmuted.": "Mikrofon yeniden açılacak.",
    "The microphone was muted.": "Mikrofon sessize alındı.",
    "The microphone was unmuted.": "Mikrofon yeniden açıldı.",
    "This needs {program}, which is not installed (package {package}).":
        "Bunun için {program} gerekiyor, ama kurulu değil ({package} paketi).",
    "Power mode": "Güç kipi",
    "Switches the power mode: power saver, balanced or performance.":
        "Güç kipini değiştirir: güç tasarrufu, dengeli veya performans.",
    "power mode": "güç kipi",
    "power saver": "güç tasarrufu",
    "balanced": "dengeli",
    "performance": "performans",
    "The power mode will be set to {profile}.": "Güç kipi '{profile}' olarak ayarlanacak.",
    "The power mode was set to {profile}.": "Güç kipi '{profile}' olarak ayarlandı.",
    "powerprofilesctl set power-saver|balanced|performance (power-profiles-daemon; polkit allows it for the active "
    "session; 'performance' only where the hardware supports it)":
        "powerprofilesctl set power-saver|balanced|performance (power-profiles-daemon; polkit etkin oturuma izin "
        "verir; 'performance' yalnızca donanımın desteklediği yerde)",
    "power-profiles-daemon 0.21 source and polkit policy checked, not run":
        "power-profiles-daemon 0.21 kaynağı ve polkit kuralı denetlendi, çalıştırılmadı",
    "Network": "Ağ",
    "Displays": "Ekranlar",
    "Sound": "Ses",
    "Power": "Güç",
    "Keyboard": "Klavye",
    "Mouse & Touchpad": "Fare ve Dokunmatik Yüzey",
    "Appearance": "Görünüm",
    "Notifications": "Bildirimler",
    "Privacy & Security": "Gizlilik ve Güvenlik",
    "Printers": "Yazıcılar",
    "Apps": "Uygulamalar",
    "Online Accounts": "Çevrimiçi Hesaplar",
    "Sharing": "Paylaşım",
    "Accessibility": "Erişilebilirlik",
    "Ubuntu Desktop": "Ubuntu Masaüstü",
    "About": "Hakkında",
    "Date & Time": "Tarih ve Saat",
    "Region & Language": "Bölge ve Dil",
    "Users": "Kullanıcılar",
    "Open Settings": "Ayarları aç",
    "Opens a page of the Settings application.": "Ayarlar uygulamasında bir sayfa açar.",
    "which page": "hangi sayfa",
    "Settings will open at '{panel}'.": "Ayarlar '{panel}' sayfasında açılacak.",
    "Settings was opened at '{panel}'.": "Ayarlar '{panel}' sayfasında açıldı.",
    "gnome-control-center <panel> (GNOME 46 panel names; About, Date & Time, Region and Users are pages of 'system')":
        "gnome-control-center <sayfa> (GNOME 46 sayfa adları; Hakkında, Tarih ve Saat, Bölge ve Kullanıcılar "
        "'system' altındaki sayfalardır)",
    "panel names checked in the gnome-control-center 46.7 source, not run":
        "sayfa adları gnome-control-center 46.7 kaynağında denetlendi, çalıştırılmadı",
    "Open web page": "Web sayfası aç",
    "Opens a web address in the default browser.": "Bir web adresini varsayılan tarayıcıda açar.",
    "web address, e.g. github.com": "web adresi, ör. github.com",
    "{url} will be opened in the browser.": "{url} tarayıcıda açılacak.",
    "{url} was opened in the browser.": "{url} tarayıcıda açıldı.",
    "gio open <http(s) address> (the default browser); only http and https, a real host name, no user:password@ part":
        "gio open <http(s) adresi> (varsayılan tarayıcı); yalnızca http ve https, gerçek bir sunucu adı, "
        "kullanıcı:parola@ kısmı olmadan",
    "address checks tested here; gio open not run in a GNOME session":
        "adres denetimleri burada sınandı; gio open bir GNOME oturumunda çalıştırılmadı",
    "Web search": "Web'de ara",
    "Searches the web in the default browser.": "Varsayılan tarayıcıda web araması yapar.",
    "what to search for": "aranacak şey",
    "The web will be searched for “{query}”.": "Web'de “{query}” aranacak.",
    "Searched the web for “{query}”.": "Web'de “{query}” arandı.",
    "gio open <search address> with the query URL-encoded (setting search_url; default DuckDuckGo)":
        "gio open <arama adresi>, sorgu URL kodlamasıyla (search_url ayarı; varsayılan DuckDuckGo)",
    "address building tested here; gio open not run in a GNOME session":
        "adres oluşturma burada sınandı; gio open bir GNOME oturumunda çalıştırılmadı",
    "The trash is already empty.": "Çöp kutusu zaten boş.",
    "The trash will be emptied: {n} item will be deleted permanently.":
        "Çöp kutusu boşaltılacak: {n} öğe kalıcı olarak silinecek.",
    "Empty trash": "Çöpü boşalt",
    "Empties the trash: the files in it are deleted permanently.":
        "Çöp kutusunu boşaltır: içindeki dosyalar kalıcı olarak silinir.",
    "The trash was emptied.": "Çöp kutusu boşaltıldı.",
    "gio trash --empty (GLib 2.80); the preview counts the items of the home trash":
        "gio trash --empty (GLib 2.80); önizleme ev çöp kutusundaki öğeleri sayar",
    "checked in the GLib 2.80 source; run here on a temporary HOME":
        "GLib 2.80 kaynağında denetlendi; burada geçici bir HOME üzerinde çalıştırıldı",
    "Cannot tell which program belongs to '{app}'.": "'{app}' uygulamasının hangi program olduğu anlaşılamıyor.",
    "'{app}' does not seem to be running.": "'{app}' çalışıyor görünmüyor.",
    "'{app}' will be closed; unsaved work in it may be lost.":
        "'{app}' kapatılacak; içindeki kaydedilmemiş işler kaybolabilir.",
    "Close application": "Uygulamayı kapat",
    "Closes a running application (unsaved work may be lost).":
        "Çalışan bir uygulamayı kapatır (kaydedilmemiş işler kaybolabilir).",
    "'{app}' was asked to close.": "'{app}' uygulamasından kapanması istendi.",
    "pkill -TERM -u <you> -x <program of the .desktop file> (the program is asked to quit; only your own processes)":
        "pkill -TERM -u <siz> -x <.desktop dosyasındaki program> (programdan kapanması istenir; yalnızca sizin "
        "süreçleriniz)",
    "argv and the process check tested here, not run in a GNOME session":
        "argv ve süreç denetimi burada sınandı, bir GNOME oturumunda çalıştırılmadı",
    "Keep-awake is not on.": "Uyanık tutma açık değil.",
    "The computer may go to sleep and dim the screen again.":
        "Bilgisayar yeniden uykuya geçebilecek ve ekranı karartabilecek.",
    "The computer will stay awake (no screen blanking, no automatic suspend) for {n} minute.":
        "Bilgisayar {n} dakika uyanık kalacak (ekran kararmaz, kendiliğinden uykuya geçmez).",
    "The computer will stay awake (no screen blanking, no automatic suspend) until you turn it off or log out.":
        "Bilgisayar siz kapatana ya da oturumu kapatana kadar uyanık kalacak (ekran kararmaz, kendiliğinden "
        "uykuya geçmez).",
    "Nothing to undo: keep-awake is already as it was.": "Geri alınacak bir şey yok: uyanık tutma zaten eski hâlinde.",
    "Keep awake": "Uyanık tut",
    "Keeps the computer awake (no screen blanking, no automatic suspend), or ends that.":
        "Bilgisayarı uyanık tutar (ekran kararmaz, kendiliğinden uykuya geçmez) ya da bunu sona erdirir.",
    "true: stay awake, false: back to normal": "true: uyanık kal, false: normale dön",
    "for how many minutes (0: until turned off)": "kaç dakika (0: kapatılana kadar)",
    "Keep-awake is on.": "Uyanık tutma açık.",
    "Keep-awake is off.": "Uyanık tutma kapalı.",
    "systemd-run --user --unit=nlsh-keep-awake gnome-session-inhibit --inhibit idle:suspend --inhibit-only (a GNOME "
    "session inhibitor; logind 'idle' locks are ignored by GNOME); off: systemctl --user stop nlsh-keep-awake":
        "systemd-run --user --unit=nlsh-keep-awake gnome-session-inhibit --inhibit idle:suspend --inhibit-only "
        "(GNOME oturum engelleyicisi; GNOME logind 'idle' kilitlerini dikkate almaz); kapatmak için: systemctl "
        "--user stop nlsh-keep-awake",
    "gnome-session 46 and gsd-power 46 sources checked, not run":
        "gnome-session 46 ve gsd-power 46 kaynakları denetlendi, çalıştırılmadı",
    # sysinfo.py
    "free disk space": "boş disk alanı",
    "memory use": "bellek kullanımı",
    "battery": "pil",
    "IP address": "IP adresi",
    "uptime": "açık kalma süresi",
    "system version": "sistem sürümü",
    "connected Wi-Fi network": "bağlı Wi-Fi ağı",
    "CPU load": "işlemci yükü",
    "{n} GB": "{n} GB",
    "{n} GiB": "{n} GiB",
    "{n} day": "{n} gün",
    "{n} hour": "{n} saat",
    "{n} minute": "{n} dakika",
    "the system disk (/)": "Sistem diski (/)",
    "your home folder": "Ev klasörünüz",
    "{free} free of {total} on {where} ({used}% used).": "{where}: {total} alanın {free} kadarı boş (%{used} dolu).",
    "Cannot read the disk usage.": "Disk kullanımı okunamadı.",
    "Cannot read {path}.": "{path} okunamadı.",
    "Memory: {used} of {total} in use ({pct}%), {avail} available.":
        "Bellek: {total} belleğin {used} kadarı kullanımda (%{pct}), {avail} boş.",
    "Swap: {used} of {total} in use.": "Takas alanı: {total} alanın {used} kadarı kullanımda.",
    "charging": "şarj oluyor",
    "on battery": "pille çalışıyor",
    "full": "dolu",
    "plugged in, not charging": "fişe takılı, şarj olmuyor",
    "state unknown": "durumu bilinmiyor",
    "{pct}%, {state}": "%{pct}, {state}",
    ", about {time} left": ", yaklaşık {time} kaldı",
    "No battery found (this computer runs on mains power).": "Pil bulunamadı (bu bilgisayar şebeke elektriğiyle çalışıyor).",
    "Battery: {list}.": ("Pil: {list}.", "Piller: {list}."),
    "Cannot read the network addresses (ip -j addr show).": "Ağ adresleri okunamadı (ip -j addr show).",
    "No network address: this computer does not seem to be connected.": "Ağ adresi yok: bu bilgisayar bağlı görünmüyor.",
    "IP address: {list}.": "IP adresi: {list}.",
    "IPv6: {list}.": "IPv6: {list}.",
    "Up for {time} (since {since}).": "Açık kalma süresi: {time} (açılış: {since}).",
    "unknown system": "bilinmeyen sistem",
    "{system}, Linux kernel {kernel}.": "{system}, Linux çekirdeği {kernel}.",
    "Desktop: GNOME {version}.": "Masaüstü: GNOME {version}.",
    "Wi-Fi is turned off.": "Wi-Fi kapalı.",
    "Wi-Fi: connected to '{name}' (signal {signal}%).": "Wi-Fi: '{name}' ağına bağlı (sinyal %{signal}).",
    "Cannot ask NetworkManager (nmcli).": "NetworkManager'a (nmcli) sorulamadı.",
    "Wi-Fi: connected to '{name}'.": "Wi-Fi: '{name}' ağına bağlı.",
    "Wi-Fi is on but not connected to a network.": "Wi-Fi açık ama bir ağa bağlı değil.",
    "CPU: {busy}% busy ({cores} cores{model}); load average {l1} / {l5} / {l15}.":
        "İşlemci: %{busy} meşgul ({cores} çekirdek{model}); yük ortalaması {l1} / {l5} / {l15}.",
    "System information": "Sistem bilgisi",
    "Answers a question about this computer: free disk space, memory use, battery, IP address, uptime, system "
    "version, the connected Wi-Fi network or the CPU load. Changes nothing.":
        "Bu bilgisayarla ilgili bir soruyu yanıtlar: boş disk alanı, bellek kullanımı, pil, IP adresi, açık kalma "
        "süresi, sistem sürümü, bağlı Wi-Fi ağı ya da işlemci yükü. Hiçbir şeyi değiştirmez.",
    "what to look up": "neye bakılacağı",
    "Looking up: {topic}.": "Bakılıyor: {topic}.",
    "read-only: os.statvfs, /proc, /sys/class/power_supply, /etc/os-release; ip -j addr show; nmcli -t; "
    "gnome-shell --version":
        "yalnızca okur: os.statvfs, /proc, /sys/class/power_supply, /etc/os-release; ip -j addr show; nmcli -t; "
        "gnome-shell --version",
    "run here (WSL2) against the real /proc and a fixture; battery and Wi-Fi only with fixtures":
        "burada (WSL2) gerçek /proc'a ve deneme verilerine karşı çalıştırıldı; pil ve Wi-Fi yalnızca deneme verileriyle",
    # reminders.py
    "in {n} minute ({clock})": "{n} dakika sonra ({clock})",
    "A reminder will be shown {when}: “{text}”.": "{when} bir hatırlatma gösterilecek: “{text}”.",
    "A timer will go off {when}.": "Zamanlayıcı {when} çalacak.",
    "Reminder set for {clock}: “{text}”.": "Hatırlatma saat {clock} için kuruldu: “{text}”.",
    "Timer set for {clock}.": "Zamanlayıcı saat {clock} için kuruldu.",
    "save the reminder ({path})": "hatırlatmayı kaydet ({path})",
    "delete {path}": "{path} dosyasını sil",
    "Nothing to undo: that reminder has already gone off or was cancelled.":
        "Geri alınacak bir şey yok: o hatırlatma çoktan çaldı ya da iptal edildi.",
    "The reminder will be cancelled.": "Hatırlatma iptal edilecek.",
    "No reminders are pending.": "Bekleyen hatırlatma yok.",
    "timer": "zamanlayıcı",
    "{when}: {what}": "{when}: {what}",
    "{n} reminder: {list}.": "{n} hatırlatma: {list}.",
    "{n} reminder will be cancelled: {list}.": "{n} hatırlatma iptal edilecek: {list}.",
    "Reminder": "Hatırlatma",
    "Shows a reminder (a notification) after the given number of minutes; without a text it is a timer.":
        "Verilen dakika sonra bir hatırlatma (bildirim) gösterir; metin yoksa zamanlayıcıdır.",
    "in how many minutes (1-1440)": "kaç dakika sonra (1-1440)",
    "what to remind of (may be empty)": "neyin hatırlatılacağı (boş olabilir)",
    "a state file in ~/.local/state/nlsh/reminders + systemd-run --user --on-active=N (transient timer running "
    "`nlsh reminder-fire --id <id>`; the text is never on a command line); notification through "
    "org.freedesktop.Notifications":
        "~/.local/state/nlsh/reminders içinde bir durum dosyası + systemd-run --user --on-active=N (`nlsh "
        "reminder-fire --id <id>` çalıştıran geçici zamanlayıcı; metin hiçbir komut satırına girmez); bildirim "
        "org.freedesktop.Notifications ile",
    "argv and state files tested here; the timer and the notification not run in a GNOME session; lost on reboot "
    "or logout":
        "argv ve durum dosyaları burada sınandı; zamanlayıcı ve bildirim bir GNOME oturumunda çalıştırılmadı; "
        "yeniden başlatınca ya da oturum kapanınca kaybolur",
    "Pending reminders": "Bekleyen hatırlatmalar",
    "Lists the reminders that have not gone off yet.": "Henüz çalmamış hatırlatmaları listeler.",
    "Looking up the pending reminders.": "Bekleyen hatırlatmalara bakılıyor.",
    "reads ~/.local/state/nlsh/reminders; systemctl --user is-active for the ones that are due":
        "~/.local/state/nlsh/reminders okunur; zamanı geçenler için systemctl --user is-active",
    "tested here with state files": "burada durum dosyalarıyla sınandı",
    "Cancel reminders": "Hatırlatmaları iptal et",
    "Cancels the most recent reminder, or all of them.": "En son kurulan hatırlatmayı ya da hepsini iptal eder.",
    "which ones": "hangileri",
    "the most recent": "en son kurulan",
    "all": "hepsi",
    "Cancelled.": "İptal edildi.",
    "systemctl --user stop nlsh-reminder-<id>.timer and the state file is deleted":
        "systemctl --user stop nlsh-reminder-<id>.timer ve durum dosyası silinir",
    "argv tested here, not run in a GNOME session": "argv burada sınandı, bir GNOME oturumunda çalıştırılmadı",
    "Timer": "Zamanlayıcı",
    "{n} minute is up.": "{n} dakika doldu.",
    # doctor.py
    "Could not read the user-defined actions: {error}": "Kullanıcı tanımlı eylemler okunamadı: {error}",
    "{n} user-defined action loaded ({ids})": "{n} kullanıcı tanımlı eylem yüklendi ({ids})",
    "User-defined action not loaded: {error}": "Kullanıcı tanımlı eylem yüklenmedi: {error}",
    "Some desktop actions will not work; missing programs (package): {list}":
        "Bazı masaüstü eylemleri çalışmayacak; eksik programlar (paket): {list}",
    "The programs the desktop actions use are installed": "Masaüstü eylemlerinin kullandığı programlar kurulu",
    # plugins.py
    "'{key}' is missing.": "'{key}' eksik.",
    "'{key}' must be a text or a table with at least 'en'.": "'{key}' bir metin ya da en az 'en' içeren bir tablo olmalı.",
    "'{key}': bad language entry {entry}.": "'{key}': geçersiz dil girdisi {entry}.",
    "'{key}' ({lang}) must be one line of at most {limit} characters.":
        "'{key}' ({lang}) en fazla {limit} karakterlik tek bir satır olmalı.",
    "'argv' must be a list of 1 to 5 commands, each a list of strings.":
        "'argv' 1 ile 5 arasında komuttan oluşan bir liste olmalı; her komut bir metin listesidir.",
    "The program must be a plain name or an absolute path: {program}.":
        "Program yalın bir ad ya da mutlak bir yol olmalı: {program}.",
    "{program} is not allowed: user-defined actions run one program with fixed arguments, never a shell or code "
    "given as text.":
        "{program} kullanılamaz: kullanıcı tanımlı eylemler sabit bağımsız değişkenlerle tek bir program çalıştırır; "
        "asla bir kabuk ya da metin olarak verilmiş kod çalıştırmaz.",
    "{arg} uses an unknown parameter '{name}'.": "{arg} bilinmeyen bir parametre kullanıyor: '{name}'.",
    "'{{{name}|..|..}}' is only for bool parameters.": "'{{{name}|..|..}}' yalnızca bool parametreler içindir.",
    "The program itself cannot be a placeholder.": "Programın kendisi bir yer tutucu olamaz.",
    "Unbalanced braces in {arg}.": "{arg} içindeki süslü ayraçlar dengesiz.",
    "'{key}' uses an unknown parameter '{name}'.": "'{key}' bilinmeyen bir parametre kullanıyor: '{name}'.",
    "Each [[param]] must be a table.": "Her [[param]] bir tablo olmalı.",
    "Unknown keys in [[param]]: {keys}.": "[[param]] içinde bilinmeyen anahtarlar: {keys}.",
    "Bad parameter name: {name}.": "Geçersiz parametre adı: {name}.",
    "'{name}': default must be true or false.": "'{name}': varsayılan true ya da false olmalı.",
    "'{name}': an int needs min < max (whole numbers, at most a million).":
        "'{name}': int için min < max gerekir (tam sayılar, en fazla bir milyon).",
    "'{name}': default must be a whole number between min and max.":
        "'{name}': varsayılan, min ile max arasında bir tam sayı olmalı.",
    "'{name}': 'values' must be 1 to 20 different words (letters, digits, _ . : @ % + = , / -).":
        "'{name}': 'values' 1 ile 20 arasında farklı sözcük olmalı (harf, rakam, _ . : @ % + = , / -).",
    "'{name}': 'labels' must be a table keyed by the values.": "'{name}': 'labels' değerlerle anahtarlanmış bir tablo olmalı.",
    "'{name}': default must be one of the values.": "'{name}': varsayılan, değerlerden biri olmalı.",
    "'{name}': a folder parameter has no default.": "'{name}': klasör parametresinin varsayılanı olmaz.",
    "'{name}': type must be bool, int, enum or folder.": "'{name}': tür bool, int, enum ya da folder olmalı.",
    "not a TOML table": "bir TOML tablosu değil",
    "Unknown keys: {keys}.": "Bilinmeyen anahtarlar: {keys}.",
    "'id' must be 2-40 characters: a-z, 0-9 and _, starting with a letter.":
        "'id' 2-40 karakter olmalı: a-z, 0-9 ve _; bir harfle başlamalı.",
    "The id '{id}' is already taken (built-in or another file).":
        "'{id}' kimliği zaten kullanılıyor (yerleşik bir eylem ya da başka bir dosya).",
    "'prompt' must be one line of at most 300 characters.": "'prompt' en fazla 300 karakterlik tek bir satır olmalı.",
    "'risk' must be \"safe\" or \"confirm\".": "'risk' \"safe\" ya da \"confirm\" olmalı.",
    "'launch' must be true or false.": "'launch' true ya da false olmalı.",
    "At most {n} [[param]] tables.": "En fazla {n} [[param]] tablosu olabilir.",
    "Parameter '{name}' is defined twice.": "'{name}' parametresi iki kez tanımlanmış.",
    "This will run: {command}": "Şu çalıştırılacak: {command}",
    "defined by the user; not checked by nlsh": "kullanıcı tanımladı; nlsh denetlemedi",
    "the directory belongs to someone else or is writable by others; its actions are not loaded":
        "dizin başka birine ait ya da başkalarınca yazılabilir; içindeki eylemler yüklenmedi",
    "{path}: not loaded: the file must belong to you or root and must not be writable by others.":
        "{path}: yüklenmedi: dosya size ya da root'a ait olmalı ve başkalarınca yazılabilir olmamalı.",
    "{path}: not loaded: larger than {n} KiB.": "{path}: yüklenmedi: {n} KiB'den büyük.",
    "{path}: not loaded: at most {n} user-defined actions.": "{path}: yüklenmedi: en fazla {n} kullanıcı tanımlı eylem olabilir.",
    "Python 3.11+ is needed to read it.": "Okumak için Python 3.11+ gerekli.",
    "this tells how much space is free on the disks, not how big a folder is.":
        "bu, disklerde ne kadar boş yer kaldığını söyler; bir klasörün boyutunu değil.",
    "this tells how much space is free, not which disks and partitions there are.":
        "bu, ne kadar boş yer kaldığını söyler; hangi disklerin ve bölümlerin olduğunu değil.",
    "this looks like work for a shell command.": "bu bir kabuk komutunun işi gibi görünüyor.",
    "Skipped (it cannot be undone any more): {what} - {reason}":
        "Atlandı (artık geri alınamıyor): {what} - {reason}",
    "The action prompt is about {n} tokens ({apps} applications): close to a 4096-token context; Ollama: set "
    "OLLAMA_CONTEXT_LENGTH=8192, or remove user-defined actions":
        "Eylem istemi yaklaşık {n} token ({apps} uygulama): 4096 tokenlık bağlama yakın; Ollama için "
        "OLLAMA_CONTEXT_LENGTH=8192 ayarlayın ya da kullanıcı tanımlı eylemleri azaltın",
    "Action prompt: about {n} tokens ({actions} actions, {apps} applications)":
        "Eylem istemi: yaklaşık {n} token ({actions} eylem, {apps} uygulama)",
    # --- end 0.5.0 ---

    # --- 0.6.0: voice control (audio.py, capture.py, stt.py, voice.py, voicesetup.py, cli.py, gui.py,
    # --- doctor.py) and the preview-only Windows backend (windows.py, service.py, usersetup.py) ---
    # audio.py
    "Unsupported WAV sample width: {bits} bits.": "Desteklenmeyen WAV örnek genişliği: {bits} bit.",
    "File not found: {path}": "Dosya bulunamadı: {path}",
    "Cannot read the WAV file {path}: {error} (a PCM .wav file is needed).":
        "WAV dosyası okunamadı ({path}): {error} (PCM bir .wav dosyası gerekir).",
    "The WAV file {path} has no audio.": "{path} WAV dosyasında ses yok.",
    # capture.py
    "Cannot start the recorder {name}: {error}": "Kayıt programı {name} başlatılamadı: {error}",
    "The recorder {name} stopped: {error}": "Kayıt programı {name} durdu: {error}",
    "the default source": "varsayılan kaynak",
    "PipeWire has no default input device (no microphone?)":
        "PipeWire'da varsayılan giriş aygıtı yok (mikrofon yok mu?)",
    "cannot connect to PipeWire": "PipeWire'a bağlanılamıyor",
    "arecord lists no capture device": "arecord hiçbir kayıt aygıtı listelemiyor",
    "no tool to list input devices (wpctl, arecord)": "giriş aygıtlarını listeleyecek araç yok (wpctl, arecord)",
    "Windows reports no recording device (no microphone?)":
        "Windows hiçbir kayıt aygıtı bildirmiyor (mikrofon yok mu?)",
    "the default recording device": "varsayılan kayıt aygıtı",
    "Cannot open the microphone: {error}": "Mikrofon açılamadı: {error}",
    "The microphone failed: {error}": "Mikrofon hatası: {error}",
    "No recorder program found (pw-record from pipewire-bin, or arecord from alsa-utils; both come with the "
    "Ubuntu desktop).":
        "Kayıt programı bulunamadı (pipewire-bin paketinden pw-record ya da alsa-utils paketinden arecord; "
        "ikisi de Ubuntu masaüstüyle gelir).",
    # stt.py
    "the default: English and Turkish": "varsayılan: İngilizce ve Türkçe",
    "The speech engine was not found: {path}": "Konuşma motoru bulunamadı: {path}",
    "The speech engine did not finish in {seconds} seconds.": "Konuşma motoru {seconds} saniyede bitmedi.",
    "Cannot run the speech engine ({path}): {error}": "Konuşma motoru çalıştırılamadı ({path}): {error}",
    "The speech engine cannot start: a DLL is missing. whisper.cpp needs the Microsoft Visual C++ "
    "Redistributable (x64); install it from Microsoft (https://aka.ms/vs/17/release/vc_redist.x64.exe), then "
    "try again.":
        "Konuşma motoru başlayamıyor: bir DLL eksik. whisper.cpp, Microsoft Visual C++ Redistributable (x64) "
        "gerektirir; Microsoft'tan kurun (https://aka.ms/vs/17/release/vc_redist.x64.exe), sonra yeniden deneyin.",
    "The speech engine cannot start: libgomp.so.1 is missing (sudo apt install libgomp1).":
        "Konuşma motoru başlayamıyor: libgomp.so.1 eksik (sudo apt install libgomp1).",
    "The speech engine failed: {error}": "Konuşma motoru hata verdi: {error}",
    "The speech engine in the voice_engine setting was not found: {path}":
        "voice_engine ayarındaki konuşma motoru bulunamadı: {path}",
    "Voice control is not set up yet: the speech engine is missing. To set it up: ai voice setup":
        "Sesli komut henüz kurulu değil: konuşma motoru eksik. Kurmak için: ai voice setup",
    "The speech model was not found ({path}). To download it: ai voice setup":
        "Konuşma modeli bulunamadı ({path}). İndirmek için: ai voice setup",
    # voice.py
    "The microphone delivered only digital silence. Check Settings > Privacy & security > Microphone (\"Let "
    "desktop apps access your microphone\" must be on) and the input device in Settings > System > Sound.":
        "Mikrofon yalnızca dijital sessizlik verdi. Ayarlar > Gizlilik ve güvenlik > Mikrofon bölümüne bakın "
        "(\"Masaüstü uygulamalarının mikrofonunuza erişmesine izin ver\" açık olmalı) ve Ayarlar > Sistem > Ses "
        "bölümündeki giriş aygıtını denetleyin.",
    "The microphone delivered only digital silence. Check the input device and that it is not muted in "
    "Settings > Sound.":
        "Mikrofon yalnızca dijital sessizlik verdi. Ayarlar > Ses bölümünde giriş aygıtını ve sessize "
        "alınmadığını denetleyin.",
    "listening… (Enter: stop)": "dinleniyor… (Enter: durdur)",
    # voicesetup.py
    "{n} MB": "{n} MB",
    "Unsafe path in the archive: {name}": "Arşivde güvensiz yol: {name}",
    "Cannot unpack {archive}: {error}": "{archive} açılamadı: {error}",
    "The engine archive did not contain {exe}.": "Motor arşivinde {exe} yoktu.",
    "Unknown model: {name} (known: {names})": "Bilinmeyen model: {name} (bilinenler: {names})",
    "nlsh {version} voice setup": "nlsh {version} sesli komut kurulumu",
    "Everything goes into {path} (remove that folder to remove it all).":
        "Her şey {path} klasörüne gider (hepsini kaldırmak için o klasörü silin).",
    "found: {path}": "bulundu: {path}",
    "free disk space: {free}": "boş disk alanı: {free}",
    "Download {size} now? [y/N] ": "{size} şimdi indirilsin mi? [e/H] ",
    "Nothing was downloaded. Voice control needs both; later: ai voice setup":
        "Hiçbir şey indirilmedi. Sesli komut ikisine de ihtiyaç duyar; daha sonra: ai voice setup",
    "speech engine…": "konuşma motoru…",
    "installed: {path}": "kuruldu: {path}",
    "speech model…": "konuşma modeli…",
    "downloaded: {path}": "indirildi: {path}",
    "3/3 Check": "3/3 Denetim",
    "the engine starts{version}": "motor çalışıyor{version}",
    "recorder: {name}": "kayıt programı: {name}",
    "input device: {device}": "giriş aygıtı: {device}",
    "To use this model, set voice_model = \"{name}\" in {path}.":
        "Bu modeli kullanmak için {path} dosyasında voice_model = \"{name}\" yapın.",
    "Ready. Try it: ai voice   (or with a file: ai voice --file speech.wav --dry-run)":
        "Hazır. Deneyin: ai voice   (ya da bir dosyayla: ai voice --file konusma.wav --dry-run)",
    # cli.py
    "Suggested shell command (dry run; nlsh never runs it):":
        "Önerilen kabuk komutu (deneme; nlsh onu hiçbir zaman çalıştırmaz):",
    "nlshd needs Unix sockets; on this system nlsh runs every request in its own process.":
        "nlshd Unix soketlerine ihtiyaç duyar; bu sistemde nlsh her isteği kendi sürecinde çalıştırır.",
    "Press Enter and speak; Enter again stops (a pause or {seconds} s also stop).":
        "Enter'a basın ve konuşun; yeniden Enter durdurur (bir duraklama ya da {seconds} sn de durdurur).",
    "Listening (at most {seconds} s)…": "Dinleniyor (en çok {seconds} sn)…",
    "recognising…": "tanınıyor…",
    "No speech was heard (only silence or noise).": "Konuşma duyulmadı (yalnızca sessizlik ya da gürültü).",
    "Nothing was recognised; try again a little closer to the microphone.":
        "Hiçbir şey tanınamadı; mikrofona biraz daha yakın konuşarak yeniden deneyin.",
    "Heard: “{text}”": "Duyulan: “{text}”",
    "({language}, {seconds} s)": "({language}, {seconds} sn)",
    # gui.py
    "Voice control is not set up yet: ai voice setup": "Sesli komut henüz kurulu değil: ai voice setup",
    "Listening… speak now; the microphone button or Ctrl+M again stops (so does a pause).":
        "Dinleniyor… şimdi konuşun; mikrofon düğmesi ya da yeniden Ctrl+M durdurur (bir duraklama da).",
    "Heard: “{text}”. Press Enter to send it, or correct it first.":
        "Duyulan: “{text}”. Göndermek için Enter'a basın ya da önce düzeltin.",
    "Stop listening (Ctrl+M)": "Dinlemeyi durdur (Ctrl+M)",
    "Speak the request (Ctrl+M)": "İsteği söyleyin (Ctrl+M)",
    # doctor.py
    "Speech engine: {path}": "Konuşma motoru: {path}",
    "Speech model: {path}": "Konuşma modeli: {path}",
    "Voice control (optional) is not set up; to set it up: ai voice setup":
        "Sesli komut (isteğe bağlı) kurulu değil; kurmak için: ai voice setup",
    "Recorder: {name}": "Kayıt programı: {name}",
    "Default input device: {device}": "Varsayılan giriş aygıtı: {device}",
    "Input device: {device}": "Giriş aygıtı: {device}",
    "Installation: source tree ({root})": "Kurulum: kaynak ağacı ({root})",
    "nlshd is not used on Windows: every request runs in this process":
        "Windows'ta nlshd kullanılmaz: her istek bu süreçte çalışır",
    # service.py, usersetup.py
    "nlshd is not available on this system (no Unix sockets); set daemon = \"auto\".":
        "nlshd bu sistemde kullanılamaz (Unix soketi yok); daemon = \"auto\" yapın.",
    # stt.py, voicesetup.py: the sherpa-onnx engine
    'faster and smaller, but weak in Turkish':
        'daha hızlı ve küçük, ama Türkçede zayıf',
    'The speech engine cannot start: a DLL next to it is missing. Install it again: ai voice setup':
        'Konuşma motoru başlayamıyor: yanındaki bir DLL eksik. Yeniden kurun: ai voice setup',
    'The speech engine gave no result.':
        'Konuşma motoru bir sonuç vermedi.',
    'Unknown speech engine: {path} (expected sherpa-onnx-offline or whisper-cli).':
        'Bilinmeyen konuşma motoru: {path} (sherpa-onnx-offline ya da whisper-cli bekleniyordu).',
    'whisper-cli needs a ggml model file: set voice_model to its path.':
        'whisper-cli bir ggml model dosyası ister: voice_model ayarını o dosyanın yoluna ayarlayın.',
    '1/3 Speech engine: sherpa-onnx (sherpa-onnx-offline)':
        '1/3 Konuşma motoru: sherpa-onnx (sherpa-onnx-offline)',
    'No checksum is known for {file}; not downloading it.':
        '{file} için bilinen bir sağlama değeri yok; indirilmiyor.',
    'The downloaded file is not the expected one (size {got} instead of {size}, or a different checksum); it was deleted. Nothing was installed.':
        'İndirilen dosya beklenen dosya değil ({size} yerine {got} boyutunda ya da sağlama değeri farklı); silindi. Hiçbir şey kurulmadı.',
    '2/3 Speech model (whisper.cpp): {path}':
        '2/3 Konuşma modeli (whisper.cpp): {path}',
    '2/3 Speech model: Whisper {name} ({note})':
        '2/3 Konuşma modeli: Whisper {name} ({note})',
    'Each file is checked against its published checksum before it is used.':
        'Her dosya kullanılmadan önce yayımlanmış sağlama değeriyle denetlenir.',
    'not downloaded. Download: {files} files, {size}, from Hugging Face ({repo}); it needs about {ram} MB of RAM while it transcribes':
        "indirilmemiş. İndirilecek: Hugging Face'ten ({repo}) {files} dosya, {size}; yazıya dökerken yaklaşık {ram} MB RAM kullanır",
    'There is no prebuilt sherpa-onnx for this system ({system} {machine}). Build sherpa-onnx (or whisper.cpp) yourself and set voice_engine to its sherpa-onnx-offline (or whisper-cli).':
        "Bu sistem için hazır derlenmiş sherpa-onnx yok ({system} {machine}). sherpa-onnx'i (ya da whisper.cpp'yi) kendiniz derleyin ve voice_engine ayarını onun sherpa-onnx-offline (ya da whisper-cli) programına ayarlayın.",
    'not installed. Download: sherpa-onnx {release} {file} ({size}) from GitHub':
        "kurulu değil. İndirilecek: GitHub'dan sherpa-onnx {release} {file} ({size})",
    # --- end 0.6.0 ---
    # --- 0.7.0: PowerShell suggestions (prompts, suggest, pwsh, pssafety, explain, broker, service) ---
    'Remove-Item -Recurse: permanently deletes folders with everything in them (no Recycle Bin).':
        "Remove-Item -Recurse: klasörleri içindekilerle birlikte kalıcı olarak siler (Geri Dönüşüm Kutusu'na gitmez).",
    "Targets a whole drive, the user's home folder, the Windows folder or everything here!":
        'Bütün bir sürücüyü, kullanıcının ev klasörünü, Windows klasörünü veya buradaki her şeyi hedefliyor!',
    'Remove-Item -Force: also deletes hidden and read-only files.':
        'Remove-Item -Force: gizli ve salt okunur dosyaları da siler.',
    'Deletes everything the search finds.': 'Aramanın bulduğu her şeyi siler.',
    'Deletes registry keys or values (Windows settings may break).':
        'Kayıt defteri anahtarlarını veya değerlerini siler (Windows ayarları bozulabilir).',
    'Changes system-wide registry settings (HKLM).':
        'Sistem genelindeki kayıt defteri ayarlarını değiştirir (HKLM).',
    'Weakens the script execution policy: scripts run without checks.':
        'Betik yürütme ilkesini gevşetir: betikler denetlenmeden çalışır.',
    'Runs with administrator privileges.': 'Yönetici yetkisiyle çalışır.',
    'Empties the Recycle Bin: the files in it are deleted for good.':
        "Geri Dönüşüm Kutusu'nu boşaltır: içindeki dosyalar kalıcı olarak silinir.",
    'Deletes shadow copies or backups (restore points are lost).':
        'Gölge kopyaları veya yedekleri siler (geri yükleme noktaları kaybolur).',
    'Changes the Windows boot configuration: the system may not start.':
        'Windows önyükleme yapılandırmasını değiştirir: sistem açılmayabilir.',
    'Turns off or weakens Microsoft Defender protection.':
        'Microsoft Defender korumasını kapatır veya zayıflatır.',
    'cipher /w: wipes the free space of the drive; deleted files can no longer be recovered.':
        'cipher /w: sürücünün boş alanını siler; silinmiş dosyalar artık kurtarılamaz.',
    'Takes ownership of files or gives everyone access to them.':
        'Dosyaların sahipliğini alır veya herkese erişim izni verir.',
    'Permanently changes an environment variable (setx also cuts values to 1024 characters).':
        'Bir ortam değişkenini kalıcı olarak değiştirir (setx ayrıca değerleri 1024 karakterde keser).',
    '{name} has no parameter -{parameter}.': '{name} komutunun -{parameter} diye bir parametresi yok.',
    '{name}: the parameter -{parameter} is ambiguous ({matches}).':
        '{name}: -{parameter} parametresi belirsiz ({matches}).',
    '{name}: the parameter -{parameter} is given more than once.':
        '{name}: -{parameter} parametresi birden fazla kez verilmiş.',
    '{name}: the parameter -{parameter} needs a value.': '{name}: -{parameter} parametresi bir değer ister.',
    # --- end 0.7.0 PowerShell suggestions ---
    # --- 0.7.0: Windows actions (windows, winapi, winsysinfo, winreminders, plugins, doctor) ---
    # windows.py
    "Recycle Bin": "Geri Dönüşüm Kutusu",
    "Windows refused: {error}": "Windows reddetti: {error}",
    "ShellExecuteW \"open\" {target}": "ShellExecuteW \"open\" {target}",
    "registry HKCU\\{key}: AppsUseLightTheme={apps}, SystemUsesLightTheme={system}; then WM_SETTINGCHANGE \"ImmersiveColorSet\"":
        "kayıt defteri HKCU\\{key}: AppsUseLightTheme={apps}, SystemUsesLightTheme={system}; ardından WM_SETTINGCHANGE \"ImmersiveColorSet\"",
    "default playback device": "varsayılan çalma aygıtı",
    "default microphone": "varsayılan mikrofon",
    "There is no playback device (speakers or headphones).": "Çalma aygıtı (hoparlör ya da kulaklık) yok.",
    "There is no microphone.": "Mikrofon yok.",
    "IAudioEndpointVolume of the {device}: SetMasterVolumeLevelScalar({level}), SetMute(FALSE)":
        "{device} için IAudioEndpointVolume: SetMasterVolumeLevelScalar({level}), SetMute(FALSE)",
    "IAudioEndpointVolume of the {device}: +{step} points (at most 100), SetMute(FALSE)":
        "{device} için IAudioEndpointVolume: +{step} puan (en çok 100), SetMute(FALSE)",
    "IAudioEndpointVolume of the {device}: -{step} points (at least 0)":
        "{device} için IAudioEndpointVolume: -{step} puan (en az 0)",
    "IAudioEndpointVolume of the {device}: SetMute({value})": "{device} için IAudioEndpointVolume: SetMute({value})",
    "IAudioEndpointVolume of the {device}: level {level}%, mute {mute}":
        "{device} için IAudioEndpointVolume: düzey %{level}, sessiz {mute}",
    "No media player is reporting to Windows' media controls (players and browsers that show up in the media flyout can be controlled).":
        "Windows'un medya denetimlerine bilgi veren bir oynatıcı yok (medya açılır penceresinde görünen oynatıcılar ve tarayıcılar denetlenebilir).",
    "The media player did not accept the command.": "Medya oynatıcı komutu kabul etmedi.",
    "Windows PowerShell: GlobalSystemMediaTransportControlsSessionManager, current session {method}()":
        "Windows PowerShell: GlobalSystemMediaTransportControlsSessionManager, geçerli oturum {method}()",
    "SendInput: the {key} key": "SendInput: {key} tuşu",
    "Cannot tell which program belongs to '{app}' (a Store app); close it from its window.":
        "'{app}' uygulamasının hangi programa ait olduğu anlaşılamıyor (bir Store uygulaması); onu kendi penceresinden kapatın.",
    "'{app}' is part of the Windows shell; nlsh does not close it.":
        "'{app}' Windows kabuğunun bir parçası; nlsh onu kapatmaz.",
    "'{app}' has no open window to close.": "'{app}' uygulamasının kapatılacak açık bir penceresi yok.",
    "WM_CLOSE to the windows of {program} (only your own processes)":
        "{program} pencerelerine WM_CLOSE (yalnızca sizin süreçleriniz)",
    "Network & internet": "Ağ ve internet",
    "VPN": "VPN",
    "Bluetooth & devices": "Bluetooth ve cihazlar",
    "Display": "Ekran",
    "Night light": "Gece ışığı",
    "Power & battery": "Güç ve pil",
    "Storage": "Depolama",
    "Typing (keyboard)": "Yazma (klavye)",
    "Mouse & touchpad": "Fare ve dokunmatik yüzey",
    "Printers & scanners": "Yazıcılar ve tarayıcılar",
    "Personalization": "Kişiselleştirme",
    "Taskbar": "Görev çubuğu",
    "Installed apps": "Yüklü uygulamalar",
    "Default apps": "Varsayılan uygulamalar",
    "Email & accounts": "E-posta ve hesaplar",
    "Date & time": "Tarih ve saat",
    "Language & region": "Dil ve bölge",
    "Privacy & security": "Gizlilik ve güvenlik",
    "Windows Update": "Windows Update",
    "{files} in '{source}' will be moved to the Recycle Bin: {names}.":
        "'{source}' içindeki {files} Geri Dönüşüm Kutusuna taşınacak: {names}.",
    "SHFileOperationW FO_DELETE with FOF_ALLOWUNDO (to the Recycle Bin): {n} file: {names}":
        "SHFileOperationW FO_DELETE, FOF_ALLOWUNDO ile (Geri Dönüşüm Kutusuna): {n} dosya: {names}",
    "Something else is now at {path}; it is not overwritten.":
        "{path} konumunda artık başka bir şey var; üzerine yazılmaz.",
    "The folder {path} is gone; the file stays in the Recycle Bin.":
        "{path} klasörü artık yok; dosya Geri Dönüşüm Kutusunda kalıyor.",
    "restore from the Recycle Bin: {src} -> {dst}": "Geri Dönüşüm Kutusundan geri yükle: {src} -> {dst}",
    "Nothing can be undone: the files are no longer in the Recycle Bin, or something else is now in their old place.":
        "Geri alınacak bir şey yok: dosyalar artık Geri Dönüşüm Kutusunda değil ya da eski yerlerinde artık başka bir şey var.",
    "{n} file will be restored from the Recycle Bin.": "{n} dosya Geri Dönüşüm Kutusundan geri yüklenecek.",
    "{n} copy will be moved to the Recycle Bin: {names}.": "{n} kopya Geri Dönüşüm Kutusuna taşınacak: {names}.",
    "The Recycle Bin is already empty.": "Geri Dönüşüm Kutusu zaten boş.",
    "The Recycle Bin will be emptied: {n} item will be deleted permanently.":
        "Geri Dönüşüm Kutusu boşaltılacak: {n} öge kalıcı olarak silinecek.",
    "PowerSetUserConfiguredACPowerMode and ...DCPowerMode: {mode}":
        "PowerSetUserConfiguredACPowerMode ve ...DCPowerMode: {mode}",
    "PowerSetUserConfiguredACPowerMode: {ac}; PowerSetUserConfiguredDCPowerMode: {dc}":
        "PowerSetUserConfiguredACPowerMode: {ac}; PowerSetUserConfiguredDCPowerMode: {dc}",
    "Cannot read the screen brightness (WMI WmiMonitorBrightness did not answer).":
        "Ekran parlaklığı okunamıyor (WMI WmiMonitorBrightness yanıt vermedi).",
    "winreg: HKCU ... Themes\\Personalize AppsUseLightTheme and SystemUsesLightTheme (apps and Windows), then SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, \"ImmersiveColorSet\")":
        "winreg: HKCU ... Themes\\Personalize AppsUseLightTheme ve SystemUsesLightTheme (uygulamalar ve Windows), ardından SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, \"ImmersiveColorSet\")",
    "run here on Windows 11 25H2, writing the values that were already set":
        "burada Windows 11 25H2'de, zaten ayarlı olan değerler yazılarak çalıştırıldı",
    "Core Audio IAudioEndpointVolume of the default playback device (ctypes COM: MMDeviceEnumerator -> GetDefaultAudioEndpoint(eRender, eMultimedia) -> Activate)":
        "varsayılan çalma aygıtının Core Audio IAudioEndpointVolume arabirimi (ctypes COM: MMDeviceEnumerator -> GetDefaultAudioEndpoint(eRender, eMultimedia) -> Activate)",
    "run here on Windows 11 25H2, setting the level and mute state that were already set":
        "burada Windows 11 25H2'de, zaten ayarlı olan düzey ve sessiz durumu yazılarak çalıştırıldı",
    "Core Audio IAudioEndpointVolume::SetMute of the default recording device (eCapture)":
        "varsayılan kayıt aygıtının Core Audio IAudioEndpointVolume::SetMute çağrısı (eCapture)",
    "run here on Windows 11 25H2, setting the mute state that was already set":
        "burada Windows 11 25H2'de, zaten ayarlı olan sessiz durumu yazılarak çalıştırıldı",
    "WMI through Windows PowerShell: WmiMonitorBrightness (read) and WmiMonitorBrightnessMethods.WmiSetBrightness (internal laptop screens only)":
        "Windows PowerShell üzerinden WMI: WmiMonitorBrightness (okuma) ve WmiMonitorBrightnessMethods.WmiSetBrightness (yalnızca dizüstü bilgisayarların kendi ekranı)",
    "run here on a laptop (Windows 11 25H2), setting the brightness that was already set; external monitors are not supported":
        "burada bir dizüstü bilgisayarda (Windows 11 25H2), zaten ayarlı olan parlaklık yazılarak çalıştırıldı; harici monitörler desteklenmez",
    "LockWorkStation (user32)": "LockWorkStation (user32)",
    "documented; not run (it would lock the screen)": "belgelenmiş; çalıştırılmadı (ekranı kilitlerdi)",
    "play / pause: the current media session (Windows.Media.Control GlobalSystemMediaTransportControlsSessionManager, through Windows PowerShell) TryPlayAsync / TryPauseAsync, so playing and pausing are told apart; play/pause, next, previous: SendInput of the media keys (VK_MEDIA_PLAY_PAUSE, VK_MEDIA_NEXT_TRACK, VK_MEDIA_PREV_TRACK)":
        "çal / duraklat: geçerli medya oturumu (Windows.Media.Control GlobalSystemMediaTransportControlsSessionManager, Windows PowerShell üzerinden) TryPlayAsync / TryPauseAsync, böylece çalmak ve duraklatmak ayırt edilir; çal-duraklat, sonraki, önceki: medya tuşlarının SendInput ile gönderilmesi (VK_MEDIA_PLAY_PAUSE, VK_MEDIA_NEXT_TRACK, VK_MEDIA_PREV_TRACK)",
    "the media session was read here (Windows 11 25H2); no media command or key was sent":
        "medya oturumu burada okundu (Windows 11 25H2); hiçbir medya komutu ya da tuşu gönderilmedi",
    "ShellExecuteW of shell:AppsFolder\\<AppID> (the Start menu's entry, Store apps included); the list comes from Get-StartApps (Windows PowerShell), cached until the Start menu changes":
        "shell:AppsFolder\\<AppID> için ShellExecuteW (Başlat menüsündeki girdi, Store uygulamaları dahil); liste Get-StartApps'ten (Windows PowerShell) gelir, Başlat menüsü değişene kadar önbellekte tutulur",
    "the list and the shell:AppsFolder names were read here (Windows 11 25H2); nothing was opened":
        "liste ve shell:AppsFolder adları burada okundu (Windows 11 25H2); hiçbir şey açılmadı",
    "PostMessageW(WM_CLOSE) to the visible top-level windows of the application's program (the program of its Start-menu entry or shortcut; only your own processes): the same as its close button. Store apps and the Windows shell are refused":
        "uygulamanın programının görünür üst düzey pencerelerine PostMessageW(WM_CLOSE) (Başlat menüsü girdisinin ya da kısayolunun programı; yalnızca sizin süreçleriniz): kapat düğmesiyle aynısı. Store uygulamaları ve Windows kabuğu reddedilir",
    "the process and window lookup was run here; no window was closed":
        "süreç ve pencere araması burada çalıştırıldı; hiçbir pencere kapatılmadı",
    "Opens a known folder (Desktop, Documents, Downloads, the home folder, the Recycle Bin...) in File Explorer.":
        "Bilinen bir klasörü (Masaüstü, Belgeler, İndirilenler, ev klasörü, Geri Dönüşüm Kutusu...) Dosya Gezgini'nde açar.",
    "ShellExecuteW \"open\" of the known folder (SHGetKnownFolderPath; the Recycle Bin: shell:RecycleBinFolder)":
        "bilinen klasör için ShellExecuteW \"open\" (SHGetKnownFolderPath; Geri Dönüşüm Kutusu: shell:RecycleBinFolder)",
    "the folder paths were read here; nothing was opened": "klasör yolları burada okundu; hiçbir şey açılmadı",
    "ShellExecuteW of an ms-settings: page (the pages Microsoft documents for Windows 11)":
        "bir ms-settings: sayfası için ShellExecuteW (Microsoft'un Windows 11 için belgelediği sayfalar)",
    "page names from Microsoft's ms-settings: list; not opened here":
        "sayfa adları Microsoft'un ms-settings: listesinden; burada açılmadı",
    "ShellExecuteW \"open\" of the http(s) address (the default browser); only http and https, a real host name, no user:password@ part":
        "http(s) adresi için ShellExecuteW \"open\" (varsayılan tarayıcı); yalnızca http ve https, gerçek bir sunucu adı, kullanıcı:parola@ bölümü yok",
    "address checks tested here; nothing was opened": "adres denetimleri burada sınandı; hiçbir şey açılmadı",
    "ShellExecuteW \"open\" of the search address with the query URL-encoded (setting search_url; default DuckDuckGo)":
        "sorgusu URL kodlamasıyla eklenmiş arama adresi için ShellExecuteW \"open\" (search_url ayarı; varsayılan DuckDuckGo)",
    "address building tested here; nothing was opened": "adres oluşturma burada sınandı; hiçbir şey açılmadı",
    "Python inside nlsh: link+unlink / copy with exclusive create; skipped when the target exists, never overwritten; hidden and system files (desktop.ini) are left alone":
        "nlsh içinde Python: link+unlink / özel oluşturmayla kopyalama; hedef varsa atlanır, asla üzerine yazılmaz; gizli ve sistem dosyalarına (desktop.ini) dokunulmaz",
    "tested here with real files in a temporary folder tree (Windows 11 and Linux)":
        "burada geçici bir klasör ağacındaki gerçek dosyalarla sınandı (Windows 11 ve Linux)",
    "Move to the Recycle Bin": "Geri Dönüşüm Kutusuna taşı",
    "Moves the files of a given type from a folder to the Recycle Bin.":
        "Bir klasördeki belirli türdeki dosyaları Geri Dönüşüm Kutusuna taşır.",
    "The files were moved to the Recycle Bin.": "Dosyalar Geri Dönüşüm Kutusuna taşındı.",
    "SHFileOperationW(FO_DELETE, FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING): restorable; Windows asks before deleting a file that cannot be recycled. Undo moves it back from <drive>:\\$Recycle.Bin\\<your SID> ($R/$I files), never over another file":
        "SHFileOperationW(FO_DELETE, FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING): geri yüklenebilir; geri dönüştürülemeyen bir dosyayı silmeden önce Windows sorar. Geri alma, dosyayı <sürücü>:\\$Recycle.Bin\\<SID'niz> klasöründen ($R/$I dosyaları) geri taşır, asla başka bir dosyanın üzerine yazmaz",
    "run here on uniquely named temporary files: recycled, found in the Recycle Bin, restored":
        "burada benzersiz adlı geçici dosyalarla çalıştırıldı: geri dönüşüme gönderildi, Geri Dönüşüm Kutusunda bulundu, geri yüklendi",
    "Empty the Recycle Bin": "Geri Dönüşüm Kutusunu boşalt",
    "Empties the Recycle Bin: the files in it are deleted permanently.":
        "Geri Dönüşüm Kutusunu boşaltır: içindeki dosyalar kalıcı olarak silinir.",
    "The Recycle Bin was emptied.": "Geri Dönüşüm Kutusu boşaltıldı.",
    "SHEmptyRecycleBinW without confirmation, progress window or sound; the preview counts the items with SHQueryRecycleBinW":
        "onay, ilerleme penceresi ve ses olmadan SHEmptyRecycleBinW; önizleme ögeleri SHQueryRecycleBinW ile sayar",
    "the count was read here; the Recycle Bin was never emptied":
        "sayı burada okundu; Geri Dönüşüm Kutusu hiç boşaltılmadı",
    "Switches the Windows power mode: best power efficiency, balanced or best performance.":
        "Windows güç modunu değiştirir: en iyi güç verimliliği, dengeli veya en iyi performans.",
    "best power efficiency": "en iyi güç verimliliği",
    "best performance": "en iyi performans",
    "PowerSetUserConfiguredACPowerMode and PowerSetUserConfiguredDCPowerMode (powrprof, documented for Windows 11): the Settings 'Power mode' for plugged in and on battery; not power plans":
        "PowerSetUserConfiguredACPowerMode ve PowerSetUserConfiguredDCPowerMode (powrprof, Windows 11 için belgelenmiş): Ayarlar'daki 'Güç modu', prize takılıyken ve pildeyken; güç planları değil",
    "run here on Windows 11 25H2, setting the modes that were already set":
        "burada Windows 11 25H2'de, zaten ayarlı olan modlar yazılarak çalıştırıldı",
    "a small background process (pythonw -m nlsh.winawake) holding SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED), ending after N minutes; off: its named event is set (the process is identified by PID and start time first)":
        "SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED) durumunu tutan küçük bir arka plan süreci (pythonw -m nlsh.winawake), N dakika sonra biter; kapatma: adlandırılmış olayı tetiklenir (süreç önce PID'si ve başlama zamanıyla tanınır)",
    "run here for a few seconds and turned off again": "burada birkaç saniye çalıştırılıp yeniden kapatıldı",
    "SetSuspendState(FALSE, FALSE, FALSE) (powrprof) after enabling SeShutdownPrivilege; on a Modern Standby (S0 low power idle) computer there is no S3 sleep, and what Windows does then is not documented":
        "SeShutdownPrivilege etkinleştirildikten sonra SetSuspendState(FALSE, FALSE, FALSE) (powrprof); Modern Bekleme (S0 düşük güçte boşta) kullanan bir bilgisayarda S3 uykusu yoktur ve Windows'un o zaman ne yaptığı belgelenmemiştir",
    "documented; not run": "belgelenmiş; çalıştırılmadı",
    "shutdown.exe /r /t 0 (System32)": "shutdown.exe /r /t 0 (System32)",
    "shutdown.exe /s /t 0 (System32)": "shutdown.exe /s /t 0 (System32)",
    # winsysinfo.py
    "the system drive ({drive})": "Sistem sürücüsü ({drive})",
    "Cannot read the memory use.": "Bellek kullanımı okunamıyor.",
    "The battery level is unknown.": "Pil düzeyi bilinmiyor.",
    "Battery saver is on.": "Pil tasarrufu açık.",
    "Fast Startup is on: shutting down does not reset this, restarting does.":
        "Hızlı Başlatma açık: kapatıp açmak bunu sıfırlamaz, yeniden başlatmak sıfırlar.",
    "{system} {version} (build {build}).": "{system} {version} (derleme {build}).",
    "This computer has no Wi-Fi adapter.": "Bu bilgisayarda Wi-Fi bağdaştırıcısı yok.",
    "Wi-Fi is connected, but Windows does not tell nlsh the network's name: allow location access for desktop apps (Settings > Privacy & security > Location) to see it.":
        "Wi-Fi bağlı, ama Windows ağın adını nlsh'e söylemiyor: görmek için masaüstü uygulamalarının konuma erişmesine izin verin (Ayarlar > Gizlilik ve güvenlik > Konum).",
    "CPU: {busy}% busy ({cores} logical processors{model}).":
        "İşlemci: %{busy} meşgul ({cores} mantıksal işlemci{model}).",
    "read-only Windows APIs: disk usage, GlobalMemoryStatusEx, GetSystemPowerStatus, GetAdaptersAddresses, GetTickCount64, the CurrentVersion registry key, the WLAN API, GetSystemTimes":
        "salt okunur Windows API'leri: disk kullanımı, GlobalMemoryStatusEx, GetSystemPowerStatus, GetAdaptersAddresses, GetTickCount64, CurrentVersion kayıt defteri anahtarı, WLAN API, GetSystemTimes",
    "run here on Windows 11 25H2 for every topic, and with a fake system in the tests":
        "burada Windows 11 25H2'de her konu için ve testlerde sahte bir sistemle çalıştırıldı",
    # winreminders.py, winawake.py
    "write the task definition ({path})": "görev tanımını yaz ({path})",
    "OK": "Tamam",
    "a state file in %LOCALAPPDATA%\\nlsh\\state\\reminders + a per-user scheduled task (schtasks /Create /XML, task nlsh-reminder-<id>: ISO 8601 start time, your interactive logon, no password, no administrator rights) running `pythonw <nlsh> reminder-fire --id <id>`; the text is never on a command line; a toast through Windows PowerShell (ToastNotificationManager), else a message box; survives a reboot":
        "%LOCALAPPDATA%\\nlsh\\state\\reminders içinde bir durum dosyası + kullanıcıya ait zamanlanmış bir görev (schtasks /Create /XML, nlsh-reminder-<id> görevi: ISO 8601 başlama zamanı, etkileşimli oturumunuz, parola yok, yönetici hakkı yok); görev `pythonw <nlsh> reminder-fire --id <id>` çalıştırır; metin asla bir komut satırında yer almaz; Windows PowerShell üzerinden bir bildirim (ToastNotificationManager), olmazsa bir ileti kutusu; yeniden başlatmadan sonra da kalır",
    "task definition registered and deleted again here (a far-future test task); the toast was not shown":
        "görev tanımı burada kaydedilip yeniden silindi (çok ileri tarihli bir deneme görevi); bildirim gösterilmedi",
    "reads %LOCALAPPDATA%\\nlsh\\state\\reminders; schtasks /Query for the ones that are due":
        "%LOCALAPPDATA%\\nlsh\\state\\reminders okunur; zamanı gelenler için schtasks /Query",
    "schtasks /Delete /TN nlsh-reminder-<id> /F and the state file is deleted":
        "schtasks /Delete /TN nlsh-reminder-<id> /F ve durum dosyası silinir",
    "run here on a far-future test task": "burada çok ileri tarihli bir deneme görevinde çalıştırıldı",
    "The keep-awake process did not start.": "Uyanık tutma süreci başlamadı.",
    "start the keep-awake process: pythonw -m nlsh.winawake --minutes {n} (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)":
        "uyanık tutma sürecini başlat: pythonw -m nlsh.winawake --minutes {n} (SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)",
    "stop the keep-awake process (its PID and start time are checked, then its event is set)":
        "uyanık tutma sürecini durdur (PID'si ve başlama zamanı denetlenir, sonra olayı tetiklenir)",
    # plugins.py (Windows)
    "{program} is not allowed: on Windows the program must be an .exe or .com file, never a script, a batch file or a shortcut.":
        "{program} kullanılamaz: Windows'ta program bir .exe ya da .com dosyası olmalıdır; asla bir betik, toplu iş dosyası ya da kısayol olamaz.",
    "its permissions cannot be read ({error})": "izinleri okunamıyor ({error})",
    "it belongs to {account}, not to you, SYSTEM, Administrators or TrustedInstaller":
        "sahibi {account}; siz, SYSTEM, Administrators ya da TrustedInstaller değil",
    "it has no access list, so everyone may change it": "erişim listesi yok, yani herkes değiştirebilir",
    "an access entry that nlsh cannot check allows changes":
        "nlsh'in denetleyemediği bir erişim girdisi değişikliğe izin veriyor",
    "{account} may change it": "{account} değiştirebilir",
    "the directory is not safe ({problem}); its actions are not loaded":
        "dizin güvenli değil ({problem}); içindeki eylemler yüklenmedi",
    "it is a link": "bir bağlantı",
    "not loaded: {problem}.": "yüklenmedi: {problem}.",
    "this works on the known folders only, not on a path written in the request.":
        "bu eylem yalnızca bilinen klasörlerde çalışır, istekte yazılan bir yolda değil.",
    # --- end 0.7.0 Windows actions ---
    # --- 0.7.0: Windows installation, window and shortcut (winsetup, wingui, winshortcut, usersetup) ---
    # winsetup.py (windows\install.ps1, windows\uninstall.ps1, nlsh setup)
    "The path cannot be written in this profile's encoding.": "Yol bu profilin kodlamasıyla yazılamıyor.",
    "{path} has the line '{begin}' without '{end}'; it was left alone.":
        "{path} dosyasında '{begin}' satırı var ama '{end}' yok; dosyaya dokunulmadı.",
    "{host}: could not ask it for its profile path; skipped.": "{host}: profil yolu sorulamadı; atlandı.",
    "Load nlsh in {host}? (adds a marked block to {path}) [y/N] ":
        "nlsh, {host} içinde yüklensin mi? ({path} dosyasına işaretli bir blok eklenir) [e/H] ",
    "{host}: profile left alone.": "{host}: profile dokunulmadı.",
    "{host}: {error}": "{host}: {error}",
    "{host}: the nlsh block is already in {path}": "{host}: nlsh bloğu {path} dosyasında zaten var",
    "{host}: updated the nlsh block in {path}": "{host}: {path} dosyasındaki nlsh bloğu güncellendi",
    "{host}: added the nlsh block to {path}": "{host}: nlsh bloğu {path} dosyasına eklendi",
    "{host}: the execution policy is {policy}, so PowerShell does not run profile scripts (the nlsh block would do nothing).":
        "{host}: yürütme ilkesi {policy}; bu yüzden PowerShell profil betiklerini çalıştırmaz (nlsh bloğu hiçbir "
        "şey yapmaz).",
    "It is set by Group Policy ({scope}) and cannot be changed here; ask the administrator of this computer.":
        "Bu ilke Grup İlkesiyle ({scope}) belirlenmiş ve burada değiştirilemez; bu bilgisayarın yöneticisine "
        "danışın.",
    "Allow local scripts for your account only ({command}; no administrator rights needed)? [y/N] ":
        "Yalnızca sizin hesabınız için yerel betiklere izin verilsin mi ({command}; yönetici hakkı gerekmez)? [e/H] ",
    "Not changed. To do it later, in {host}: {command}":
        "Değiştirilmedi. Sonra yapmak için, {host} içinde: {command}",
    "Could not change the execution policy: {error}": "Yürütme ilkesi değiştirilemedi: {error}",
    "{host}: execution policy for your account: RemoteSigned.":
        "{host}: hesabınızın yürütme ilkesi artık RemoteSigned.",
    "nlsh {version}: installing for this user in {path} (no administrator rights needed)":
        "nlsh {version}: bu kullanıcı için {path} klasörüne kuruluyor (yönetici hakkı gerekmez)",
    "Python: {path} ({version})": "Python: {path} ({version})",
    "note: this Python belongs to a virtual environment; nlsh stops working if it is deleted.":
        "not: bu Python bir sanal ortama ait; o silinirse nlsh çalışmaz.",
    "Running from the installed copy: the files stay as they are.":
        "Kurulu kopyadan çalışıyor: dosyalar olduğu gibi kalıyor.",
    "The installation folder {path} is inside the source tree; choose another one.":
        "Kurulum klasörü {path} kaynak ağacının içinde; başka bir klasör seçin.",
    "Files updated in place: {path} (a running nlsh process was using the folder)":
        "Dosyalar yerinde güncellendi: {path} (çalışan bir nlsh süreci klasörü kullanıyordu)",
    "Files installed: {path} ({n} files)": "Dosyalar kuruldu: {path} ({n} dosya)",
    "{n} source file carried a Mark of the Web (it was downloaded); the installed copies do not.":
        "{n} kaynak dosyada Web İşareti (Mark of the Web) vardı (indirilmişti); kurulan kopyalarda yok.",
    "note: another program called 'ai' exists ({path}), so the short command 'ai' was not added; use: nlsh":
        "not: 'ai' adlı başka bir program var ({path}), bu yüzden kısa 'ai' komutu eklenmedi; şunu kullanın: nlsh",
    "Commands: {list} (in {path})": "Komutlar: {list} ({path} içinde)",
    "The Start-menu shortcut now runs this installation.": "Başlat menüsü kısayolu artık bu kurulumu çalıştırıyor.",
    "The shortcut was not updated: {error}": "Kısayol güncellenmedi: {error}",
    "The user PATH was left alone (--no-path); the commands are in {path}":
        "Kullanıcı PATH'ine dokunulmadı (--no-path); komutlar {path} içinde",
    "Added {path} to your PATH (terminals opened from now on find nlsh).":
        "{path} PATH'inize eklendi (bundan sonra açılan terminaller nlsh'i bulur).",
    "{path} is already on your PATH.": "{path} zaten PATH'inizde.",
    "Existing config file kept: {path}": "Var olan ayar dosyası korundu: {path}",
    "Config file created: {path}": "Ayar dosyası oluşturuldu: {path}",
    "PowerShell profiles left alone (--no-profile).": "PowerShell profillerine dokunulmadı (--no-profile).",
    "PowerShell 7 is not installed (only Windows PowerShell 5.1 is set up).":
        "PowerShell 7 kurulu değil (yalnızca Windows PowerShell 5.1 ayarlanıyor).",
    "Installation complete.": "Kurulum tamamlandı.",
    "Run nlsh setup now (checks Ollama and the model, offers the {key} shortcut)? [y/N] ":
        "nlsh setup şimdi çalıştırılsın mı (Ollama'yı ve modeli denetler, {key} kısayolunu önerir)? [e/H] ",
    "Could not run nlsh setup: {error}": "nlsh setup çalıştırılamadı: {error}",
    "Next: open a new terminal, then: nlsh setup   (or now: {command} setup)":
        "Sonra: yeni bir terminal açın, ardından: nlsh setup   (ya da şimdi: {command} setup)",
    "Deleted {n} leftover reminder task.": "Artakalan {n} hatırlatma görevi silindi.",
    "{n} reminder is still pending: {list}": "{n} hatırlatma hâlâ bekliyor: {list}",
    "Cancel it? It cannot go off once nlsh is removed. [y/N] ":
        ("İptal edilsin mi? nlsh kaldırıldıktan sonra çalamaz. [e/H] ",
         "İptal edilsinler mi? nlsh kaldırıldıktan sonra çalamazlar. [e/H] "),
    "Cancelled {n} reminder.": "{n} hatırlatma iptal edildi.",
    "Kept {n} reminder; its scheduled task will fail to start once nlsh is gone.":
        "{n} hatırlatma bırakıldı; nlsh kaldırılınca zamanlanmış görevi başlayamayacak.",
    "nlsh {version}: removing the per-user installation ({path})":
        "nlsh {version}: kullanıcıya ait kurulum kaldırılıyor ({path})",
    "Stopped the keep-awake helper.": "Uyanık tutma yardımcısı durduruldu.",
    "Could not stop the keep-awake helper: {error}": "Uyanık tutma yardımcısı durdurulamadı: {error}",
    "{host}: removed the nlsh block from {path}": "{host}: nlsh bloğu {path} dosyasından kaldırıldı",
    "Could not change {path}: {error}": "{path} değiştirilemedi: {error}",
    "Removed the Start-menu shortcut.": "Başlat menüsü kısayolu kaldırıldı.",
    "Removed {path} from your PATH.": "{path} PATH'inizden çıkarıldı.",
    "Removed the program files: {path}": "Program dosyaları kaldırıldı: {path}",
    "Could not delete {path}: {error} (close the nlsh windows and terminals that use it, then delete the folder).":
        "{path} silinemedi: {error} (onu kullanan nlsh pencerelerini ve terminalleri kapatın, sonra klasörü "
        "silin).",
    "Deleted the cache: {path}": "Önbellek silindi: {path}",
    "Deleted the configuration and the state: {list}": "Ayarlar ve durum dosyaları silindi: {list}",
    "The voice engine and models ({size}) are in {path}. Delete them too? [y/N] ":
        "Konuşma motoru ve modeller ({size}) {path} içinde. Onlar da silinsin mi? [e/H] ",
    "Deleted {path}.": "{path} silindi.",
    "Kept {path} (the voice engine and models; to remove them, delete that folder).":
        "{path} korundu (konuşma motoru ve modeller; kaldırmak için o klasörü silin).",
    "Config file kept: {path} (to delete it and the state too: uninstall.ps1 -Purge)":
        "Ayar dosyası korundu: {path} (onu ve durum dosyalarını da silmek için: uninstall.ps1 -Purge)",
    "There was no per-user installation in {path}.": "{path} içinde kullanıcıya ait bir kurulum yoktu.",
    "nlsh removed. PowerShell windows that are already open still have it loaded; open a new one.":
        "nlsh kaldırıldı. Açık olan PowerShell pencerelerinde hâlâ yüklü; yeni bir pencere açın.",
    "Using the per-user installation: {path}": "Kullanıcıya ait kurulum kullanılıyor: {path}",
    "{path} is missing; a profile block does nothing until it is there.":
        "{path} yok; o dosya olmadan profil bloğu hiçbir şey yapmaz.",
    "{path} carries a Mark of the Web (it was downloaded): PowerShell refuses to load it under the RemoteSigned policy. Install with windows\\install.ps1 (its copy has no mark), or run Unblock-File on the folder's files.":
        "{path} dosyasında Web İşareti (Mark of the Web) var (indirilmiş): PowerShell RemoteSigned ilkesinde onu "
        "yüklemez. windows\\install.ps1 ile kurun (onun kopyasında işaret olmaz) ya da klasördeki dosyalara "
        "Unblock-File uygulayın.",
    "No PowerShell was found.": "Hiç PowerShell bulunamadı.",
    "The Start-menu shortcut is already there ({binding}); it was not changed.":
        "Başlat menüsü kısayolu zaten var ({binding}); değiştirilmedi.",
    "Add the {key} shortcut (a Start-menu entry that opens the nlsh window)? [y/N] ":
        "{key} kısayolu eklensin mi (nlsh penceresini açan bir Başlat menüsü girdisi)? [e/H] ",
    "No shortcut; to add it later: ai shortcut install": "Kısayol yok; sonra eklemek için: ai shortcut install",
    "The shortcut was not added: {error}": "Kısayol eklenmedi: {error}",
    "the nlsh block in the {host} profile": "{host} profilindeki nlsh bloğu",
    "the Start-menu shortcut": "Başlat menüsü kısayolu",
    "expected install or uninstall": "install ya da uninstall bekleniyordu",
    "This installer is for Windows; on Linux use ./install.sh":
        "Bu kurulum programı Windows içindir; Linux'ta ./install.sh kullanın",
    "usage error: {error}": "kullanım hatası: {error}",
    # winshortcut.py
    "Warning: {binding} is already used by another program; Windows gives it to the one that registered it first (another key: ai shortcut install --binding Ctrl+Alt+N).":
        "Uyarı: {binding} başka bir program tarafından kullanılıyor; Windows onu ilk kaydedene verir (başka bir "
        "tuş için: ai shortcut install --binding Ctrl+Alt+N).",
    "Invalid key combination: {binding} (e.g. Ctrl+Alt+Space, Ctrl+Alt+N).":
        "Geçersiz tuş birleşimi: {binding} (ör. Ctrl+Alt+Space, Ctrl+Alt+N).",
    "Shortcut keys of the Start menu cannot use the Windows key; use Ctrl, Alt and Shift (e.g. Ctrl+Alt+Space).":
        "Başlat menüsü kısayol tuşlarında Windows tuşu kullanılamaz; Ctrl, Alt ve Shift kullanın (ör. "
        "Ctrl+Alt+Space).",
    "{path} exists and is not nlsh's shortcut; it was left alone.":
        "{path} var ve nlsh'in kısayolu değil; ona dokunulmadı.",
    "nlsh: natural language for the shell and the desktop ({binding} opens this window)":
        "nlsh: kabuk ve masaüstü için doğal dil ({binding} bu pencereyi açar)",
    "Could not write the shortcut {path}: {error}": "{path} kısayolu yazılamadı: {error}",
    "Start menu entry: {path} (Explorer registers its key; if the key does not work at once, sign out and in again)":
        "Başlat menüsü girdisi: {path} (tuşunu Explorer kaydeder; tuş hemen çalışmazsa oturumu kapatıp yeniden "
        "açın)",
    "--command is not available on Windows: the shortcut always opens the nlsh window.":
        "--command Windows'ta kullanılamaz: kısayol her zaman nlsh penceresini açar.",
    "Start menu entry: {path}": "Başlat menüsü girdisi: {path}",
    "Could not delete {path}: {error}": "{path} silinemedi: {error}",
    # wingui.py
    "What should I do? e.g. turn on dark mode, set the volume to 30%, move the PDFs in Downloads to the desktop":
        "Ne yapayım? ör. koyu temaya geç, sesi %30 yap, indirilenlerdeki pdf'leri masaüstüne taşı",
    "Tk (tkinter) was not found: {error}. It comes with the Python installer from python.org (the \"tcl/tk and IDLE\" option).":
        "Tk (tkinter) bulunamadı: {error}. python.org'daki Python kurulum programıyla gelir (\"tcl/tk and IDLE\" "
        "seçeneği).",
    "The window cannot open: {error}": "Pencere açılamıyor: {error}",
    # usersetup.py (Windows)
    "nlsh runs the model on a local Ollama server. Download Ollama's Windows installer from its\nofficial page and run it yourself (it needs no administrator rights):\n    {url}":
        "nlsh modeli yerel bir Ollama sunucusunda çalıştırır. Ollama'nın Windows kurulum programını\n"
        "resmî sayfasından indirip kendiniz çalıştırın (yönetici hakkı gerekmez):\n    {url}",
    "Start Ollama from the Start menu (or in a terminal: ollama serve).":
        "Ollama'yı Başlat menüsünden başlatın (ya da bir terminalde: ollama serve).",
    "Voice control (optional): ai voice setup": "Sesli komut (isteğe bağlı): ai voice setup",
    "Voice control (optional)": "Sesli komut (isteğe bağlı)",
    # doctor.py (Windows)
    "The action prompt is about {n} tokens ({chain} for a compound request; {shown} of {apps} applications): close to a 4096-token context; Ollama: set OLLAMA_CONTEXT_LENGTH=8192, or remove user-defined actions":
        "Eylem istemi yaklaşık {n} token (bileşik bir istek için {chain}; {apps} uygulamadan {shown} tanesi): "
        "4096 tokenlık bağlama yakın; Ollama: OLLAMA_CONTEXT_LENGTH=8192 yapın ya da kullanıcı tanımlı eylemleri "
        "kaldırın",
    "Action prompt: about {n} tokens, {chain} for a compound request ({actions} actions, {shown} of {apps} applications)":
        "Eylem istemi: yaklaşık {n} token, bileşik bir istek için {chain} ({actions} eylem, {apps} uygulamadan "
        "{shown} tanesi)",
    "The Start menu's application list is empty (Get-StartApps did not answer); opening and closing applications by name will not work":
        "Başlat menüsünün uygulama listesi boş (Get-StartApps yanıt vermedi); uygulamaları adıyla açmak ve "
        "kapatmak çalışmaz",
    "Some Windows actions will not work; missing: {list}": "Bazı Windows eylemleri çalışmaz; eksik: {list}",
    "The programs the Windows actions use are there (Windows PowerShell 5.1, schtasks.exe, pythonw.exe)":
        "Windows eylemlerinin kullandığı programlar yerinde (Windows PowerShell 5.1, schtasks.exe, pythonw.exe)",
    "Commands on PATH: {list} ({path})": "PATH'teki komutlar: {list} ({path})",
    "{path} is on your PATH, but not in this terminal yet; open a new terminal":
        "{path} PATH'inizde, ama bu terminalde henüz değil; yeni bir terminal açın",
    "{path} is not on your PATH; run windows\\install.ps1 again (or call {path}\\nlsh.cmd)":
        "{path} PATH'inizde değil; windows\\install.ps1'i yeniden çalıştırın (ya da {path}\\nlsh.cmd'yi çağırın)",
    "nlsh is not installed for this user (no nlsh command on PATH); to install it: powershell -ExecutionPolicy Bypass -File .\\windows\\install.ps1":
        "nlsh bu kullanıcı için kurulu değil (PATH'te nlsh komutu yok); kurmak için: powershell -ExecutionPolicy "
        "Bypass -File .\\windows\\install.ps1",
    "Another program called 'ai' comes first on PATH ({path}); use: nlsh":
        "PATH'te 'ai' adlı başka bir program önce geliyor ({path}); şunu kullanın: nlsh",
    "No PowerShell was found": "Hiç PowerShell bulunamadı",
    "{host}: could not ask it for its profile path": "{host}: profil yolu sorulamadı",
    "{host}: the profile block points to a missing file ({path}); to fix it: nlsh setup":
        "{host}: profil bloğu olmayan bir dosyayı gösteriyor ({path}); düzeltmek için: nlsh setup",
    "{host}: the profile loads nlsh ({path})": "{host}: profil nlsh'i yüklüyor ({path})",
    "{host}: Group Policy sets the execution policy to {policy} ({scope}); the profile and nlsh are not loaded":
        "{host}: Grup İlkesi yürütme ilkesini {policy} yapıyor ({scope}); profil ve nlsh yüklenmiyor",
    "{host}: the execution policy is {policy}, so the profile is not loaded; to allow it for your account: {command}":
        "{host}: yürütme ilkesi {policy}, bu yüzden profil yüklenmiyor; hesabınız için izin vermek için: {command}",
    "{host}: {path} carries a Mark of the Web, so RemoteSigned refuses to load it; install with windows\\install.ps1, or: Unblock-File":
        "{host}: {path} dosyasında Web İşareti var, bu yüzden RemoteSigned onu yüklemiyor; windows\\install.ps1 "
        "ile kurun ya da: Unblock-File",
    "{host}: the profile does not load nlsh; to add it: nlsh setup":
        "{host}: profil nlsh'i yüklemiyor; eklemek için: nlsh setup",
    "{host}: PSReadLine {version}": "{host}: PSReadLine {version}",
    "{host}: PSReadLine was not found (the in-place rewrite hotkey needs it)":
        "{host}: PSReadLine bulunamadı (yerinde yeniden yazma kısayolu ona ihtiyaç duyar)",
    "PowerShell suggestions: {host}; command inventory cached ({n} commands, {hours} h old)":
        "PowerShell önerileri: {host}; komut envanteri önbellekte ({n} komut, {hours} saatlik)",
    "PowerShell suggestions: {host}; the command inventory is made with the first suggestion (a few seconds once)":
        "PowerShell önerileri: {host}; komut envanteri ilk öneriyle çıkarılır (bir kerelik birkaç saniye)",
    "Could not read the Start-menu shortcut: {error}": "Başlat menüsü kısayolu okunamadı: {error}",
    "No key for the window; to add the Start-menu shortcut: ai shortcut install":
        "Pencere için bir tuş yok; Başlat menüsü kısayolunu eklemek için: ai shortcut install",
    "The Start-menu shortcut runs a missing file ({path}); to renew it: ai shortcut install":
        "Başlat menüsü kısayolu olmayan bir dosyayı çalıştırıyor ({path}); yenilemek için: ai shortcut install",
    "Start-menu shortcut: {binding} opens the window": "Başlat menüsü kısayolu: {binding} pencereyi açar",
    "Installation: per-user ({root})": "Kurulum: kullanıcıya ait ({root})",
    "A per-user installation exists too ({path}); the commands on PATH use that one":
        "Kullanıcıya ait bir kurulum da var ({path}); PATH'teki komutlar onu kullanır",
    # --- end 0.7.0 Windows installation ---
    # --- 0.7.0: PowerShell integration (cli, console, shell/nlsh.ps1 via shell-env) ---
    "the command reported an error. To explain it: %s":
        "komut bir hata bildirdi. Açıklama için: %s",
    "suggested command (nothing has run): %s":
        "önerilen komut (hiçbir şey çalışmadı): %s",
    "run it? [y/N] ":
        "çalıştırılsın mı? [e/H] ",
    "the helper did not run (%s); PowerShell integration not loaded.":
        "yardımcı program çalışmadı (%s); PowerShell entegrasyonu yüklenmedi.",
    "grounding": "dayanak",
    "check": "denetim",
    "nlsh: a sentence becomes a PowerShell command on a new prompt line; other lines run as usual":
        "nlsh: bir cümle yeni bir istem satırında PowerShell komutuna dönüşür; diğer satırlar her zamanki gibi çalışır",
    "nlsh: turn the text on the line into a PowerShell command (nothing runs)":
        "nlsh: satırdaki metni PowerShell komutuna çevirir (hiçbir şey çalışmaz)",
    "nlsh: put the suggested command on the prompt line":
        "nlsh: önerilen komutu istem satırına koyar",
    # --- end 0.7.0 PowerShell integration ---
}
