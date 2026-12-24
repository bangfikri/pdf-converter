# Universal PDF Multi-Format Ebook Converter

Aplikasi Python modular untuk mengonversi dokumen PDF digital maupun hasil scan/OCR menjadi berbagai format ebook yang rapi, ringan, dan nyaman dibaca di perangkat e-reader. Tersedia dalam mode **CLI** maupun **Web / PWA (FastAPI + Uvicorn)**. Mendukung **CachyOS Linux (berbasis Arch Linux)**, **Ubuntu / Debian**, **Raspbian / Raspberry Pi OS**, dan **macOS**.

---

## Fitur Utama

1. **Konversi EPUB 3 (Prioritas Utama)**
   - **Continuous Flow**: Seluruh teks digabung menjadi satu alur bacaan berkesinambungan (`content.xhtml`) tanpa pemisahan per halaman PDF dan tanpa label `Page 1`, `Page 2`, dst.
   - **Teks Non-Latin / Arab sebagai Gambar Inline (`--non-latin-as-image`)**:
     - Mendeteksi skrip non-Latin (seperti Arab/Al-Qur'an, CJK, dan font khusus Quran seperti `QCF_*` / `KFGQPC*`) pada PDF digital maupun hasil OCR PDF scan yang berantakan (`is_garbled_ocr_line`), lalu menyimpannya sebagai potongan gambar yang *inline* dengan teks Latin.
     - **Auto-Expand ke Batas Tinta (`expand_crop_box_to_ink`)**: Memperluas area potong gambar secara otomatis ke kiri, kanan, atas, dan bawah sampai menemukan celah putih bersih (dibatasi terhadap baris teks Latin terdekat) sehingga harakat, *ascender*/*descender*, dan huruf tepi tidak terpotong.
   - **Blok Rata Tengah sebagai Gambar (`--center-align-as-image`)**: Menyimpan blok teks ber-alignment tengah (misalnya doa, kutipan, judul khusus, atau syair) langsung sebagai potongan gambar dari halaman PDF agar tata letaknya tetap rapi.
   - **Format Dialog Otomatis**: Merapikan baris percakapan (seperti `Aku : ...`, `Kurihara : ...`) agar tidak terpotong atau tertukar antar kolom saat OCR, lengkap dengan styling indent gantung (`p.dialogue`, `span.speaker`).
   - **Daftar Isi (TOC) Khusus Metadata PDF**: Pada default CLI, chapter dan navigasi EPUB **hanya** diambil dari metadata outline/bookmark PDF (`doc.get_toc()` / `reader.outline`), tidak pernah dibuat dari teks isi buku. Jika PDF tidak memiliki metadata bookmark, navigasi hanya memakai satu entri utama (`Mulai Membaca`). Pada web, aktifkan opsi TOC metadata untuk perilaku ini.
   - **Pelestarian Format Style Font**: Secara default mempertahankan format inline **bold** (`<strong>`), *italic* (`<em>`), ***bold-italic***, `monospace` (`<code>`), dan superscript (`<sup>`). Dapat dimatikan dengan `--no-font-styles`.
   - **Cover Eksternal atau Halaman Pertama**: Dapat memakai file gambar eksternal (`--cover sampul.jpg`) maupun halaman pertama PDF sebagai item cover EPUB 3 yang valid (`cover.xhtml`) tanpa duplikasi di dalam isi bacaan.
   - **Penghapusan Halaman Kosong Otomatis**: Mendeteksi dan menghapus halaman kosong **putih polos** maupun **hitam polos** secara otomatis (dapat dimatikan dengan `--keep-blank-pages`).
   - **Halaman Display & Pilihan Halaman Gambar**:
     - Secara otomatis menyimpan halaman dengan **font besar/sangat besar di tengah** (judul, pembatas bab) atau **bingkai desain 4 sisi** sebagai gambar utuh agar tata letak tidak berantakan.
     - **Infografik PDF digital** — Saat *Pertahankan gambar & ikon konten* aktif, aplikasi menggabungkan bentuk vektor, gambar dan label teks di atas latar berwarna atau gelap menjadi satu ilustrasi. Deteksi tetap berjalan saat OCR dimatikan. Paragraf di luar ilustrasi dipertahankan sebagai teks. Halaman desain berlatar gelap penuh dapat menjadi satu gambar.
     - Deteksi menggunakan posisi objek dan proporsi latar berwarna atau gelap. Diagram yang pucat, sangat rumit atau dipisahkan jarak lebar bisa terlewat. Untuk halaman PDF yang memiliki metadata rotasi, PyMuPDF menggunakan jalur ekstraksi biasa.
     - Mendukung pemilihan manual halaman yang wajib disimpan sebagai gambar (`--image-pages`) maupun halaman yang ingin dihapus (`--exclude-pages`).
   - **Perlindungan Gambar Kecil / Ikon & Masking OCR**: Gambar tertanam seukuran huruf/ikon maupun diagram (`>= 4×4 pt`) di-masking sebelum OCR agar tidak diubah menjadi karakter aneh, dan tetap disimpan sebagai gambar.
   - **Penghapusan Nomor Halaman Margin**: Menghapus nomor halaman tercetak (angka Arab, Romawi, dan label `Page X` / `Halaman X`) di margin atas, bawah, kiri, dan kanan sambil tetap melindungi nomor bab, daftar bernomor, tabel/gambar, rumus matematika, dan angka di dalam paragraf.
   - **Pemisahan Footnote**: Mendeteksi catatan kaki di area bawah halaman (angka, asterisk `*`, dagger `†`, `[1]`), memisahkannya ke `<section class="footnotes">`, menautkan penanda secara dua arah, dan menampilkannya dengan ukuran font lebih kecil (`0.82em` / 82% dari teks utama, dapat diubah).
   - **Optimasi Ukuran & Validasi**: Kompresi JPEG/PNG/WebP melalui Pillow, deduplikasi gambar berbasis SHA-256, CSS responsif, validasi struktur internal EPUB 3, serta integrasi opsional dengan **EPUBCheck**.

2. **Editor PDF Pra-Konversi & Editor EPUB Pasca-Konversi (Web UI)**
   - **Editor PDF Opsional (`pdf_editor.py`)**: Gulir seluruh halaman, atur zoom 50–250%, lihat metadata, tandai penghapusan dan geser delapan titik crop sebelum konversi.
   - **Editor EPUB (`epub_editor.py`)**: Modal 4 tab langsung di Web UI untuk memeriksa dan mengedit hasil EPUB setelah konversi selesai.

3. **Antarmuka Web / PWA Modern**
   - **Monitoring Server Real-Time**: Bar status di bagian atas menampilkan beban CPU, penggunaan RAM, suhu perangkat, *runtime*, dan TTL job secara otomatis (polling tiap 5 detik melalui `GET /api/system`).
   - **Ringkasan Parameter Konversi**: Kartu hasil selesai konversi menampilkan daftar lengkap opsi/parameter yang dipilih user saat submit (`#submittedOptionsBox`) serta statistik `Blok non-Latin` dan `Blok center`.
   - **Isolasi & Batasan Sesi**: Memisahkan riwayat job berdasarkan cookie sesi HttpOnly dan membatasi permintaan per IP dengan batas keamanan bawaan (cooldown 1x/menit, maksimal 5 PDF aktif, maksimal 10 riwayat job).
   - **Folder Job Eksternal (`--jobs-dir` / `WEB_JOBS_DIR`)**: Memungkinkan penyimpanan file upload dan output Web UI di luar folder proyek.
   - **Default Checklist Bagian 3**: Saat pertama dibuka maupun setelah reset, 6 opsi inti otomatis aktif (*Hapus halaman kosong*, *Pertahankan style font*, *Pisahkan footnote*, *Cover otomatis dari halaman 1*, *Aktifkan OCR otomatis*, dan *Pertahankan gambar & ikon konten*); opsi lainnya (termasuk *non-Latin sebagai gambar* dan *center alignment sebagai gambar*) dalam kondisi nonaktif secara default.

4. **OCR Otomatis (PDF Scan & Digital)**
   - Deteksi otomatis keberadaan text layer per halaman.
   - Backend utama **Tesseract OCR** dengan dukungan bahasa fleksibel (`eng+ind`, `ind`, `eng`, dll.).
   - Dengan **Aktifkan OCR otomatis** dan **Pertahankan gambar & ikon konten** aktif, aplikasi menyimpan infografik dengan bidang gelap, abu-abu atau berwarna yang saling terhubung sebagai satu gambar di posisi bacanya. Paragraf di luar gambar tetap bisa dicari. Teks dalam gambar tidak dapat dicari.
   - Bila bidang tersebut memenuhi halaman, aplikasi menyimpan gambar utuh dan melewati Tesseract. Deteksi berdasarkan warna, ukuran dan jarak antarbagiannya. Diagram yang sangat pucat atau terpisah jauh bisa terlewat atau terbagi. Gunakan `--image-pages` untuk memastikan halaman tertentu selalu disimpan utuh.
   - Jika ekstraksi gambar dimatikan, OCR tetap dapat membaca halaman gelap melalui inversi otomatis.
   - Deteksi otomatis hasil OCR teks Arab yang kacau (*garbled*) ketika opsi `--non-latin-as-image` aktif agar otomatis dipotong sebagai gambar.
   - Evaluasi tingkat kepercayaan (confidence) OCR; bila gagal atau di bawah ambang, halaman tetap disimpan sebagai gambar fallback agar informasi tidak hilang.

5. **Backend Multi-Format Modular**
   - **EPUB 3** (`.epub`) — Siap pakai & diuji secara struktural.
   - **Kindle AZW3** (`.azw3`) — Integrasi melalui **Calibre** (`ebook-convert`). Memerlukan Calibre terpasang di sistem.
   - **Xteink XTC** (`.xtc`) — *Eksperimental*. Container bitmap monokrom 1-bit (`XTG`, row-major MSB first).
   - **Xteink XTCH** (`.xtch`) — *Eksperimental*. Container grayscale 4-level 2-bit (`XTH`, column-major R→L dengan pemetaan LUT Xteink).
   - **Xteink XTCZ** (`.xtcz`) — *Eksperimental*. Wrapper chunk `XTZ4` (kompresi LZ4 jika paket `lz4` terpasang, atau chunk raw valid `bit-31` jika tidak tersedia).

---

## Struktur Folder Proyek

```text
pdf-converter/
├── main.py                      # Entry point CLI
├── web.py                       # Entry point Web UI / PWA (FastAPI + Uvicorn)
├── README.md                    # Dokumentasi lengkap (CachyOS, Ubuntu, Raspbian, macOS)
├── .gitignore                   # Pengecualian file runtime, cache, dan venv untuk Git
├── requirements.txt             # Dependensi Python
├── pyproject.toml               # Metadata paket
├── config/
│   └── settings.json            # Konfigurasi default aplikasi
├── src/
│   └── pdfmulti/
│       ├── __init__.py
│       ├── cli.py               # Antarmuka terminal (CLI) & progress bar
│       ├── config.py            # Manajer konfigurasi JSON & normalisasi
│       ├── engine.py            # Orkestrator konversi multi-format & batch
│       ├── epub_builder.py      # Builder EPUB 3 & validator struktur/EPUBCheck
│       ├── epub_editor.py       # Editor EPUB pasca-konversi (Web UI)
│       ├── footnotes.py         # Detektor, pemisah, dan linker footnote
│       ├── images.py            # Deduplikasi & optimasi gambar (termasuk ikon kecil)
│       ├── kindle_encoder.py    # Integrasi Calibre ebook-convert (AZW3)
│       ├── logger.py            # Logging konsol/file & custom exceptions
│       ├── models.py            # Data model pipeline
│       ├── ocr.py               # Backend Tesseract OCR, inversi halaman gelap, masking gambar & filter noise
│       ├── page_layout.py       # Detektor display/border/blank, teks non-Latin/OCR garbled, & auto-expand crop ink
│       ├── page_number.py       # Detektor & penghapus nomor halaman margin
│       ├── pdf_editor.py        # Editor PDF pra-konversi (metadata, hapus halaman, crop visual)
│       ├── pdf_reader.py        # Pembaca PDF (PyMuPDF + fallback pdfplumber/pypdfium2)
│       ├── text_extractor.py    # Penggabung continuous flow, style font, dialog & TOC metadata
│       ├── web_app.py           # Backend FastAPI (multi-tab paralel, isolasi sesi, status.json, auto-cleanup)
│       ├── web_static/          # Frontend PWA (index.html, styles.css, app.js, manifest.json, sw.js, icon PNG)
│       └── xteink_encoder.py    # Encoder biner eksperimental XTC/XTCH/XTCZ
├── tests/
│   ├── fixtures.py              # Generator PDF sintetis untuk uji otomatis
│   ├── test_batch.py            # Uji konversi massal & penamaan file dari metadata
│   ├── test_dialogue.py         # Uji pengelompokan dialog OCR, masking gambar & filter noise
│   ├── test_display_pages.py    # Uji halaman display, ikon kecil, image-pages, exclude-pages, blank pages, cover eksternal
│   ├── test_epub_editor.py      # Uji editor EPUB pasca-konversi
│   ├── test_inline_image_options.py # Uji non-latin, center-align, garbled OCR & expand_crop_box_to_ink
│   ├── test_integration.py      # Integration test end-to-end
│   ├── test_pdf_editor.py       # Uji editor PDF pra-konversi
│   ├── test_session_limits.py   # Uji isolasi sesi & batasan cooldown/job aktif/riwayat
│   ├── test_styles_and_toc.py   # Uji style font inline & TOC khusus metadata
│   ├── test_unit.py             # Unit test modul inti
│   ├── test_web_resources.py     # Batas sumber daya dan kontrak sesi ASGI
│   └── test_web_app.py          # Unit test Web/PWA & keamanan path
├── pdf/                         # Folder default PDF sumber (mode batch)
├── output/                      # Folder default hasil konversi (subfolder per format)
└── logs/                        # Folder log proses
```

---

## Instalasi

### 1. CachyOS Linux (Arch Linux)

```bash
# Pasang paket sistem melalui pacman
sudo pacman -Syu python python-pip tesseract tesseract-data-eng tesseract-data-ind \
    libxml2 libxslt zlib libjpeg-turbo libpng poppler calibre

# (Opsional) Pasang EPUBCheck dari AUR jika tersedia
paru -S epubcheck

# Buat & aktifkan Python virtual environment (PEP 668)
cd pdf-converter
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip wheel
pip install -r requirements.txt
```

### 2. Ubuntu / Debian

```bash
# Perbarui daftar paket dan pasang dependensi sistem
sudo apt update
sudo apt install -y python3 python3-venv python3-pip \
    tesseract-ocr tesseract-ocr-eng tesseract-ocr-ind \
    poppler-utils calibre \
    libxml2-dev libxslt1-dev zlib1g-dev libjpeg-dev libpng-dev libopenjp2-7-dev

# (Opsional) Pasang Java & EPUBCheck untuk validasi resmi EPUB
sudo apt install -y default-jre epubcheck

# Buat & aktifkan Python virtual environment (PEP 668 pada Ubuntu 23.04+/Debian 12+)
cd pdf-converter
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip wheel
pip install -r requirements.txt
```

> *Catatan Ubuntu*: Jika paket `epubcheck` tidak tersedia di versi Ubuntu Anda, unduh rilis resmi `.zip` dari halaman EPUBCheck GitHub lalu jalankan via `java -jar epubcheck.jar file.epub`.

### 3. Raspbian / Raspberry Pi OS (Bookworm / Bullseye)

```bash
# Perbarui sistem dan pasang dependensi ARM-friendly
sudo apt update
sudo apt install -y python3 python3-venv python3-pip build-essential \
    tesseract-ocr tesseract-ocr-eng tesseract-ocr-ind \
    poppler-utils \
    libxml2-dev libxslt1-dev zlib1g-dev libjpeg-dev libpng-dev libopenjp2-7-dev \
    libtiff-dev libwebp-dev

# (Opsional) Pasang Calibre bila membutuhkan output Kindle AZW3
sudo apt install -y calibre

# (Opsional) Pasang Java untuk EPUBCheck
sudo apt install -y default-jre

# Buat & aktifkan Python virtual environment
cd pdf-converter
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip wheel
pip install -r requirements.txt
```

> *Tips Raspberry Pi OS*:
> - Pada Raspberry Pi dengan RAM terbatas (1–2 GB), gunakan `--ocr-lang ind+eng` hanya untuk halaman scan, atau tambahkan `--image-pages` untuk melewati OCR pada halaman judul/grafik agar proses jauh lebih cepat.
> - Jika kompilasi `lxml` atau `Pillow` memakan waktu lama di ARM 32-bit (`armhf`), pasang paket pra-kompilasi sistem (`sudo apt install -y python3-lxml python3-pil`), lalu buat venv dengan `python3 -m venv --system-site-packages .venv`.

### 4. macOS

```bash
# Pasang dependensi sistem melalui Homebrew
brew install python tesseract tesseract-lang poppler epubcheck
brew install --cask calibre

# Buat & aktifkan venv
cd pdf-converter
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip wheel
pip install -r requirements.txt
```

*(Opsional)* Pada semua OS, Anda dapat menginstal aplikasi sebagai paket editable:
```bash
pip install -e .
```

---

## Menjalankan Versi Web / PWA (FastAPI + Uvicorn)

Aplikasi menyertakan antarmuka **Web / PWA** yang ringan dan responsif sehingga Anda cukup mengunggah PDF (plus cover eksternal bila diinginkan), mengedit PDF jika perlu sebelum konversi, memilih seluruh opsi lewat form interaktif, memantau beban server serta progres & log real-time, melihat ringkasan parameter saat konversi selesai, lalu mengedit atau mengunduh hasilnya satuan maupun `.zip`.

### Menggunakan editor PDF

1. Pilih PDF dan tekan **Edit PDF**. Gulir pratinjau, gunakan panah, atau masukkan nomor halaman. Halaman aktif mengikuti posisi gulir. Tombol **−** dan **+** mengubah zoom per 25%. Klik angka zoom untuk kembali ke lebar panel.
2. Geser empat sudut atau empat titik tengah sisi garis biru. Area gelap akan dipotong. Mouse juga bisa menggambar area langsung pada halaman. Di layar sentuh, pilih **Gambar area crop** sebelum menggambar agar usapan biasa tetap menggulir. **Reset Crop** mengembalikan semua margin ke nol.
3. Pilih seluruh halaman atau rentang tertentu. Satu set margin berlaku untuk seluruh cakupan. Margin persen mengikuti ukuran masing-masing halaman, sedangkan pt memakai jarak tetap. Konversi antarunit menggunakan ukuran halaman aktif. Arah atas, kanan, bawah dan kiri mengikuti tampilan termasuk rotasi. Batas crop persen tetap 45% per sisi.
4. Tombol **Hapus Hal.** dan kolom rentang saling memperbarui. Gunakan nomor halaman asli selama mengedit dan sisakan minimal satu halaman. **Download Hasil Edit** mengunduh salinan. **Terapkan untuk Konversi** mengganti berkas dalam daftar konversi. Setelah menghapus halaman, periksa kembali nomor pilihan gambar dan pengecualian karena keduanya belum dipetakan ulang.

Editor mengirim PDF untuk inspeksi awal dan saat menyimpan edit. Selama gulir dan zoom, browser merender halaman di sekitar layar secara bergiliran dengan PDF.js lokal. File tetap membutuhkan memori pada perangkat pengguna. Bila halaman tidak dapat dirender secara lokal, **Muat halaman dari server** mengunggah PDF untuk satu preview JPEG melalui API lama. Koneksi server diperlukan untuk inspeksi dan pengeditan.

Aset PDF.js 6.5.438 di `src/pdfmulti/web_static/vendor/pdfjs-6.5.438/` berasal dari paket npm `pdfjs-dist` (Apache-2.0). Modul dan worker dari `legacy/build` serta decoder JS JBIG2 dan OpenJPEG dari `wasm` disertakan bersama lisensinya. Aset dimuat sesuai kebutuhan dari origin aplikasi tanpa CDN atau instalasi Node di Raspberry Pi. Sertakan folder ini dan `pdf_preview.js` saat deployment. Server harus menyajikan `.mjs` sebagai JavaScript.

### 1. Instalasi dependensi Web

Pastikan langkah instalasi paket sistem & `venv` pada bagian **Instalasi** di atas sudah selesai, lalu jalankan di dalam `.venv`:

```bash
cd pdf-converter
source .venv/bin/activate
pip install --upgrade pip wheel
pip install -r requirements.txt
```

> Paket web yang terpasang otomatis dari `requirements.txt`: `fastapi`, `uvicorn[standard]`, dan `python-multipart`.  
> *(Catatan Raspbian/ARM 32-bit)*: Jika `uvicorn[standard]` lama mengompilasi `uvloop`/`watchfiles`, cukup pasang versi ringan:
> ```bash
> pip install fastapi uvicorn python-multipart
> ```

### 2. Jalankan server Web / PWA

```bash
# Default (1 worker Uvicorn, 4 slot konversi atau 1 dalam profil hemat, auto-cleanup 1 jam)
python web.py

# Raspberry Pi 3B dengan reverse proxy pada host yang sama
WEB_LOW_MEMORY=1 python web.py --host 127.0.0.1 --port 8000 --workers 1 --max-jobs 1 --job-ttl-seconds 3600

# Menyimpan folder job (input/output) di luar folder proyek
python web.py --jobs-dir /path/ke/pdfmulti_jobs

# Multi-worker Uvicorn (opsional untuk mesin ber-CPU & RAM besar)
python web.py --workers 4 --max-jobs 2 --job-ttl-seconds 3600

# Atau langsung lewat uvicorn dengan factory
WEB_MAX_CONCURRENT_JOBS=4 WEB_JOB_TTL_SECONDS=3600 WEB_JOBS_DIR=/path/ke/jobs \
  uvicorn --factory pdfmulti.web_app:create_app --host 0.0.0.0 --port 8000 --workers 4
```

**Opsi CLI `web.py` / Environment Variable:**

| Opsi CLI | Env Var | Default | Fungsi |
|---|---|---|---|
| `--host` | — | `0.0.0.0` | Host listen (pakai `0.0.0.0` agar bisa diakses dari HP/LAN). |
| `--port` | — | `8000` | Port server web. |
| `--max-jobs` | `WEB_MAX_CONCURRENT_JOBS` | `4` | Maksimal konversi paralel **per worker process**. Default profil hemat 1. |
| `--workers` | — | `1` | Jumlah proses Uvicorn. Limiter dan pengaturan sesi berlaku per proses. |
| `--job-ttl-seconds` | `WEB_JOB_TTL_SECONDS` | `3600` | Hapus otomatis folder job selesai/gagal lebih lama dari N detik (`3600` = 1 jam, `0` = nonaktif). |
| `--jobs-dir` | `WEB_JOBS_DIR` | `output/_web_jobs` | Folder penyimpanan job (`input/` & `output/`) di luar folder proyek. |
| `--reload` | — | mati | Auto-reload untuk pengembangan. |

> **Penting tentang `--workers` × `--max-jobs`**: Nilai `--max-jobs` berlaku **per worker process**. Jadi `--workers 4 --max-jobs 4` berarti kapasitas paralel total hingga **16 job bersamaan** (4 × 4). Karena OCR Tesseract dan Calibre cukup berat di CPU/RAM, untuk pemakaian sehari-hari lebih aman memakai **`--workers 1 --max-jobs 4`** (PC/laptop) atau **`--workers 1 --max-jobs 1`** (Raspberry Pi 3B).

#### Profil hemat Raspberry Pi 3B

Backend web mendeteksi awalan `Raspberry Pi 3 ` pada `/proc/device-tree/model`. Gunakan `WEB_LOW_MEMORY=1` jika informasi model tidak tersedia, misalnya di container. Nilai `0` menonaktifkan profil. Argumen `--max-jobs` dan `WEB_MAX_CONCURRENT_JOBS` eksplisit tetap diutamakan. Jika unit lama menetapkan 2, ubah ke 1 untuk menjalankan hanya satu konversi sekaligus. Untuk LAN langsung gunakan alamat listen yang sesuai jaringan. Contoh loopback membutuhkan proxy lokal untuk akses dari luar.

| Batas web | Profil hemat | Profil biasa |
|---|---:|---:|
| Slot konversi bawaan per proses | 1 | 4 |
| Job berjalan dan mengantre saat menerima job baru (`WEB_MAX_PENDING_JOBS`) | 3 | 32 |
| Formulir unggahan serentak per proses, termasuk editor | 1 | 4 |
| Target piksel render per halaman dan batas resolusi cover eksternal | 5 juta | 16 juta |
| Interval simpan progres berkala | 1,5 detik | 0,35 detik |
| `OMP_THREAD_LIMIT` untuk proses turunan bila belum disetel | 1 | Mengikuti sistem |

- Resolusi render diturunkan bila diperlukan. Pada A4, 5 juta piksel setara sekitar 227 DPI dan dapat memengaruhi OCR huruf kecil. Preview editor dibatasi sekitar 2 juta piksel. CLI mempertahankan resolusi yang dipilih. Batas raster tidak menjamin batas RAM total. Dokumen kompleks, OCR, EPUBCheck dan Calibre tetap membutuhkan sumber daya tambahan.
- Default `WEB_MAX_PDF_BYTES` 50 MiB per PDF, `WEB_MAX_TOTAL_UPLOAD_BYTES` 100 MiB untuk seluruh PDF dalam satu konversi, dan `WEB_MAX_COVER_BYTES` 10 MiB untuk sampul. Batas request multipart mencakup tambahan 512 KiB untuk header dan field. Pembacaan form dibatasi 300 detik. Selaraskan batas proxy dengan aplikasi dan pantau ruang disk sementara serta folder job.
- JSON opsi konversi dan pengaturan maksimal 32 KiB. Masing-masing pilihan halaman gambar dan pengecualian menerima maksimal 10.000 entri setelah ekspansi, termasuk pengulangan. Editor PDF berbagi batas 30 permintaan/menit/IP secara default (`WEB_PDF_EDIT_MAX_PER_MIN`).
- Bila server sibuk, tunggu sebelum mencoba kembali. HTTP 429 menunjukkan batas permintaan atau slot unggah, 503 menunjukkan antrean penuh atau shutdown, 413 menunjukkan batas ukuran atau resolusi. Gunakan satu worker pada Pi. Pengecekan kapasitas antarproses tidak atomik.
- Klien API harus menyimpan cookie sesi. Respons job menyembunyikan identitas sesi, PID, detail pemulihan dan pesan kesalahan internal. Log lengkap berada di folder job, yang harus disimpan di luar direktori publik.

### 3. Pembersihan Otomatis & Manual Riwayat Konversi

Setiap konversi lewat Web UI disimpan di `output/_web_jobs/<job_id>/` (atau folder `--jobs-dir` / `WEB_JOBS_DIR`). Agar ukuran folder tidak membengkak:

- **Auto-cleanup (default 1 jam)**: Saat server menyala, setiap 10 menit di background, dan secara berkala saat job baru dibuat, folder job yang sudah selesai/gagal lebih lama dari `--job-ttl-seconds` otomatis dihapus. Job yang masih `queued` atau `running` **tidak akan pernah dihapus**.
- **Tombol `Bersihkan Riwayat`**: Di pojok kanan atas Web UI tersedia tombol untuk langsung memanggil `POST /api/jobs/cleanup` (dengan konfirmasi) guna menghapus semua job selesai/gagal milik sesi Anda.

Buka di browser:
- **Komputer lokal**: `http://localhost:8000`
- **HP / tablet di Wi-Fi yang sama**: `http://<IP-komputer-atau-Raspberry-Pi>:8000` (cek IP dengan `hostname -I` di Linux atau `ipconfig getifaddr en0` di macOS).
- **Install sebagai PWA**: di Chrome/Edge/Brave/Safari, tekan tombol **Install App (PWA)** di pojok kanan atas UI (atau menu *Add to Home Screen* di HP).

### 4. Firewall LAN (opsional jika akses dari HP gagal)

- **Ubuntu / Raspbian (`ufw`)**:
  ```bash
  sudo ufw allow 8000/tcp
  ```
- **CachyOS (`ufw` / `firewalld`)**:
  ```bash
  sudo ufw allow 8000/tcp
  # atau jika memakai firewalld:
  sudo firewall-cmd --permanent --add-port=8000/tcp && sudo firewall-cmd --reload
  ```

### 5. Auto-start saat boot/restart dengan `systemd` (Raspberry Pi OS, Ubuntu, CachyOS)

Contoh `/etc/systemd/system/pdfmulti-web.service` untuk Pi 3B dengan proxy lokal. Sesuaikan pengguna, path dan alamat listen dengan deployment.

```ini
[Unit]
Description=Universal PDF Multi-Format Ebook Converter (Web/PWA)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/pdf-converter
Environment="WEB_LOW_MEMORY=1"
Environment="WEB_MAX_CONCURRENT_JOBS=1"
Environment="WEB_JOB_TTL_SECONDS=3600"
ExecStart=/home/pi/pdf-converter/.venv/bin/python web.py --host 127.0.0.1 --port 8000 --workers 1 --max-jobs 1 --job-ttl-seconds 3600
Restart=on-failure
RestartSec=5
TimeoutStopSec=60

[Install]
WantedBy=multi-user.target
```

Aktifkan dan jalankan:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now pdfmulti-web.service
sudo systemctl status pdfmulti-web.service
```

Untuk reload konfigurasi `systemd` dan restart service sekaligus setelah ada perubahan kode/config, cukup jalankan:
```bash
# Default: menunggu semua job aktif/antre selesai sebelum restart
./restart_service.sh

# Opsi tambahan: batas tunggu (detik), port khusus, atau paksa restart langsung
./restart_service.sh --port 8000 --timeout 600
./restart_service.sh --force
```

> *Penanganan restart otomatis*: Saat shutdown (`SIGTERM`), server berhenti menerima job baru (HTTP `503`) dan menyimpan status job yang belum selesai. Jika proses tetap terputus sebelum selesai (mis. karena `--force` atau crash), job tersebut otomatis dijadwalkan ulang dari awal saat service aktif kembali hingga dua percobaan ulang secara default (`WEB_MAX_JOB_AUTO_RETRIES`) (dengan `options` dan cover eksternal tetap terjaga).

---

## Penggunaan CLI & Contoh Perintah

### 1. Periksa ketersediaan dependensi
```bash
python main.py --check-deps
```

### 2. Konversi dasar ke EPUB 3
```bash
python main.py buku.pdf --format epub
```

### 3. PDF dengan teks Arab / non-Latin dan blok rata tengah sebagai gambar
```bash
python main.py "Prinsip Hidupku.pdf" --format epub \
    --ocr-lang ind+eng \
    --non-latin-as-image \
    --center-align-as-image
```
Potongan gambar teks non-Latin secara otomatis diperluas ke batas tinta (`expand_crop_box_to_ink`) agar harakat, huruf atas/bawah, serta tepi kata tidak terpotong.

### 4. Menggunakan cover gambar eksternal (`--cover`)
```bash
python main.py buku.pdf --format epub --cover ./sampul/cover_hd.jpg
```

### 5. Menyimpan halaman tertentu sebagai gambar (`--image-pages`)
```bash
python main.py "Teka-Teki Rumah Aneh (Uketsu).pdf" --format epub \
    --image-pages "2,3,41,109-111,159,181"
```

### 6. Menghapus halaman tertentu (`--exclude-pages`)
```bash
python main.py "Teka-Teki Rumah Aneh (Uketsu).pdf" --format epub \
    --exclude-pages "5,218-220"
```

### 7. Konversi ke beberapa format sekaligus / batch
```bash
# Beberapa format sekaligus
python main.py buku.pdf --format epub,azw3,xtc,xtch,xtcz --output-dir ./hasil

# Batch seluruh PDF di folder pdf/
python main.py --format epub,xtc

# Folder lain secara rekursif
python main.py ./koleksi_pdf --recursive --format epub,azw3 --output-dir ./hasil
```

---

## Referensi Lengkap Semua Opsi CLI

| Opsi | Contoh | Fungsi |
|---|---|---|
| `input_path` | `buku.pdf` / `./folder` | File PDF sumber atau folder berisi PDF (default: folder `pdf/`). |
| `--input-dir DIR` | `--input-dir ./koleksi` | Menentukan folder sumber PDF untuk mode batch. |
| `--recursive` | `--recursive` | Mencari file PDF secara rekursif di dalam subfolder. |
| `-f, --format LIST` | `--format epub,xtc` / `all` | Format output dipisah koma (`epub`, `azw3`, `xtc`, `xtch`, `xtcz`, atau `all`). |
| `-o, --output-dir DIR` | `-o ./hasil` | Folder tujuan utama output. |
| `--flat-output` | `--flat-output` | Simpan semua file langsung di folder output tanpa subfolder per format. |
| `--use-source-filename` | `--use-source-filename` | Pakai nama file PDF sumber alih-alih metadata judul buku. |
| `-c, --config FILE` | `-c custom.json` | Gunakan file konfigurasi JSON kustom. |
| `--cover FILE` | `--cover sampul.jpg` | Gunakan gambar eksternal (JPG/PNG/WebP) sebagai cover EPUB. |
| `--no-cover` | `--no-cover` | Jangan gunakan halaman pertama PDF sebagai cover EPUB. |
| `--image-pages SPEC` | `--image-pages "2,3,41,109-111"` | Simpan halaman terpilih langsung sebagai gambar tanpa teks/OCR. |
| `--exclude-pages SPEC` | `--exclude-pages "5,218-220"` | Hapus/lewati halaman terpilih dari hasil konversi. |
| `--keep-blank-pages` | `--keep-blank-pages` | Matikan penghapusan otomatis halaman kosong putih polos & hitam polos. |
| `--ocr-lang LANG` | `--ocr-lang ind+eng` | Bahasa Tesseract OCR (`ind`, `eng`, `eng+ind`, dll.). |
| `--no-ocr` | `--no-ocr` | Nonaktifkan OCR otomatis. |
| `--keep-page-numbers` | `--keep-page-numbers` | Biarkan nomor halaman tercetak di margin tetap ada. |
| `--no-footnotes` | `--no-footnotes` | Jangan pisahkan footnote dari teks utama. |
| `--footnote-ratio FLOAT` | `--footnote-ratio 0.80` | Rasio ukuran font footnote terhadap teks utama (`0.65` – `0.95`). |
| `--no-images` | `--no-images` | Nonaktifkan ekstraksi gambar/ilustrasi konten. |
| `--preserve-font-styles` | `--preserve-font-styles` | Pertahankan style font inline: bold, italic, monospace, superscript (default: aktif). |
| `--no-font-styles` | `--no-font-styles` | Keluarkan teks polos tanpa style font inline. |
| `--non-latin-as-image` | `--non-latin-as-image` | Simpan teks non-Latin (Arab/Quran/CJK) & OCR Arab kacau sebagai gambar inline (auto-expand batas tinta). |
| `--center-align-as-image` | `--center-align-as-image` | Simpan blok teks rata tengah (*center alignment*) sebagai gambar dari halaman PDF. |
| `--toc-metadata-only` | `--toc-metadata-only` | Hanya ambil chapter/TOC dari metadata bookmark PDF (default: aktif). |
| `--check-deps` | `--check-deps` | Periksa ketersediaan backend PDF, Tesseract, Calibre, EPUBCheck, dan LZ4. |
| `--log-level LEVEL` | `--log-level DEBUG` | Atur level log (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `--quiet` | `--quiet` | Sembunyikan progress bar di terminal. |

---

## Konfigurasi (`config/settings.json`)

Semua opsi default disimpan di `config/settings.json` dan dapat diubah tanpa mengetik ulang argumen CLI:

- **Umum (`general`)**: `input_dir`, `output_dir`, `log_dir`, `log_level`, `temp_cleanup`, `organize_by_format`, `use_metadata_title_filename`.
- **EPUB (`epub`)**:
  - `continuous_flow` (`true`), `format_dialogue` (`true`), `preserve_font_styles` (`true`).
  - `remove_page_numbers` (`true`), `remove_blank_pages` (`true`).
  - `separate_footnotes` (`true`), `footnote_font_ratio` (`0.82`).
  - `use_headings` (`false`), `toc_from_metadata_only` (`true`), `auto_toc` (`true`), `fallback_toc_title`.
  - `cover_image_path` (`""`), `cover_from_first_page` (`true`), `cover_dpi` (`150`), `cover_max_width` (`1200`), `cover_quality` (`88`).
  - `preserve_display_pages_as_image` (`true`), `display_page_font_ratio` (`1.65`), `display_page_dpi` (`180`).
  - `image_only_pages` (`[]`), `exclude_pages` (`[]`).
  - `extract_images`, `optimize_images`, `image_max_width`, `image_max_height`, `image_quality`, `image_format`.
- **OCR (`ocr`)**: `enabled`, `languages`, `dpi`, `min_text_chars_per_page`, `min_ocr_confidence`, `fallback_render_page_on_failure`, `tesseract_psm`, `tesseract_oem`, `mask_embedded_images` (`true`), `filter_diagram_noise` (`true`).
- **Kindle (`kindle`)**: `enabled`, `backend` (`ebook-convert`), `extra_args`.
- **Xteink (`xteink`)**: `enabled`, `device_preset`, `width` (`480`), `height` (`800`), `dithering`, `xtcz_block_size` (`4096`), `render_dpi`, `reading_direction`.

---

## Menjalankan Pengujian

Setelah instalasi requirements.txt, pasang ReportLab untuk membuat PDF sintetis di lingkungan pengembangan. Paket ini juga masuk ekstra `dev`. Server produksi tidak membutuhkannya.

```bash
python3 -m pip install "reportlab>=4.0"
PYTHONPATH=src python3 -m unittest discover -s tests -v
WEB_LOW_MEMORY=1 PYTHONPATH=src python3 -m unittest discover -s tests -q
```
Saat ini terdapat **125 unit & integration test** (mencakup konversi batch, dialog OCR, infografik scan dan digital, ilustrasi berlapis, masking gambar & ikon kecil, halaman display/border, `--image-pages`, `--exclude-pages`, penghapusan halaman kosong putih/hitam, cover eksternal, style font inline, TOC metadata-only, `--non-latin-as-image` & `--center-align-as-image`, auto-expand crop tinta, editor PDF pra-konversi, editor EPUB pasca-konversi, isolasi & batas sesi, perbaikan environment Calibre AZW3, eksekusi multi-tab paralel, persistensi `status.json` lintas worker, serta auto-cleanup & manual cleanup).

---

## Troubleshooting

1. **Error `lxml` atau `libxml2` saat `pip install`**:
   - **CachyOS / Arch**: `sudo pacman -S libxml2 libxslt base-devel`
   - **Ubuntu / Raspbian**: `sudo apt install -y libxml2-dev libxslt1-dev build-essential`
   Jika wheel `lxml` belum tersedia, pasang paket sistem (`python-lxml` di Arch atau `python3-lxml` di Ubuntu/Raspbian) dan gunakan `python3 -m venv --system-site-packages .venv`.

2. **Tesseract tidak mengenali bahasa Indonesia (`ind`)**:
   - **CachyOS / Arch**: `sudo pacman -S tesseract-data-ind`
   - **Ubuntu / Raspbian**: `sudo apt install -y tesseract-ocr-ind`
   Periksa dengan `tesseract --list-langs`.

3. **Backend `ebook-convert` (AZW3) tidak ditemukan**:
   Pasang Calibre melalui `sudo pacman -S calibre` (CachyOS), `sudo apt install -y calibre` (Ubuntu/Raspbian), atau `brew install --cask calibre` (macOS).

4. **`PyMuPDF` (menggunakan `import pymupdf`, bukan `fitz` yang sudah deprecated) gagal dipasang**:
   Aplikasi otomatis menyediakan fallback pembaca PDF menggunakan `pdfplumber` + `pypdfium2` + `pypdf`.

5. **Error AZW3 `ModuleNotFoundError: No module named 'msgpack'` saat menjalankan Calibre di dalam `.venv`**:
   Sudah ditangani otomatis oleh `KindleEncoder._build_clean_env()` yang membersihkan `VIRTUAL_ENV`, `PYTHONPATH`, `PYTHONHOME`, dan path `.venv/bin` sebelum memanggil `ebook-convert`.

6. **Teks Arab di PDF hasil scan masih terbaca sebagai teks acak atau terpotong**:
   Aktifkan opsi `--non-latin-as-image` (atau centang di Web UI). Sistem akan mendeteksi blok OCR Arab yang kacau lalu memotongnya sebagai gambar dengan perluasan otomatis ke batas tinta (`expand_crop_box_to_ink`).

7. **Ukuran folder proyek membengkak setelah banyak konversi Web UI**:
   Gunakan `--jobs-dir /path/luar/project` atau environment variable `WEB_JOBS_DIR`, atau tekan tombol **Bersihkan Riwayat** di Web UI. Folder `output/_web_jobs/` juga otomatis dibersihkan setiap 1 jam (`--job-ttl-seconds 3600`).

8. **Status CPU, dependensi atau pratinjau hilang setelah pembaruan di belakang CDN**

   Periksa tab Network. HTML baru yang memuat JavaScript lama bisa menghentikan inisialisasi sebelum permintaan ke `/api/health` dan `/api/system`. Bandingkan isi aset dan header `CF-Cache-Status` serta `Age` di domain publik dengan versi di server.

   Versi `pdf2ebook-shell-v22` memakai `?v=22` untuk CSS, JavaScript utama, modul pratinjau dan service worker. Saat memperbarui frontend, naikkan angka di `index.html`, `CACHE_NAME` dan `APP_SHELL` di `sw.js` bersama-sama. Kirim backend dan seluruh aset dalam satu rilis. Pertahankan parameter `v` dalam kunci cache CDN. Hindari aturan yang memaksa cache untuk `/`, `/sw.js`, `/manifest.json` atau `/api/*`.

   Bila aset lama masih tersaji, gunakan [Custom Purge per URL di Cloudflare](https://developers.cloudflare.com/cache/how-to/purge-cache/purge-by-single-file/) untuk URL lama yang bermasalah, terutama `/static/app.js` dan `/static/styles.css`. Muat ulang paksa dengan Ctrl+Shift+R atau Cmd+Shift+R. Pastikan ketiga aset aplikasi memakai versi yang sama, API status kembali dipanggil dan editor dapat menampilkan PDF.


---

## Keterbatasan & Status Kompatibilitas

| Format | Status | Catatan |
|---|---|---|
| **EPUB 3** | Siap Pakai | Validasi struktur internal dijalankan otomatis. Disarankan memvalidasi ulang dengan `epubcheck` jika tersedia di sistem Anda. |
| **Kindle AZW3** | Bergantung Eksternal | Memerlukan instalasi **Calibre (`ebook-convert`)**. Tidak dapat dihasilkan tanpa Calibre. |
| **Xteink XTC** | Eksperimental | Mengikuti spesifikasi komunitas publik Xteink X4 (`XTG` 1-bit). **Belum diuji langsung di perangkat fisik Xteink.** |
| **Xteink XTCH** | Eksperimental | Mengikuti spesifikasi komunitas publik Xteink X4 (`XTH` 2-bit grayscale). **Belum diuji langsung di perangkat fisik Xteink.** |
| **Xteink XTCZ** | Eksperimental | Menggunakan wrapper `XTZ4`. Memerlukan paket `lz4` untuk kompresi penuh; tanpa `lz4` chunk disimpan raw valid (`bit-31` flag). **Belum diuji langsung di perangkat fisik Xteink.** |

---

## Lisensi

MIT License.
