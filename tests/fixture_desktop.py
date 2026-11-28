"""A throw-away Ubuntu-like desktop for tests and eval/run_actions.py: a HOME with
Turkish XDG user directories, a few files in them, and .desktop files modelled
on stock Ubuntu 24.04 applications (names/translations here are fixture data).
"""

import json
import os
import time

USER_DIRS = {
    "DESKTOP": "Masaüstü", "DOWNLOAD": "İndirilenler", "TEMPLATES": "Şablonlar", "PUBLICSHARE": "Genel",
    "DOCUMENTS": "Belgeler", "MUSIC": "Müzik", "PICTURES": "Resimler", "VIDEOS": "Videolar",
}

FILES = {
    "İndirilenler": ["rapor.pdf", "fatura.PDF", "kurulum.deb", "foto1.jpg", "foto2.png", "arsiv.zip",
                     "sunum.pptx", "sarki.mp3", "klip.mp4", ".gizli.pdf"],
    "Masaüstü": ["eski.tmp", "gecici.tmp", "liste.txt", "rapor.pdf", "ekran.png"],
    "Belgeler": ["tez.docx", "butce.xlsx", "notlar.md", "cv.pdf"],
    "Resimler": ["tatil.jpg", "aile.jpeg"],
    "Müzik": ["parca.flac"],
    "Videolar": ["film.mkv"],
}

# id, Name, Name[tr], GenericName[tr], Keywords[tr], Exec
APPS = [
    ("firefox_firefox", "Firefox Web Browser", "Firefox Web Tarayıcısı", "Web Tarayıcısı",
     "internet;tarayıcı;web;", "/snap/bin/firefox %u"),
    ("thunderbird_thunderbird", "Thunderbird Mail", "Thunderbird E-posta", "E-posta İstemcisi",
     "eposta;posta;", "/snap/bin/thunderbird %u"),
    ("org.gnome.Nautilus", "Files", "Dosyalar", "Dosya Yöneticisi", "klasör;yönetici;dizin;disk;",
     "nautilus --new-window %U"),
    ("org.gnome.TextEditor", "Text Editor", "Metin Düzenleyici", "", "metin;düzenleyici;not;",
     "gnome-text-editor %U"),
    ("org.gnome.Terminal", "Terminal", "Uçbirim", "", "kabuk;komut;konsol;", "gnome-terminal"),
    ("org.gnome.Calculator", "Calculator", "Hesap Makinesi", "", "hesap;matematik;", "gnome-calculator"),
    ("org.gnome.Settings", "Settings", "Ayarlar", "", "tercihler;ayarlar;", "gnome-control-center"),
    ("org.gnome.SystemMonitor", "System Monitor", "Sistem İzleyicisi", "", "süreç;işlemci;bellek;",
     "gnome-system-monitor"),
    ("libreoffice-writer", "LibreOffice Writer", "LibreOffice Writer", "Kelime İşlemci",
     "metin;belge;", "libreoffice --writer %U"),
    ("libreoffice-calc", "LibreOffice Calc", "LibreOffice Calc", "Hesap Tablosu", "tablo;excel;",
     "libreoffice --calc %U"),
    ("libreoffice-impress", "LibreOffice Impress", "LibreOffice Impress", "Sunum", "sunum;slayt;",
     "libreoffice --impress %U"),
    ("rhythmbox", "Rhythmbox", "Rhythmbox", "Müzik Çalar", "müzik;şarkı;", "rhythmbox %U"),
    ("org.gnome.Totem", "Videos", "Videolar", "Film Oynatıcı", "video;film;", "totem %U"),
    ("org.gnome.eog", "Image Viewer", "Görüntü Görüntüleyici", "", "resim;fotoğraf;", "eog %U"),
    ("org.gnome.Evince", "Document Viewer", "Belge Görüntüleyici", "", "pdf;belge;", "evince %U"),
    ("snap-store_snap-store", "App Center", "Uygulama Merkezi", "", "uygulama;mağaza;",
     "/snap/bin/snap-store %U"),
    ("org.gnome.baobab", "Disk Usage Analyzer", "Disk Kullanım Çözümleyici", "", "disk;alan;",
     "baobab"),
    ("org.gnome.Characters", "Characters", "Karakterler", "", "emoji;karakter;", "gnome-characters"),
]


def _desktop(name, name_tr, generic_tr, keywords_tr, exe, extra=""):
    lines = ["[Desktop Entry]", "Type=Application", f"Name={name}", f"Name[tr]={name_tr}",
             f"Exec={exe}", "Icon=application-x-executable"]
    if generic_tr:
        lines.append(f"GenericName[tr]={generic_tr}")
    if keywords_tr:
        lines.append(f"Keywords[tr]={keywords_tr}")
    lines.append(extra)
    lines += ["", "[Desktop Action new-window]", "Name=New Window", "Exec=true"]
    return "\n".join(lines) + "\n"


def build(root):
    """Creates the fixture under `root`; returns an environ dict pointing at it."""
    home = os.path.join(root, "home")
    config = os.path.join(home, ".config")
    data_home = os.path.join(home, ".local", "share")
    system = os.path.join(root, "usr-share")
    os.makedirs(config, exist_ok=True)
    with open(os.path.join(config, "user-dirs.dirs"), "w", encoding="utf-8") as fh:
        fh.write("# fixture\n")
        for key, name in USER_DIRS.items():
            fh.write(f'XDG_{key}_DIR="$HOME/{name}"\n')
    for name in USER_DIRS.values():
        os.makedirs(os.path.join(home, name), exist_ok=True)
    for folder, names in FILES.items():
        for fname in names:
            with open(os.path.join(home, folder, fname), "w", encoding="utf-8") as fh:
                fh.write(f"{folder}/{fname}\n")
    os.makedirs(os.path.join(home, "İndirilenler", "altklasor.pdf"), exist_ok=True)   # a directory: never matched
    apps = os.path.join(system, "applications")
    os.makedirs(apps, exist_ok=True)
    for app_id, name, name_tr, generic_tr, kw, exe in APPS:
        with open(os.path.join(apps, app_id + ".desktop"), "w", encoding="utf-8") as fh:
            fh.write(_desktop(name, name_tr, generic_tr, kw, exe))
    # Entries that must not be offered.
    with open(os.path.join(apps, "nlsh-hidden-helper.desktop"), "w", encoding="utf-8") as fh:
        fh.write(_desktop("Hidden Helper", "Gizli Yardımcı", "", "", "true", "NoDisplay=true"))
    with open(os.path.join(apps, "org.kde.kate.desktop"), "w", encoding="utf-8") as fh:
        fh.write(_desktop("Kate", "Kate", "", "", "kate", "OnlyShowIn=KDE;"))
    with open(os.path.join(apps, "missing-binary.desktop"), "w", encoding="utf-8") as fh:
        fh.write(_desktop("Missing", "Eksik Program", "", "", "nlsh-no-such-binary",
                          "TryExec=nlsh-no-such-binary"))
    # A user override hiding a system application (desktop entry precedence).
    user_apps = os.path.join(data_home, "applications")
    os.makedirs(user_apps, exist_ok=True)
    with open(os.path.join(user_apps, "org.gnome.Characters.desktop"), "w", encoding="utf-8") as fh:
        fh.write("[Desktop Entry]\nType=Application\nName=Characters\nExec=gnome-characters\nHidden=true\n")
    # 0.5.0: one item in the trash, one pending reminder, and a /proc, /sys and /etc to read.
    trash = os.path.join(data_home, "Trash", "files")
    os.makedirs(trash, exist_ok=True)
    with open(os.path.join(trash, "eski-not.txt"), "w", encoding="utf-8") as fh:
        fh.write("çöp\n")
    reminders = os.path.join(home, ".local", "state", "nlsh", "reminders")
    os.makedirs(reminders, exist_ok=True)
    with open(os.path.join(reminders, "0123456789ab.json"), "w", encoding="utf-8") as fh:
        json.dump({"text": "fırını kapat", "minutes": 30, "created": 1.0, "due": time.time() + 10 * 365 * 86400,
                   "lang": "tr"}, fh, ensure_ascii=False)
    sysroot = build_sysroot(os.path.join(root, "sysroot"))
    return {
        "HOME": home, "XDG_CONFIG_HOME": config, "XDG_DATA_HOME": data_home, "XDG_DATA_DIRS": system,
        "XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "PATH": os.environ.get("PATH", os.defpath),
        "NLSH_FIXTURE_ROOT": sysroot,
    }


# Processes of this user (comm) in the fixture's /proc; pid 300 belongs to someone else.
PROCS = {"101": "firefox", "102": "gnome-calculato", "103": "nautilus", "300": "rhythmbox"}


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def build_sysroot(sysroot):
    """A /proc, /sys and /etc with known contents for nlsh/sysinfo.py and the process check."""
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    for pid, comm in PROCS.items():
        owner = uid if pid != "300" else uid + 1
        _write(os.path.join(sysroot, "proc", pid, "comm"), comm + "\n")
        _write(os.path.join(sysroot, "proc", pid, "status"), f"Name:\t{comm}\nUid:\t{owner}\t{owner}\t{owner}\t{owner}\n")
    _write(os.path.join(sysroot, "proc", "meminfo"),
           "MemTotal:        8000000 kB\nMemFree:         1000000 kB\nMemAvailable:    3000000 kB\n"
           "SwapTotal:       2000000 kB\nSwapFree:        1500000 kB\n")
    _write(os.path.join(sysroot, "proc", "uptime"), "11000.50 40000.00\n")
    _write(os.path.join(sysroot, "proc", "loadavg"), "0.52 0.61 0.70 2/900 12345\n")
    _write(os.path.join(sysroot, "proc", "stat"), "cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 50 0 50 400 0 0 0 0 0 0\n")
    _write(os.path.join(sysroot, "proc", "cpuinfo"),
           "processor\t: 0\nmodel name\t: Test CPU 3000\n\nprocessor\t: 1\nmodel name\t: Test CPU 3000\n")
    _write(os.path.join(sysroot, "proc", "sys", "kernel", "osrelease"), "6.8.0-48-generic\n")
    _write(os.path.join(sysroot, "etc", "os-release"), 'NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\n')
    bat = os.path.join(sysroot, "sys", "class", "power_supply", "BAT0")
    _write(os.path.join(bat, "type"), "Battery\n")
    _write(os.path.join(bat, "capacity"), "76\n")
    _write(os.path.join(bat, "status"), "Discharging\n")
    _write(os.path.join(bat, "energy_now"), "38000000\n")
    _write(os.path.join(bat, "power_now"), "12000000\n")
    _write(os.path.join(sysroot, "sys", "class", "power_supply", "AC", "type"), "Mains\n")
    return sysroot
