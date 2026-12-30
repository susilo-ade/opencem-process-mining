# Pipeline Process Mining + RPA — Microgrid PV-Baterai (OpenCEM)

> **Revisi desain (20 Des 2026).** SOP v2 dihapus. Satu-satunya model acuan adalah **SOP PV-first**. Evaluasi RPA hanya memakai **skenario C** (bot tanpa konteks, tujuan biaya), dibandingkan dengan **event log as-is** (data nyata). Pertanyaan penelitian Fase 2: *apakah bot RPA dapat meningkatkan nilai fitness terhadap SOP PV-first dibanding operasi as-is?* Kode sudah disesuaikan dan diuji (lihat bagian 10).

Pipeline ini menjalankan seluruh metode project dalam satu perintah:

```
data sensor + konteks
  → [1] preprocessing (1 menit)          → [2] event abstraction (aturan) + event konteks
  → [3] event abstraction k-means         → [4] discovery (IM/HM) + kualitas model
  → [5] conformance vs SOP PV-first       → [6] R1–R5, performa, varian, drift
  → [7] bot RPA C (jadwal pengisian grid) → [8] simulasi bot C di simulator OpenCEM
  → [9] re-mining hasil simulasi vs SOP PV-first, dibandingkan dengan as-is → ringkasan (output/RINGKASAN.md)
```

Baris 1–6 adalah **Fase 1 (process mining / diagnosis)**. Baris 7–9 adalah **Fase 2 (RPA / eksekusi dan evaluasi)**, dan hasilnya kembali di-mining (loop tertutup).

---

## 1. Struktur folder

```
pv-pm-rpa/
├── run_pipeline.py          # pipeline lengkap (semua tahap)
├── bot_daily.py             # bot RPA harian (operasi nyata / uji historis)
├── config.yaml              # semua parameter: ambang, SOP, tarif, baterai, bot, simulasi
├── requirements.txt
├── pvpm/
│   ├── common.py            # baca data, konfigurasi, tarif TOU
│   ├── preprocess.py        # tahap 1: resampling + flag state (histeresis, debounce)
│   ├── abstraction.py       # tahap 2: event log aturan + konteks (CSV, XES)
│   ├── kmeans_abs.py        # tahap 3: event log k-means
│   ├── sop.py               # SOP PV-first (process tree → Petri net)
│   ├── pmtools.py           # alignment paralel + metrik kualitas
│   ├── discovery.py         # tahap 4
│   ├── conformance.py       # tahap 5
│   ├── analysis.py          # tahap 6
│   ├── rpa.py               # tahap 7: bot RPA C (prediksi, planner, executor, fallback)
│   ├── simulation.py        # tahap 8–9: simulasi bot C + re-mining + banding as-is (Wilcoxon)
│   └── report.py            # ringkasan markdown
├── scripts/
│   ├── download_data.py     # unduh dataset OpenCEM dari GitHub
│   └── setup_simulator.sh   # unduh simulator OpenCEM ke ext/
├── data/                    # (Anda isi) data/measurements/*.csv, data/context/*.csv
└── output/                  # (dibuat otomatis) semua hasil
```

Catatan: versi kode ini tidak memiliki tahap `figures`. Jika Anda punya modul `figures` di versi lain, gambar 14 perlu diubah agar membaca `simulation/fitness_paired_per_case.csv` (lihat bagian 6).

---

## 2. Instalasi

Butuh Python 3.10 atau lebih baru.

```bash
cd pv-pm-rpa
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
bash scripts/setup_simulator.sh      # Windows: git clone https://github.com/OpenCEM-platform/opencem_simulator.git ext/opencem_simulator
```

Opsional:
- **Gambar Petri net/DFG (.png):** pasang Graphviz (`apt install graphviz`, `brew install graphviz`, atau installer Windows). Tanpa Graphviz, pipeline tetap jalan dan hanya melewati gambar.
- **Executor Modbus ke inverter nyata:** `pip install pymodbus`.

---

## 3. Menyiapkan data

```bash
# semua partisi (~855 MB)
python scripts/download_data.py

# sebagian bulan saja (konteks selalu diunduh semua, ukurannya kecil)
python scripts/download_data.py --from 2025-10 --to 2026-01
```

Skrip mengunduh lewat `raw.githubusercontent.com`. Jika muncul `getaddrinfo failed` karena DNS memblokir domain itu, ganti DNS ke 1.1.1.1 / 8.8.8.8, atau unduh lewat git (sparse checkout dari `github.com`):

```bash
git clone --depth 1 --filter=blob:none --sparse https://github.com/OpenCEM-platform/opencem-dataset.git ds
cd ds && git sparse-checkout set --no-cone '/data/measurements/2025-12-*' '/data/context/*'
```

Lalu salin `ds/data/measurements` dan `ds/data/context` ke `data/`. Pilihan lainnya adalah menyalin isi `data.zip` Anda sehingga strukturnya menjadi `data/measurements/*.csv` dan `data/context/*.csv`.

## 4. Menjalankan pipeline

```bash
# semua tahap, periode di config.yaml
python run_pipeline.py

# uji cepat: 2 bulan, alignment 20 trace per inverter, batas 30 detik per trace
python run_pipeline.py --start 2025-12-01 --end 2026-01-10 --sample 20 --timeout 30

# tahap tertentu saja (tahap sebelumnya harus sudah pernah dijalankan)
python run_pipeline.py --stages discovery,conformance
python run_pipeline.py --stages simulate,report --sim-start 2025-10-01 --sim-end 2026-01-10
```

| Opsi | Arti |
|---|---|
| `--stages` | `preprocess, abstraction, kmeans, discovery, conformance, analysis, simulate, report` atau `all` |
| `--start`, `--end` | rentang tanggal lokal untuk process mining |
| `--sample N` | alignment Fase 1 hanya untuk N trace per inverter (0 = semua). Tahap `simulate` selalu meng-align semua hari di periode simulasi, untuk as-is maupun C |
| `--workers N\|auto` | jumlah proses paralel untuk alignment & simulasi (default `auto`) |
| `--timeout S` | batas waktu alignment per trace (detik); trace yang melewati batas dicatat di `conformance_skipped_*.csv` |
| `--sim-start`, `--sim-end` | periode simulasi RPA (harus berada di dalam `--start/--end` agar ada event log as-is) |
| `--sim-inverter 1,2` | inverter yang disimulasikan (default `simulation.inverters`) |
| `--planner rule\|lp` | perencana bot (aturan atau linear programming) |
| `--output DIR` | folder hasil (berguna untuk membandingkan beberapa run) |

**Perkiraan waktu.** Di mesin uji 2 core, data 45 hari (Fase 1 sampel 10 trace, simulasi 31 hari × 2 inverter) selesai dalam ±20 detik tanpa tahap kmeans/discovery. Lihat bagian 5 untuk penyetelan kecepatan.

---

## 5. Performa & penyetelan untuk laptop

Pipeline otomatis menyesuaikan diri dengan CPU dan RAM (`conformance.workers: auto`): jumlah proses = thread logis − 2, dibatasi RAM bebas (~0,45 GB per proses). Untuk Intel Core i5-1335U (10 core, 12 thread), nilai `auto` menjadi **10 proses**. Baris pertama log menampilkan angka yang dipakai.

Optimasi yang sudah ada:

| Bagian | Optimasi | Efek (diukur di mesin uji 2 core) |
|---|---|---|
| Alignment (discovery & conformance) | satu pool proses dipakai ulang; Petri net dikirim sekali; varian yang sama hanya di-align sekali; penjadwalan dinamis, trace terpanjang dulu | skala hampir linear dengan jumlah core; hasil identik |
| Simulasi bot C | INV1 dan INV2 disimulasikan paralel | ±5 s per inverter untuk 31 hari |
| Preprocessing | histeresis vektor (tanpa loop Python); hanya kolom yang dipakai dibaca; pyarrow jika terpasang | hasil identik |
| Reproduksibilitas | `PYTHONHASHSEED=0` dikunci otomatis (Heuristic Miner PM4Py bergantung urutan set) | angka HM sama di setiap run |

Tips untuk laptop U-series (daya 15 W):
- **Colokkan charger** dan pilih *Power mode: Best performance* di Windows (Settings → System → Power). Pada baterai, CPU diturunkan frekuensinya dan alignment bisa 2× lebih lambat.
- **Pasang pyarrow** (`pip install pyarrow`) untuk mempercepat pembacaan CSV data penuh.
- **Kalau laptop panas atau terasa berat** saat dipakai kerja lain, turunkan ke `--workers 6`. Core performa hanya 2; sisanya core efisiensi yang lebih lambat, jadi menambah proses di atas 10 tidak banyak membantu.
- **Bagian paling lama adalah alignment model Inductive Miner** di tahap discovery. Waktunya praktis ditentukan oleh trace yang mentok di batas waktu: jumlah trace yang timeout × `--timeout` ÷ jumlah proses. Untuk eksplorasi, gunakan `--sample 60 --timeout 120`. Untuk angka final paper, gunakan `--timeout 600` dan biarkan berjalan (sebaiknya malam hari).
- Matikan `preprocess.export_csv` jika tidak butuh `states_1min.csv.gz` (pipeline tetap memakai `.pkl` yang jauh lebih cepat).
- RAM: data penuh (4 juta baris) butuh sekitar 2–3 GB saat preprocessing. Setiap proses alignment butuh ±0,45 GB.

## 6. Keluaran

| File | Isi |
|---|---|
| `states_1min.csv.gz` | state per menit per inverter: nilai sensor + flag `pv_on`, `grid_on`, `high_load`, `batt_mode`, `soc_full`, `soc_low` |
| `event_log.csv`, `event_log.xes` | event log (case = `INV{n}_{tanggal}`), sensor + konteks |
| `cases.csv` | atribut case: hari kerja/libur, job GPU/komputasi, coverage, `included` |
| `context_episodes.csv` | log workstation yang digabung jadi episode job (hanya untuk analisis konteks Fase 1; bot C tidak memakainya) |
| `analysis/event_log_kmeans.csv`, `kmeans_centroids.csv`, `kmeans_elbow.csv`, `rule_vs_cluster_crosstab.csv` | abstraksi k-means |
| `pm4py/model_quality.csv` | fitness (TBR & alignment), precision, generalization, simplicity per model |
| `pm4py/*.pnml`, `*.png` | model hasil discovery dan SOP PV-first |
| `pm4py/dfg_INV*.csv`, `dfg_performance_INV*.csv` | DFG frekuensi & waktu antaraktivitas |
| `pm4py/conformance_per_case.csv` | fitness, log move, model move per case (as-is, Fase 1) |
| `pm4py/conformance_summary_by_inverter.csv` | ringkasan fitness PV-first per inverter |
| `pm4py/conformance_deviations_sop_pv_first.csv` | deviasi per aktivitas |
| `analysis/rule_deviations_*.csv` | R1–R5: total, per case, per inverter, per bulan |
| `analysis/performance_per_case.csv`, `performance_by_group.txt` | durasi impor grid, episode, waktu sampai penuh, beban tinggi |
| `analysis/variants_by_inverter.csv` | varian proses |
| `analysis/drift_fitness_by_period.csv`, `drift_fitness_by_month.csv`, `fitness_by_context.csv` | drift & pengaruh konteks |
| `simulation/comparison_asis_vs_C.csv` | **tabel utama evaluasi RPA**: as-is vs bot C per inverter dan gabungan |
| `simulation/wilcoxon_pv_first.csv` | uji Wilcoxon signed-rank berpasangan per inverter dan gabungan |
| `simulation/fitness_paired_per_case.csv` | per hari: fitness as-is, fitness C, selisih, episode impor, deviasi utama, metrik operasi |
| `simulation/conformance_sop_pv_first_{asis,C}.csv` | hasil alignment per case |
| `simulation/conformance_deviations_sop_pv_first_{asis,C}.csv` | deviasi per aktivitas |
| `simulation/event_log_C.csv` | event log hasil simulasi bot C (case = `C_INV{n}_{tanggal}`) |
| `simulation/plans_C.csv` | jadwal yang dibuat bot setiap hari + alasannya |
| `simulation/states_C_INV*.pkl` | state per menit hasil simulasi |
| `rpa/bot_event_log.csv`, `rpa/schedules/*.json`, `rpa/notifications.log` | jejak bot harian |
| `RINGKASAN.md` | tabel-tabel utama dalam satu file |

Kolom `comparison_asis_vs_C.csv`:
- `mean_fitness`, `median_fitness`, `pct_perfect_fit`: fitness terhadap SOP PV-first
- `grid_import_episodes_per_day`, `lm_grid_import_start_per_day`, `mm_soc_low_per_day`: penjelas perubahan fitness
- `cost_per_day`, `grid_import_kwh_per_day`, `grid_import_min_per_day`, `grid_charge_kwh_per_day`
- `min_soc`, `R1..R5_pct_cases`: keamanan baterai dan pelanggaran aturan
- `load_fc_mae_w`, `load_fc_rmse_w`, `n_plans`, `n_fallback`: kualitas prediksi beban bot (hanya baris C)

Kolom `wilcoxon_pv_first.csv`: `n_days`, median dan rata-rata fitness as-is dan C, `median_diff_C_minus_asis`, `n_C_higher/n_equal/n_C_lower`, `W`, `p_two_sided`, `p_C_greater` (satu arah: C > as-is), `rank_biserial_r` (ukuran efek, −1..1). Uji hanya dihitung jika ada ≥5 hari dengan selisih ≠ 0.

---

## 7. Konfigurasi penting (`config.yaml`)

- **`abstraction`** mengatur ambang state. Setiap pasangan on/off adalah histeresis, dan `debounce_min` adalah durasi minimum suatu state (menghapus flapping PV/grid). Konvensi dataset yang dipakai:
  - `battcurr` negatif berarti charge.
  - Nilai `battcurr` di atas 3276,7 adalah overflow 16-bit dan dikoreksi otomatis.
  - Sumber charge ditentukan dari `linechgcurr` vs `pvchgcurr`.
  - Daya grid diambil dari `linepowerw_a`, beban dari `outsumw`.
- **`conformance.project_to_sop_alphabet`**: aktivitas di luar SOP (mis. High Load) dibuang sebelum alignment.
- **`rules`** mengatur ambang R1–R5. Case dihitung melanggar jika durasi pelanggarannya ≥ `min_minutes_per_case` menit.
- **`drift.breakpoints`**: tanggal pemisah periode per inverter.
- **`tariff`**: tarif TOU untuk simulasi dan biaya as-is. Pembagian jam mengikuti kebijakan seragam Guangdong (puncak 10–12 & 14–19, lembah 0–8, rasio 1,7 : 1 : 0,38). **Harga flat 0,65 CNY/kWh adalah asumsi**: ganti dengan tarif resmi yang Anda kutip di paper.
- **`battery`**: kapasitas 10,24 kWh (51,2 V × 200 Ah), SOC minimum, daya pengisian grid maksimum, efisiensi.
- **`bot`**: jam keputusan, horizon, perencana, executor, Modbus, notifikasi. Bot tidak memakai konteks.
- **`simulation`**: `inverters` (default `[1, 2]`), periode, `step_s`, `parallel`, `warmup_days` (default 1: hari pertama dibuang dari perbandingan karena sebelum keputusan pertama pukul 16:00 belum ada jadwal).

SOP didefinisikan sebagai process tree di `pvpm/sop.py` (`SOP_PV_FIRST`). Petri net dibuat otomatis.

---

## 8. Bot RPA

### 8.1 Cara kerja (bot C, tanpa konteks)

Bot berjalan sekali sehari pada `bot.decision_hour` (default 16:00). Tujuannya meminimalkan biaya listrik; bot **tidak** dirancang untuk menegakkan PV-first. Kepatuhan terhadap PV-first diukur sebagai hasil, bukan dijadikan batasan.

1. **Prediksi beban.** Profil median 28 hari (hari kerja/akhir pekan × jam).
2. **Prediksi PV.** Rata-rata per jam selama 7 hari terakhir (persistence).
3. **Rencana.**
   - Planner `lp` (default): linear programming sesuai persamaan (3) paper OpenCEM. Pengisian dari grid dilarang di jam yang diprediksi ber-PV (R1, yang juga berlaku di PV-first). LP juga boleh "menahan baterai" dan memakai grid untuk beban di jam lembah.
   - Planner `rule`: bot mensimulasikan baterai per jam. Jika ada defisit, bot mengisi baterai dari grid pada jam termurah, tetapi hanya jika harga jam itu dibagi efisiensi masih lebih murah dari harga jam defisit.
4. **Eksekusi.** `dry_run` menulis JSON, `simulator` dipakai oleh tahap simulasi, dan `modbus` menulis ke inverter.
5. **Catat.** Bot menulis event `Schedule Set` ke `rpa/bot_event_log.csv`.
6. **Fallback.** Jika data atau prediksi gagal, bot **tidak memasang jadwal grid** (inverter kembali ke perilaku PV-first) dan mengirim notifikasi.

**Konsekuensi yang perlu dibahas di paper.** Impor grid terjadwal di jam lembah menghasilkan *Grid Import Start* tanpa *SOC Low*, yaitu deviasi utama terhadap PV-first. Kenaikan fitness datang dari berkurangnya jumlah episode impor grid per hari (as-is ±4 episode/hari, bot ±1), bukan dari hilangnya deviasi itu. Karena itu fitness bot C tidak mencapai 1 (lihat bagian 10).

### 8.2 Uji pada data historis

```bash
python run_pipeline.py --stages preprocess,abstraction --start 2025-11-16 --end 2026-01-15
python bot_daily.py --inverter 1 --at "2025-12-18 16:00"                 # planner dari config (lp)
python bot_daily.py --inverter 1 --at "2025-12-18 16:00" --planner rule
```

### 8.3 Operasi nyata

1. Pastikan `states_1min` diperbarui setiap hari (`python run_pipeline.py --stages preprocess --start <28 hari lalu> --end <hari ini>`).
2. Isi peta register Modbus inverter SPI4880 di `bot.modbus.registers`. **Alamat register sengaja dikosongkan.** Ambil dari dokumentasi Modbus vendor inverter, dan uji dulu dengan `--executor dry_run`.
3. Jadwalkan dengan cron (waktu lokal):

   ```cron
   0 16 * * *  cd /path/pv-pm-rpa && .venv/bin/python bot_daily.py --inverter 1 --executor modbus
   ```

   Di Windows, gunakan Task Scheduler. Jika inverter hanya bisa diatur lewat portal web vendor, ganti `Executor._modbus` dengan langkah UI (mis. UiPath/Power Automate yang dipanggil dari Python).
4. Notifikasi ditulis ke `rpa/notifications.log`. Isi `bot.notify.webhook_url` untuk meneruskannya ke Slack/Teams atau ke Telegram melalui bot relay.

---

## 9. Evaluasi: as-is vs bot C

**Pertanyaan penelitian.** Apakah bot RPA (skenario C) meningkatkan fitness terhadap SOP PV-first dibanding operasi as-is?

| Log | Sumber | Keterangan |
|---|---|---|
| As-is | event log nyata dari Fase 1 (`event_log.csv`, case `included`) | operasi inverter sebenarnya |
| C | event log hasil simulasi bot C | PV dan beban diputar ulang dari data terukur |

Kedua log memakai inverter dan hari yang sama, aturan abstraksi yang sama (`states_to_events`: ambang, debounce, event sintetis 00:00/23:59), proyeksi ke alfabet SOP yang sama, dan `--timeout` alignment yang sama. Hari pertama simulasi dibuang (`warmup_days`). Simulator: `BatteryLinear` dan `GridPriced` dari OpenCEM; pengisian dari grid berhenti begitu PV aktual menyala; bot hanya memakai riwayat sampai jam keputusan (tanpa kebocoran data).

**Metrik utama**
- Fitness alignment terhadap SOP PV-first per case; rata-rata, median, dan % trace fit sempurna per inverter.
- Uji berpasangan per hari: Wilcoxon signed-rank (H0: tidak ada perbedaan fitness as-is vs C), dua arah dan satu arah (C > as-is), dengan median selisih dan rank-biserial *r*.

**Metrik penjelas (kenapa fitness berubah)**
- Jumlah episode impor grid per hari, log move *Grid Import Start*, model move *SOC Low*.
- Deviasi per aktivitas (`conformance_deviations_sop_pv_first_{asis,C}.csv`).

**Metrik sekunder (dampak operasi)**
- Biaya, impor grid (kWh dan menit), pengisian dari grid, SOC minimum, R1–R5.
- Biaya as-is dihitung dari `linepowerw_a` terukur × tarif TOU yang sama.

Tarif memengaruhi metrik biaya dan juga jam yang dipilih bot. Uji sensitivitas sebaiknya dilakukan dengan tarif resmi dan minimal satu variasi tarif.

---

## 10. Contoh hasil uji (setelah revisi)

Uji end-to-end di mesin 2 core: data 17 Nov – 31 Des 2025, simulasi 1–31 Des 2025 (30 hari dibandingkan per inverter setelah warmup), planner LP, tarif asumsi, `--timeout 30`. Tahap kmeans/discovery tidak dijalankan. **Angka ini hanya untuk memeriksa pipeline, bukan untuk paper.**

| | INV1 as-is | INV1 C | INV2 as-is | INV2 C |
|---|---|---|---|---|
| Fitness PV-first (rata-rata) | 0,816 | 0,828 | 0,756 | 0,879 |
| Fitness PV-first (median) | 0,823 | 0,828 | 0,814 | 0,910 |
| % trace fit sempurna | 0% | 0% | 0% | 0% |
| Episode impor grid/hari | 4,13 | 1,00 | 4,07 | 1,47 |
| Biaya/hari (CNY, tarif asumsi) | 4,17 | 1,00 | 7,73 | 2,49 |
| Impor grid (menit/hari) | 857 | 478 | 831 | 444 |
| SOC min | 87% | 57% | 35% | 19,8% |
| R4 (% case) | 30% | 0% | 73% | 40% |

Uji Wilcoxon (fitness C vs as-is):

| | n hari | Median selisih | C lebih tinggi / lebih rendah | p dua arah | p satu arah (C > as-is) | r |
|---|---|---|---|---|---|---|
| INV1 | 30 | +0,009 | 17 / 13 | 0,26 | 0,13 | 0,24 |
| INV2 | 30 | +0,095 | 29 / 1 | <0,001 | <0,001 | 0,97 |
| Gabungan | 60 | +0,057 | 46 / 14 | <0,001 | <0,001 | 0,72 |

Cara membaca:
- Bot C menaikkan fitness PV-first secara signifikan di INV2, tetapi tidak signifikan di INV1.
- Kenaikan berasal dari episode impor grid yang turun dari ±4 menjadi ±1 per hari. Deviasi tersisa tetap *Grid Import Start/End* tanpa *SOC Low*, sehingga tidak ada trace yang fit sempurna.
- INV1 sudah relatif rapi di as-is (fitness 0,82), jadi ruang perbaikannya kecil. INV2 punya lebih banyak episode grid dan flapping, sehingga bot memberi perbaikan besar.
- Jalankan ulang dengan data penuh, tarif resmi, dan `--timeout 600` untuk paper.

## 11. Perbedaan dengan run output_01 sebelumnya

Pipeline ini menyusun ulang event log, jadi angkanya tidak identik dengan output_01:
- Event yang jatuh di menit yang sama diurutkan secara konsisten: akhir episode dulu, lalu pemicu (SOC Low → Grid Import Start → PV Start), lalu mode baterai.
- Episode yang sudah berjalan saat 00:00 atau masih berjalan saat 23:59 diberi event batas sintetis (`synthetic=True`), sehingga setiap episode punya Start dan End.
- Conformance memproyeksikan log ke alfabet SOP.
- R1–R5 memakai durasi minimum per case.

Pakai angka dari run baru ini untuk paper, dan sebutkan aturan abstraksi di atas di bagian metode.

---

## 12. Batasan

- Validasi bot hanya dilakukan lewat simulasi (replay data). Prediksi PV sederhana (persistence), dan tarif adalah asumsi yang harus diganti.
- **Pembanding dan bot berasal dari sumber berbeda.** As-is adalah data nyata, sedangkan C adalah keluaran simulator. Sebagian selisih fitness bisa berasal dari perbedaan perilaku simulator dan inverter asli (mis. flapping PV/grid yang tidak ada di simulator), bukan dari bot. Mitigasi: abstraksi identik untuk kedua log, dan bila perlu satu replay as-is di simulator sebagai pemeriksaan (bukan skenario).
- Bot dioptimalkan untuk biaya, sehingga fitness PV-first-nya dibatasi oleh desain: impor grid terjadwal tanpa SOC Low tetap dihitung sebagai deviasi.
- Metrik operasi as-is hanya dihitung dari menit yang teramati (case dengan coverage ≥80%), sedangkan simulasi selalu lengkap. Biaya dan menit impor as-is bisa sedikit lebih rendah dari kenyataan.
- Model baterai linear (efisiensi tetap, tanpa degradasi).

## 13. Atribusi & lisensi

- Dataset dan simulator: OpenCEM (CC BY 4.0). Wajib mengutip Bartels et al., arXiv:2604.05429.
- PM4Py berlisensi AGPL-3.0.

## 14. Pemecahan masalah

| Gejala | Solusi |
|---|---|
| `getaddrinfo failed` saat unduh data | DNS memblokir raw.githubusercontent.com; pakai git sparse checkout (bagian 3) atau ganti DNS ke 1.1.1.1 / 8.8.8.8 |
| `Tidak ada file measurement untuk ...` | periksa `paths.data_dir` dan rentang `--start/--end` |
| `Simulator OpenCEM tidak ditemukan` | jalankan `bash scripts/setup_simulator.sh` atau ubah `paths.simulator_src` |
| `tidak ada case as-is (included) di periode simulasi` | periode simulasi harus berada di dalam periode `abstraction`; jalankan ulang `preprocess,abstraction` dengan `--start/--end` yang mencakupnya |
| Alignment sangat lama | kurangi `--sample`, turunkan `--timeout`, pastikan charger terpasang (lihat bagian 5) |
| Laptop hang / kehabisan RAM | `--workers 4` |
| Gambar .png tidak muncul | pasang Graphviz (opsional) |
| `states_1min belum ada` saat menjalankan bot | jalankan tahap `preprocess,abstraction` dulu |
| Bot selalu fallback | cek `rpa/notifications.log`; biasanya riwayat < 2 hari atau data kosong |
