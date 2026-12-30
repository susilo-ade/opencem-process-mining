"""Membuat gambar paper dari folder keluaran run_pipeline.py.

Pakai:  python buat_gambar.py --output output --ke gambar
Butuh:  pandas, matplotlib  (pip install pandas matplotlib)
"""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import FancyBboxPatch

BIRU, JINGGA, ABU, MERAH, HIJAU = "#0072B2", "#D55E00", "#6B6B6B", "#B2182B", "#00795C"
plt.rcParams.update({
    "font.size": 9, "axes.titlesize": 9, "axes.labelsize": 9, "xtick.labelsize": 8,
    "ytick.labelsize": 8, "legend.fontsize": 8, "legend.frameon": False,
    "axes.spines.top": False, "axes.spines.right": False, "axes.titlelocation": "left",
    "savefig.dpi": 300, "savefig.bbox": "tight",
})


def kotak(ax, x, y, w, h, teks, warna="#FFFFFF", tepi="#333333", ukuran=8):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.2",
                                fc=warna, ec=tepi, lw=1))
    ax.text(x + w / 2, y + h / 2, teks, ha="center", va="center", fontsize=ukuran)


def panah(ax, a, b, warna="#333333", gaya="-"):
    ax.annotate("", xy=b, xytext=a,
                arrowprops=dict(arrowstyle="-|>", color=warna, lw=1, ls=gaya, shrinkA=0, shrinkB=0))


def kanvas(lebar, tinggi, ymax=100):
    fig, ax = plt.subplots(figsize=(lebar, tinggi))
    ax.set_xlim(0, 100)
    ax.set_ylim(0, ymax)
    ax.axis("off")
    return fig, ax


# Shows: Skema sistem OpenCEM: dua subsistem PV-baterai-inverter dengan beban berbeda, satu jaringan PLN, data dibaca lewat Modbus.
# Methods:
# 1. Digambar ulang dari uraian sistem pada paper dan README OpenCEM.
# 2. Bukan data pengukuran; hanya susunan komponen dan arah aliran.
def gambar_sistem():
    fig, ax = kanvas(7.0, 3.6)
    for y, n, beban in [(66, 1, "Beban 1\nserver riset (GPU/CPU)"), (20, 2, "Beban 2\nAC (HVAC)")]:
        kotak(ax, 2, y, 20, 18, f"Panel surya\nArray {n}", "#FFF2CC")
        kotak(ax, 36, y, 26, 18, f"Inverter hybrid {n}\n+ baterai lithium", "#DCEBF7")
        kotak(ax, 76, y, 23, 18, beban, "#E2F0D9")
        panah(ax, (22, y + 9), (36, y + 9))
        panah(ax, (62, y + 9), (76, y + 9))
    kotak(ax, 39, 44.5, 20, 12, "Jaringan listrik\n(grid)", "#EEEEEE")
    panah(ax, (49, 56.5), (49, 66))
    panah(ax, (49, 44.5), (49, 38))
    kotak(ax, 24, 1, 52, 11, "Komputer pencatat data + catatan konteks", "#FFFFFF")
    for y in (66, 20):
        ax.plot([36, 33], [y + 3, y + 3], color=BIRU, ls="--", lw=1)
    ax.plot([33, 33], [69, 12], color=BIRU, ls="--", lw=1)
    panah(ax, (33, 16), (33, 12), BIRU, "--")
    ax.text(32, 50, "data\nModbus", color=BIRU, fontsize=8, ha="right", va="center")
    ax.text(1, 93, "garis utuh: aliran listrik    garis putus: aliran data", color=ABU, fontsize=8)
    return fig


# Shows: Tahapan penelitian: diagram alir delapan langkah dari data mentah sampai uji statistik as-is lawan bot C.
# Methods:
# 1. Disusun dari bab metodologi.
# 2. Bukan data pengukuran.
def gambar_tahapan():
    fig, ax = kanvas(7.0, 3.4)
    langkah = ["1. Data OpenCEM\nsensor + konteks", "2. Praproses dan\nkualitas data",
               "3. Abstraksi event\n(event log)", "4. Process discovery\nInductive, Heuristic",
               "5. Conformance\nvs SOP PV-first", "6. Analisis konteks,\naturan, klaster, drift",
               "7. Bot C: ramalan\n+ optimasi LP", "8. Simulasi dan uji\nas-is lawan bot C"]
    for i, t in enumerate(langkah):
        baris, kol = divmod(i, 4)
        kol = kol if baris == 0 else 3 - kol
        x, y = 1 + kol * 25.5, 62 - baris * 46
        kotak(ax, x, y, 21.5, 28, t, "#DCEBF7" if i < 3 else "#FFF2CC" if i < 6 else "#E2F0D9")
        if i in (0, 1, 2):
            panah(ax, (x + 21.5, y + 14), (x + 25.5, y + 14))
        if i == 3:
            panah(ax, (x + 10.7, y), (x + 10.7, y - 18))
        if i in (4, 5, 6):
            panah(ax, (x, y + 14), (x - 4, y + 14))
    return fig


# Shows: Model normatif SOP PV-first: fase malam, impor grid opsional hanya setelah SOC Low, fase PV, lalu malam lagi.
# Methods:
# 1. Disederhanakan dari process tree SOP keluaran pipeline (sop_pv_first_tree).
# 2. Blok berulang ditulis sebagai satu kotak bertanda "berulang".
def gambar_sop():
    fig, ax = kanvas(7.0, 2.8)
    blok = [(0.5, "Malam awal\nIdle / Discharge\n(berulang)", "#EEEEEE"),
            (20.5, "Impor grid\n(boleh dilewati)\nSOC Low\n> Import Start\n> aktivitas baterai\n> Import End", "#FBE3D6"),
            (40.5, "Siang\nPV Start\n> Charge (PV), Full,\nIdle, Discharge\n(PV Peak opsional)\n> PV Stop", "#FFF2CC"),
            (60.5, "Sesudah PV\nIdle / Discharge\n(berulang)", "#EEEEEE"),
            (80.5, "Impor grid\n(boleh dilewati)\nSOC Low\n> Import Start\n> aktivitas baterai\n> Import End", "#FBE3D6")]
    for i, (x, t, w) in enumerate(blok):
        kotak(ax, x, 20, 18.5, 66, t, w, ukuran=7.5)
        if i < 4:
            panah(ax, (x + 18.5, 53), (x + 20, 53))
    ax.text(0.5, 6, "Aturan inti: listrik grid baru boleh diambil setelah baterai tercatat rendah (SOC Low).",
            fontsize=8, color=MERAH)
    return fig


# Shows: Satu hari INV1, 24 Desember 2025: titik event per aktivitas terhadap jam, pita impor grid, dan SOC tiap event.
# Methods:
# 1. Semua event sensor INV1 tanggal tersebut dari event_log.csv.
# 2. Pita jingga: dari Grid Import Start sampai Grid Import End berikutnya.
# 3. SOC hanya diketahui pada saat event; garis penghubung hanya panduan mata.
def gambar_contoh_hari(out, kasus="INV1_2025-12-24"):
    el = pd.read_csv(out / "event_log.csv", low_memory=False)
    d = el[(el["case:concept:name"] == kasus) & (el["source"] == "sensor")].copy()
    d["t"] = pd.to_datetime(d["time:timestamp"], format="ISO8601").dt.tz_localize(None)
    urut = ["Grid Import Start", "Grid Import End", "SOC Low", "Battery Charge (Grid)", "Battery Charge (PV)",
            "Battery Discharge", "Battery Idle", "Battery Full", "PV Start", "PV Peak", "PV Stop"]
    fig, (a, b) = plt.subplots(2, 1, figsize=(7.0, 4.6), sharex=True, gridspec_kw={"height_ratios": [2.6, 1]},
                               layout="constrained")
    mulai, pita = None, []
    for _, r in d.sort_values("t", kind="stable").iterrows():
        if r["concept:name"] == "Grid Import Start":
            mulai = r.t
        elif r["concept:name"] == "Grid Import End" and mulai is not None:
            pita.append((mulai, r.t))
            mulai = None
    for ax in (a, b):
        for s, e in pita:
            ax.axvspan(s, e, color=JINGGA, alpha=0.18, lw=0)
    for i, nama in enumerate(urut):
        x = d.loc[d["concept:name"] == nama, "t"]
        warna = JINGGA if "Grid" in nama else MERAH if nama == "SOC Low" else BIRU
        a.plot(x, [i] * len(x), "|", ms=10, mew=1.4, color=warna)
        if not len(x):
            a.text(d.t.min() + pd.Timedelta(hours=9), i, "tidak pernah tercatat", color=MERAH, va="center", fontsize=8)
    a.set_yticks(range(len(urut)), urut)
    a.invert_yaxis()
    a.set_title(f"{len(pita)} episode impor grid (pita jingga)")
    s = d.sort_values("t", kind="stable")
    b.plot(s.t, s.soc, ".-", color=HIJAU, lw=0.8, ms=4)
    b.set_ylabel("SOC (%)")
    b.set_ylim(min(s.soc.min() - 5, 80), 102)
    b.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    b.set_xlabel("jam (waktu setempat)")
    return fig


# Shows: Daya satu hari: garis daya PV, beban, dan grid (W) serta SOC baterai (%) terhadap jam, satu inverter.
# Methods:
# 1. Data mentah data/measurements: PV = pv1power, beban = outsumw, grid = linepowerw_a, SOC = battsoc.
# 2. Waktu diubah ke Asia/Shanghai, lalu dirata-rata per menit.
# 3. Menit tanpa data dibiarkan kosong, tidak diisi.
def gambar_daya(data, tanggal="2025-12-24", inverter=1):
    awal = pd.Timestamp(tanggal, tz="Asia/Shanghai")
    akhir = awal + pd.Timedelta(days=1)
    kolom = ["read_ts", "inverter", "pv1power", "outsumw", "linepowerw_a", "battsoc"]
    potongan = []
    for f in sorted((data / "measurements").glob("*.csv")):
        d = pd.read_csv(f, usecols=kolom)
        d = d[(d.inverter == inverter) & (d.read_ts >= awal.timestamp()) & (d.read_ts < akhir.timestamp())]
        if len(d):
            potongan.append(d)
    if not potongan:
        raise SystemExit(f"Tidak ada data INV{inverter} pada {tanggal} di {data}/measurements")
    d = pd.concat(potongan)
    d.index = pd.to_datetime(d.read_ts, unit="s", utc=True).dt.tz_convert("Asia/Shanghai").dt.tz_localize(None)
    jam = pd.date_range(awal.tz_localize(None), periods=1440, freq="min")
    m = d[kolom[2:]].resample("1min").mean().reindex(jam)
    fig, axs = plt.subplots(4, 1, figsize=(7.0, 6.0), sharex=True, layout="constrained")
    for ax, kol, judul, warna in zip(axs, kolom[2:], ["Daya PV (W)", "Daya beban (W)", "Daya dari grid (W)", "SOC baterai (%)"],
                                     [BIRU, "black", JINGGA, HIJAU]):
        ax.plot(m.index, m[kol], color=warna, lw=0.9)
        ax.set_title(judul)
    atas = 1.05 * max(m[["pv1power", "outsumw", "linepowerw_a"]].max().max(), 1)
    for ax in axs[:3]:
        ax.set_ylim(-0.03 * atas, atas)
    axs[3].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    axs[3].set_xlabel(f"jam, {tanggal} (INV{inverter})")
    return fig


# Shows: Profil harian: median (garis) dan rentang kuartil (pita) daya PV, beban, grid (W) dan SOC (%) per jam, INV1 dan INV2, atas semua hari yang dianalisis.
# Methods:
# 1. Hari yang dipakai: case berstatus included di output/cases.csv.
# 2. Data mentah data/measurements dirata-rata per 15 menit untuk tiap hari (waktu Asia/Shanghai).
# 3. Untuk tiap slot waktu diambil median dan kuartil 25-75% antarhari; data kosong tidak diisi.
def gambar_profil(data, out):
    kasus = pd.read_csv(out / "cases.csv")
    kasus = kasus[kasus["included"].astype(str) == "True"]
    kolom = ["pv1power", "outsumw", "linepowerw_a", "battsoc"]
    potongan = []
    for f in sorted((data / "measurements").glob("*.csv")):
        d = pd.read_csv(f, usecols=["read_ts", "inverter"] + kolom)
        t = pd.to_datetime(d.read_ts, unit="s", utc=True).dt.tz_convert("Asia/Shanghai").dt.tz_localize(None)
        d["tanggal"], d["slot"] = t.dt.strftime("%Y-%m-%d"), t.dt.hour + (t.dt.minute // 15) / 4
        potongan.append(d.groupby(["inverter", "tanggal", "slot"])[kolom].mean())
    m = pd.concat(potongan).groupby(level=[0, 1, 2]).mean()
    pakai = pd.MultiIndex.from_arrays([kasus.inverter, kasus.op_date.astype(str).str[:10]])
    m = m[m.index.droplevel("slot").isin(pakai)]
    if m.empty:
        raise SystemExit("Data mentah tidak mencakup hari yang dianalisis")
    fig, axs = plt.subplots(4, 2, figsize=(7.0, 6.4), sharex=True, sharey="row", layout="constrained")
    for j, inv in enumerate([1, 2]):
        if inv not in m.index.get_level_values("inverter"):
            continue
        g = m.xs(inv, level="inverter")
        n = g.index.get_level_values("tanggal").nunique()
        q = g.groupby(level="slot").quantile([0.25, 0.5, 0.75]).unstack()
        for i, (kol, judul, warna) in enumerate(zip(kolom, ["Daya PV (W)", "Daya beban (W)", "Daya dari grid (W)", "SOC baterai (%)"],
                                                    [BIRU, "black", JINGGA, HIJAU])):
            ax = axs[i, j]
            ax.fill_between(q.index, q[(kol, 0.25)], q[(kol, 0.75)], color=warna, alpha=0.2, lw=0)
            ax.plot(q.index, q[(kol, 0.5)], color=warna, lw=1.1)
            ax.set_title(f"INV{inv} (n = {n} hari): {judul}" if i == 0 else judul)
        axs[3, j].set_xlabel("jam (waktu setempat)")
        axs[3, j].set_xticks(range(0, 25, 6))
    return fig


def kasus_terpakai(out):
    c = pd.read_csv(out / "cases.csv")
    el = pd.read_csv(out / "event_log.csv", low_memory=False)
    return el[el["case:concept:name"].isin(c.loc[c["included"], "case:concept:name"])]


# Shows: Jumlah event per aktivitas untuk INV1 dan INV2, batang mendatar, 309 kasus terpakai.
# Methods:
# 1. Hanya kasus dengan included = True pada cases.csv.
# 2. Event dihitung per nama aktivitas dan inverter.
def gambar_aktivitas(out):
    t = kasus_terpakai(out).groupby(["concept:name", "inverter"]).size().unstack(fill_value=0)
    t = t.loc[t.sum(axis=1).sort_values().index]
    fig, ax = plt.subplots(figsize=(7.0, 4.6), layout="constrained")
    y = range(len(t))
    ax.barh([i + 0.2 for i in y], t[1], 0.4, color=BIRU, label="INV1")
    ax.barh([i - 0.2 for i in y], t[2], 0.4, color=JINGGA, hatch="///", label="INV2")
    ax.set_yticks(list(y), t.index)
    ax.set_xlabel("jumlah event")
    ax.legend(loc="lower right")
    return fig


# Shows: Mutu empat model proses: tabel warna berisi fitness, precision, generalization, simplicity.
# Methods:
# 1. Nilai dibaca dari pm4py/model_quality.csv.
# 2. Fitness yang ditampilkan adalah fitness alignment.
def gambar_mutu(out):
    q = pd.read_csv(out / "pm4py/model_quality.csv")
    kol = ["fitness_align", "precision_tbr", "generalization", "simplicity"]
    nama = [m.replace("rule |", "Rule,").replace("kmeans |", "K-means,").replace(" (noise=0.2)", "").replace(" (dep=0.9)", "")
            for m in q["model"]]
    v = q[kol].values
    fig, ax = plt.subplots(figsize=(7.0, 2.6), layout="constrained")
    im = ax.imshow(v, cmap="Blues", vmin=0, vmax=1, aspect="auto")
    for i in range(v.shape[0]):
        for j in range(v.shape[1]):
            ax.text(j, i, f"{v[i, j]:.2f}", ha="center", va="center", color="white" if v[i, j] > 0.6 else "black")
    ax.set_xticks(range(4), ["Fitness\n(alignment)", "Precision\n(token replay)", "Generalization", "Simplicity"])
    ax.set_yticks(range(len(nama)), nama)
    ax.tick_params(length=0)
    fig.colorbar(im, ax=ax, label="nilai (0 sampai 1)")
    return fig


# Shows: Penyimpangan dari SOP per aktivitas: log move (terjadi tapi tak diizinkan) dan model move (wajib tapi tak terjadi), INV1 dan INV2.
# Methods:
# 1. Nilai dari pm4py/conformance_deviations_sop_pv_first.csv.
# 2. Hanya sepuluh pasangan aktivitas dan jenis terbanyak yang ditampilkan.
def gambar_penyimpangan(out):
    d = pd.read_csv(out / "pm4py/conformance_deviations_sop_pv_first.csv")
    d["label"] = d.activity + " (" + d["type"] + ")"
    t = d.pivot_table(index="label", columns="inverter", values="count", aggfunc="sum", fill_value=0)
    t = t.loc[t.sum(axis=1).sort_values().index].tail(10)
    fig, ax = plt.subplots(figsize=(7.0, 3.6), layout="constrained")
    y = range(len(t))
    ax.barh([i + 0.2 for i in y], t[1], 0.4, color=BIRU, label="INV1")
    ax.barh([i - 0.2 for i in y], t[2], 0.4, color=JINGGA, hatch="///", label="INV2")
    ax.set_yticks(list(y), t.index)
    ax.set_xlabel("jumlah langkah menyimpang")
    ax.legend(loc="lower right")
    return fig


# Shows: Persentase kasus yang melanggar aturan R1 sampai R5, INV1 dan INV2.
# Methods:
# 1. Nilai dari analysis/rule_deviations_pct_cases_by_inverter.csv.
# 2. Satu kasus dihitung melanggar bila aturan itu dilanggar minimal sekali pada hari tersebut.
def gambar_aturan(out):
    d = pd.read_csv(out / "analysis/rule_deviations_pct_cases_by_inverter.csv").set_index("inverter").T
    label = ["R1: isi dari grid saat PV ada", "R2: impor grid, SOC tidak rendah", "R3: SOC di bawah minimum",
             "R4: discharge saat PV surplus", "R5: impor grid saat PV surplus"]
    fig, ax = plt.subplots(figsize=(7.0, 3.0), layout="constrained")
    y = range(len(d))
    for off, inv, w, h in [(-0.2, 1, BIRU, None), (0.2, 2, JINGGA, "///")]:
        ax.barh([i + off for i in y], d[inv], 0.4, color=w, hatch=h, label=f"INV{inv}")
        for i, v in zip(y, d[inv]):
            ax.text(v + 1, i + off, f"{v:.1f}", va="center", fontsize=7)
    ax.set_yticks(list(y), label)
    ax.invert_yaxis()
    ax.set_xlim(0, 112)
    ax.set_xlabel("% hari yang melanggar")
    ax.legend(loc="center right")
    return fig


# Shows: Rata-rata fitness terhadap SOP per bulan, Oktober 2025 sampai April 2026, garis INV1 dan INV2.
# Methods:
# 1. Nilai dari analysis/drift_fitness_by_month.csv (SOP PV-first).
# 2. Angka kecil di tiap titik adalah jumlah hari pada bulan itu.
def gambar_bulanan(out):
    d = pd.read_csv(out / "analysis/drift_fitness_by_month.csv")
    d = d[d.sop == "sop_pv_first"]
    fig, ax = plt.subplots(figsize=(7.0, 3.0), layout="constrained")
    for inv, w, m, _ in [(1, BIRU, "o", 0), (2, JINGGA, "s", 0)]:
        s = d[d.inverter == inv]
        ax.plot(s.month, s["mean"], marker=m, color=w, label=f"INV{inv}")
        lain = d[d.inverter != inv].set_index("month")["mean"]
        for x, y, n in zip(s.month, s["mean"], s["count"]):
            atas = y > lain.get(x, 0)
            ax.annotate(f"n={n}", (x, y), xytext=(0, 9 if atas else -15), textcoords="offset points", ha="center", fontsize=7, color=w)
    ax.set_ylim(0.2, 0.95)
    ax.set_ylabel("rata-rata fitness")
    ax.legend(loc="lower right")
    return fig


# Shows: As-is lawan bot C per hari: (a) fitness tiap hari dengan median, (b sampai d) rata-rata harian impor grid dan pengisian dari grid.
# Methods:
# 1. Fitness per hari dari simulation/fitness_paired_per_case.csv; tiap titik satu hari, garis hitam median.
# 2. Rata-rata energi dan episode dari simulation/comparison_asis_vs_C.csv.
# 3. Bot C hanya disimulasikan, tidak dijalankan pada perangkat.
def gambar_bot(out):
    p = pd.read_csv(out / "simulation/fitness_paired_per_case.csv")
    c = pd.read_csv(out / "simulation/comparison_asis_vs_C.csv", dtype={"inverter": str})
    fig, axs = plt.subplots(2, 2, figsize=(7.0, 5.0), layout="constrained")
    a = axs[0, 0]
    pos = 0
    ticks = []
    for inv in (1, 2):
        s = p[p.inverter == inv]
        for kol, w, nm in [("fitness_asis", ABU, "as-is"), ("fitness_C", BIRU, "bot C")]:
            v = s[kol].dropna()
            geser = [(((i * 0.618) % 1) - 0.5) * 0.5 for i in range(len(v))]
            a.scatter([pos + g for g in geser], v, s=6, color=w, alpha=0.6, lw=0)
            a.hlines(v.median(), pos - 0.35, pos + 0.35, color="black", lw=2)
            ticks.append(f"INV{inv}\n{nm}")
            pos += 1
    a.set_xticks(range(4), ticks)
    a.set_ylabel("fitness per hari")
    a.set_title("a. Kepatuhan terhadap SOP")
    for ax, kol, judul, sat in [(axs[0, 1], "grid_import_episodes_per_day", "b. Episode impor grid", "kali per hari"),
                                (axs[1, 0], "grid_import_kwh_per_day", "c. Energi impor grid", "kWh per hari"),
                                (axs[1, 1], "grid_charge_kwh_per_day", "d. Isi baterai dari grid", "kWh per hari")]:
        for off, nm, w, h in [(-0.2, "as-is", ABU, None), (0.2, "bot C", BIRU, "///")]:
            v = [float(c[(c.inverter == i) & (c["log"] == nm)][kol].iloc[0]) for i in ("1", "2")]
            bars = ax.bar([off, 1 + off], v, 0.4, color=w, hatch=h, label=nm)
            ax.bar_label(bars, fmt="%.1f", fontsize=7)
        ax.set_xticks([0, 1], ["INV1", "INV2"])
        ax.set_title(judul)
        ax.set_ylabel(sat)
        ax.margins(y=0.15)
    fig.legend(*axs[0, 1].get_legend_handles_labels(), loc="outside lower center", ncols=2)
    return fig


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", default="output", help="folder keluaran run_pipeline.py")
    ap.add_argument("--ke", default="gambar", help="folder tujuan gambar")
    ap.add_argument("--data", help="folder data mentah OpenCEM (berisi measurements/) untuk grafik daya")
    ap.add_argument("--tanggal", default="2025-12-24")
    ap.add_argument("--inverter", type=int, default=1)
    a = ap.parse_args()
    out, ke = Path(a.output), Path(a.ke)
    ke.mkdir(parents=True, exist_ok=True)
    for nama, fig in semua(out):
        fig.savefig(ke / f"{nama}.png")
        plt.close(fig)
        print(ke / f"{nama}.png")
    if a.data:
        p = ke / f"12_daya_INV{a.inverter}_{a.tanggal}.png"
        gambar_daya(Path(a.data), a.tanggal, a.inverter).savefig(p)
        print(p)
        p = ke / "13_profil_harian.png"
        gambar_profil(Path(a.data), out).savefig(p)
        print(p)


def semua(out):
    yield "01_sistem", gambar_sistem()
    yield "02_tahapan", gambar_tahapan()
    yield "03_sop", gambar_sop()
    yield "04_aktivitas", gambar_aktivitas(out)
    yield "05_contoh_hari", gambar_contoh_hari(out)
    yield "06_mutu_model", gambar_mutu(out)
    yield "07_penyimpangan", gambar_penyimpangan(out)
    yield "08_aturan", gambar_aturan(out)
    yield "09_fitness_bulanan", gambar_bulanan(out)
    yield "10_asis_vs_botC", gambar_bot(out)


if __name__ == "__main__":
    main()