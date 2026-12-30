# Ringkasan pipeline process mining + RPA
Konfigurasi: `config.yaml`  
Periode: 2025-11-17 s/d 2025-12-31

## Kualitas model discovery

_(belum ada: model_quality.csv)_

## Conformance terhadap SOP PV-first (as-is)

| sop          | inverter   |   n_cases |   n_aligned |   mean_fitness |   pct_perfect_fit |   mean_log_moves |   mean_model_moves |
|:-------------|:-----------|----------:|------------:|---------------:|------------------:|-----------------:|-------------------:|
| sop_pv_first | 1          |        10 |          10 |          0.811 |                 0 |              5.4 |                2   |
| sop_pv_first | 2          |        10 |          10 |          0.847 |                 0 |              4.7 |                1.9 |
| sop_pv_first | all        |        20 |          20 |          0.84  |               nan |            nan   |              nan   |

## Pelanggaran aturan R1-R5

| rule                           | description                              |   minutes |   pct_of_minutes |   cases_with_violation |   pct_cases |
|:-------------------------------|:-----------------------------------------|----------:|-----------------:|-----------------------:|------------:|
| R1_grid_charge_while_pv        | Baterai diisi dari grid saat PV tersedia |        16 |             0.01 |                      1 |         1.2 |
| R2_grid_import_soc_not_low     | Impor grid saat SOC tidak rendah         |     67279 |            58.41 |                     80 |       100   |
| R3_soc_below_min               | SOC di bawah batas bawah                 |         0 |             0    |                      0 |         0   |
| R4_discharge_with_pv_surplus   | Discharge saat PV surplus                |      1920 |             1.67 |                     39 |        48.8 |
| R5_grid_import_with_pv_surplus | Impor grid saat PV surplus               |         1 |             0    |                      0 |         0   |

## Pelanggaran per inverter (% case)

|   inverter |   R1_grid_charge_while_pv |   R2_grid_import_soc_not_low |   R3_soc_below_min |   R4_discharge_with_pv_surplus |   R5_grid_import_with_pv_surplus |
|-----------:|--------------------------:|-----------------------------:|-------------------:|-------------------------------:|---------------------------------:|
|          1 |                       2.5 |                          100 |                  0 |                           25   |                                0 |
|          2 |                       0   |                          100 |                  0 |                           72.5 |                                0 |

## Drift fitness per periode

| sop          |   inverter | from       | to         |   n |   mean_fitness |
|:-------------|-----------:|:-----------|:-----------|----:|---------------:|
| sop_pv_first |          1 | 2025-08-30 | 2100-01-01 |  10 |          0.811 |
| sop_pv_first |          2 | 1900-01-01 | 2026-01-01 |  10 |          0.847 |

## Evaluasi RPA: as-is vs bot C (SOP PV-first)

| inverter   | log   |   n_days |   mean_fitness |   median_fitness |   pct_perfect_fit |   grid_import_episodes_per_day |   lm_grid_import_start_per_day |   mm_soc_low_per_day |   cost_per_day |   grid_import_kwh_per_day |   grid_import_min_per_day |   grid_charge_kwh_per_day |   min_soc |   R1_pct_cases |   R2_pct_cases |   R3_pct_cases |   R4_pct_cases |   R5_pct_cases |   load_fc_mae_w |   load_fc_rmse_w |   n_plans |   n_fallback |
|:-----------|:------|---------:|---------------:|-----------------:|------------------:|-------------------------------:|-------------------------------:|---------------------:|---------------:|--------------------------:|--------------------------:|--------------------------:|----------:|---------------:|---------------:|---------------:|---------------:|---------------:|----------------:|-----------------:|----------:|-------------:|
| 1          | as-is |       30 |          0.816 |            0.823 |                 0 |                           4.13 |                           2.13 |                 2    |          4.174 |                     7.355 |                     857   |                     1.154 |      87   |            0   |            100 |              0 |           30   |              0 |           nan   |            nan   |       nan |          nan |
| 1          | bot C |       30 |          0.828 |            0.828 |                 0 |                           1    |                           0.67 |                 0.33 |          1.004 |                     4.055 |                     477.5 |                     2.175 |      57.2 |            0   |            100 |              0 |            0   |              0 |            16.5 |             23.7 |        31 |            0 |
| 2          | as-is |       30 |          0.756 |            0.814 |                 0 |                           4.07 |                           2.2  |                 1.87 |          7.729 |                    14.375 |                     831.3 |                     2.727 |      35   |            0   |            100 |              0 |           73.3 |              0 |           nan   |            nan   |       nan |          nan |
| 2          | bot C |       30 |          0.879 |            0.91  |                 0 |                           1.47 |                           0.67 |                 0.5  |          2.493 |                     9.122 |                     444.3 |                     4.638 |      19.8 |            3.3 |            100 |              0 |           40   |              0 |           311.6 |            400.1 |        31 |            0 |
| all        | as-is |       60 |          0.786 |            0.82  |                 0 |                           4.1  |                           2.17 |                 1.93 |          5.952 |                    10.865 |                     844.1 |                     1.94  |      35   |            0   |            100 |              0 |           51.7 |              0 |           nan   |            nan   |       nan |          nan |
| all        | bot C |       60 |          0.853 |            0.857 |                 0 |                           1.23 |                           0.67 |                 0.42 |          1.748 |                     6.589 |                     460.9 |                     3.406 |      19.8 |            1.7 |            100 |              0 |           20   |              0 |           nan   |            nan   |       nan |          nan |

## Uji Wilcoxon berpasangan: fitness PV-first as-is vs C

| inverter   |   n_days |   median_fitness_asis |   median_fitness_C |   mean_fitness_asis |   mean_fitness_C |   median_diff_C_minus_asis |   n_C_higher |   n_equal |   n_C_lower |   W |   p_two_sided |   p_C_greater |   rank_biserial_r |
|:-----------|---------:|----------------------:|-------------------:|--------------------:|-----------------:|---------------------------:|-------------:|----------:|------------:|----:|--------------:|--------------:|------------------:|
| 1          |       30 |                 0.823 |              0.828 |               0.816 |            0.828 |                      0.009 |           17 |         0 |          13 | 177 |   0.262122    |   0.131061    |             0.239 |
| 2          |       30 |                 0.814 |              0.91  |               0.756 |            0.879 |                      0.095 |           29 |         0 |           1 |   6 |   3.17787e-06 |   1.58894e-06 |             0.974 |
| all        |       60 |                 0.82  |              0.857 |               0.786 |            0.853 |                      0.057 |           46 |         0 |          14 | 255 |   1.18164e-06 |   5.90822e-07 |             0.721 |

## Performa per kelompok

```
== inverter
          grid_import_min  grid_import_episodes  pv_start_to_full_min  high_load_min  reached_full
inverter                                                                                          
1                   855.4                   4.1                   0.0            0.0           1.0
2                   826.6                   4.0                   5.3          863.7           1.0

== inverter_x_weekend
                     grid_import_min  grid_import_episodes  pv_start_to_full_min  high_load_min  reached_full
inverter is_weekend                                                                                          
1        False                 852.4                   4.1                   0.0            0.0           1.0
         True                  862.2                   4.2                   0.0            0.0           1.0
2        False                 825.6                   4.0                   7.8          874.8           1.0
         True                  829.0                   4.2                   0.0          837.9           1.0

== inverter_x_heavy_compute
                grid_import_min  grid_import_episodes  pv_start_to_full_min  high_load_min  reached_full
inverter heavy                                                                                          
1        False            866.2                   4.3                   0.0            0.0           1.0
         True             851.3                   4.1                   0.0            0.0           1.0
2        False            826.6                   4.0                   5.3          863.7           1.0

```
