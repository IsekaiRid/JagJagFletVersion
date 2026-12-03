# JAGJAG – Health & Fitness Tracker (versi Flet)

Port dari versi Kivy/KivyMD ke **Flet 1.1.4** (Flutter + Python). Fitur sama:
rekam rute GPS, riwayat di peta, cuaca BMKG, profil + IMT, jadwal pengingat makan,
dan crash log di dalam aplikasi.

## Struktur

```text
.
├── pyproject.toml          # dependensi + konfigurasi build APK (pengganti buildozer.spec)
├── requirements.txt        # untuk menjalankan di PC
├── data/                   # data contoh untuk desktop
├── tests/                  # uji logika + uji asap UI
└── src/
    ├── main.py             # titik masuk (hook crash, lalu App)
    ├── assets/             # font, ikon, icon.png (ikon app), splash.png
    └── jagjag/
        ├── app.py          # cangkang: navigasi lazy, layanan, lifecycle
        ├── paths.py        # lokasi data + baca/tulis JSON
        ├── components/     # navbar kustom, helper UI
        ├── pages/          # home, map, record, time, profile
        ├── services/       # tracker (filter GPS), cuaca, profil, riwayat, alarm, crash_log
        └── util/           # perhitungan jarak, umur, IMT
```

## Menjalankan di PC

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
flet run src/main.py        # atau: python src/main.py
python -m pytest -q         # opsional: jalankan uji
```

Di PC lokasi GPS **disimulasikan** di sekitar Bandung (jalan, berhenti 15 detik, sinyal hilang 20 detik).

## Membangun APK

Butuh JDK 17 dan Android SDK (Flet mengunduh Flutter sendiri).

```bash
flet build apk -v
```

Hasilnya ada di `build/apk/`. Izin Android dan arsitektur diatur di `pyproject.toml`.

## Pemetaan Kivy → Flet

| Kivy / KivyMD | Flet |
|---|---|
| `.kv` + `MDScreenManager` + lazy screen | Kontrol Python, `Stack` + `visible`, halaman dibuat saat pertama dibuka |
| `kivy_garden.mapview` + Canvas | `flet-map` (`Map`, `PolylineLayer`, `MarkerLayer`) |
| Service Android + pyjnius + `track.jsonl` | `flet-geolocator` + foreground service bawaan, callback langsung ke `Pipeline` |
| `AlarmClock` intent | `flet-notifications`: notifikasi harian terjadwal |
| Sensor kompas (rotation vector) | Heading dari GPS (`HeadingFilter`) |
| `requests` | `urllib` + `certifi` di thread |
| `Clipboard` / intent share | `ft.Clipboard` / `ft.Share` |
| `buildozer.spec` | `pyproject.toml` |

Filter GPS (`Pipeline`), BMKG, `HistoryManager`, `Profiles`, `BodyMath` dipindah dengan logika yang sama.
Format `history.json`, `profiles.json`, `schedules.json` tidak berubah, jadi data lama tetap terbaca.

## Perbedaan & batasan yang perlu diketahui

- **Belum diuji di HP.** Kode diuji di PC (logika + uji asap UI dengan page palsu). Bangun APK dan coba rekam di perangkat sebelum dipakai.
- **Heading-up memakai arah GPS**, jadi hanya akurat saat bergerak (> 1 m/detik). Flet belum punya akses sensor kompas.
- **Pengingat makan berupa notifikasi, bukan alarm jam.** Agar tepat waktu, izinkan "Alarm & pengingat" untuk aplikasi di pengaturan Android; tanpa itu waktunya bisa meleset beberapa menit.
- **Perekaman di latar belakang** memakai foreground service milik plugin geolocator (ada notifikasi tetap). Proses Python ikut hidup selama service aktif; titik juga ditulis ke `track.jsonl` sebagai cadangan.
- **Tidak ada cache tile peta di disk** (versi Kivy punya `map_cache`), jadi peta butuh internet.
- Dihapus: `PerfMonitor` (alat debug performa), animasi marker antar titik, dan skala marker mengikuti zoom.
- Mode navbar "record" tidak dibawa karena di kode Kivy tidak pernah diaktifkan.
