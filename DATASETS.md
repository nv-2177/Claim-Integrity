# Datasets

The real CMS files this project has read, how to get them, how to lay them out, and how to rerun everything.
**No CMS file, row or code is in this repository.** The files stay in a folder outside it (`NCCI_DATA_DIR`).
Name, size and SHA-256 below come from `datasets_manifest.py`, which reads each file in blocks to hash it and never prints a row.
Row counts come from DATA.md ("What the real PTP files showed"). Everything the repository tests and benchmarks by default uses made-up codes instead (`ingest.py --sample`).

## Download pages

Downloading needs the AMA licence to be accepted; the team does that.

| Data | Page |
|---|---|
| NCCI PTP and MUE tables (both are linked from this page) | https://www.cms.gov/medicare/coding-billing/national-correct-coding-initiative-ncci-edits |
| DE-SynPUF claims | https://www.cms.gov/data-research/statistics-trends-and-reports/medicare-claims-synthetic-public-use-files/cms-2008-2010-data-entrepreneurs-synthetic-public-use-file-de-synpuf |

## Row counts (from DATA.md)

| Release | Parts | Data rows stored | Refused rows |
|---|---|---|---|
| 2027Q1 PTP PRA | 4 | 2,641,856 | 0 |
| 2027Q1 PTP OPH | 4 | 1,871,935 | 0 |
| 2026Q4 PTP PRA | 4 | 2,637,645 | 0 |
| 2027Q1 MUE PRA | 1 | 15,275 | 0 |
| 2027Q1 MUE OPH | 1 | 15,225 | 0 |
| 2027Q1 MUE DME | 1 | 3,154 | 0 |

The 2026Q4 PTP OPH parts below were held but are not a release: part 1 is missing, so nothing was ingested from them. The two DE-SynPUF carrier files are reshaped by `claims.py`; 1,000,000 lines of them were used (DATA.md, real-data run).

## Files used

Size is in bytes. Identical copies of a file (a folder ending in " 2", a staged copy) are listed once.

<!-- manifest:start -->
| File | Quarter or sample | Bytes | SHA-256 | Use |
|---|---|---:|---|---|
| ccioph-v323r0-f2.txt | 2026Q4 PTP OPH part 2 | 33,733,000 | 814f8697dede4eb220d4663ce9e46f02d587b0ccb90c05d90be7d6d7da94d8f4 | read; 1 identical copy not listed |
| ccioph-v323r0-f3.txt | 2026Q4 PTP OPH part 3 | 33,825,736 | 01172788e0c38b2a72e253c6a388aba11d7093e3d4d4037e9c84c8491db6de59 | read; 1 identical copy not listed |
| ccioph-v323r0-f4.txt | 2026Q4 PTP OPH part 4 | 31,902,042 | 05013b5c49bfe82776566f5aa93b220bb10433a3cdafc38d0d85b96dc20d8bf2 | read; 1 identical copy not listed |
| ccipra-v323r0-f1.TXT | 2026Q4 PTP PRA part 1 | 50,946,387 | 7793c0b6686c1e2285b160befa1dd189d5896ac8f25a67f53d75a88c6cf77a7d | read; 3 identical copies not listed |
| ccipra-v323r0-f2.TXT | 2026Q4 PTP PRA part 2 | 48,713,444 | 6d71d935ad87a762ae02e85912964d4c7e3d333fc326bad05a07d188500c1188 | read; 2 identical copies not listed |
| ccipra-v323r0-f3.txt | 2026Q4 PTP PRA part 3 | 48,669,921 | 34a66d80a16dd1be512b37146a732b4ca4770e230f81469cc2e40b07e12613bf | read; 2 identical copies not listed |
| ccipra-v323r0-f4.txt | 2026Q4 PTP PRA part 4 | 44,366,462 | c895e787d3e1f896fd0ccd16b6b91ea61309e40c7dce1892201162eefa43557b | read; 2 identical copies not listed |
| MCR_MUE_DMESupplierServices_Eff_01-01-2027.csv | 2027Q1 MUE DME | 197,932 | d5d1080a8996f09f10aa48d756bb873fdf5f013019c0492b9170a412c8ea212a | read |
| MCR_MUE_OutpatientHospitalServices_Eff_01-01-2027_R1.csv | 2027Q1 MUE OPH | 953,268 | a9ae4e3c33c410908a5c25bc40a1d9c38331d5a4ccacbb4034fc327e072cf88e | read |
| MCR_MUE_PractitionerServices_Eff_01-01-2027_R1.csv | 2027Q1 MUE PRA | 944,990 | b574034102a6fe58861c105c32bb6a531c1a3c9f0ec8e229f0be5514a44932bd | read |
| ccioph-v330r0-f1.txt | 2027Q1 PTP OPH part 1 | 35,798,881 | b6779ec25bd22df657f8bd988782e8bfb3763587b9e46cae5dc47ff03b8d1006 | read; 2 identical copies not listed |
| ccioph-v330r0-f2.txt | 2027Q1 PTP OPH part 2 | 33,736,324 | a9319a1ac3702fc78bc4694c22d71951bec29c39e7c6344f328220a43a8b7fec | read; 2 identical copies not listed |
| ccioph-v330r0-f3.txt | 2027Q1 PTP OPH part 3 | 33,828,942 | 4015d1034d9b5f3f204f85f3d75d7b47bd3677987c82f1ecef38d7aeb2b65cc2 | read; 2 identical copies not listed |
| ccioph-v330r0-f4.txt | 2027Q1 PTP OPH part 4 | 32,134,996 | 3c87f7ec9d30ff139e32d4d207eb656329f989bc5172477fc4a436a0129a40c7 | read; 2 identical copies not listed |
| ccipra-v330r0-f1.TXT | 2027Q1 PTP PRA part 1 | 50,976,303 | 3a8b2bbe460f4260260fb77147692957a2e01121bd82a0967fe2f8f867f9fca8 | read; 2 identical copies not listed |
| ccipra-v330r0-f2.TXT | 2027Q1 PTP PRA part 2 | 48,714,618 | 2c77289b70d765f86e3bd66c7ad80c600265265bcd4f96598e23f6d4be419cf9 | read; 2 identical copies not listed |
| ccipra-v330r0-f3.txt | 2027Q1 PTP PRA part 3 | 48,695,330 | 876a4208258679a2129f80a1507c82a9211f7407eeb9a0b896f1b7fa15095fb8 | read; 2 identical copies not listed |
| ccipra-v330r0-f4.txt | 2027Q1 PTP PRA part 4 | 44,679,670 | 8f5547cc158eedc2556450e3de5703b5dfbde0106eea72006a6d4255a42cdf6c | read; 2 identical copies not listed |
| DE1_0_2008_to_2010_Carrier_Claims_Sample_1A.csv | DE-SynPUF carrier sample 1A | 1,236,512,878 | bb4f7ffe7187741e049c6a0234410df309be9fe644ec63437070ca6f4d7132d3 | read |
| DE1_0_2008_to_2010_Carrier_Claims_Sample_1B.csv | DE-SynPUF carrier sample 1B | 1,236,509,358 | d1f704b61c97d866509947f707d42429910ecddce39a8b8f9fd1e06b09f5b1bd | read |
<!-- manifest:end -->

Held in the datasets folder but **not read**: the `.xlsx` twin of every PTP and MUE file, the DE-SynPUF prescription drug events file, and the OMOP version of DE-SynPUF.

## Missing

- **2026Q4 PTP OPH part 1** (`ccioph-v323r0-f1`). Parts 2 to 4 are held, so 2026Q4 has no outpatient PTP release.
- **2026Q4 MUE** (practitioner, outpatient and DME). None provided.
- **DE-SynPUF outpatient claims.** Not provided; the carrier files are the only claim stream, and the outpatient column layout is unverified.

Because of these, no claim dated in 2026Q4 can be decided from real tables, and every real run maps claim dates onto 2027Q1 alone. A two-quarter real run, a reload from one quarter to two, and set B cases that differ between 2026Q4 and 2027Q1 wait for these files.

## How to arrange the folders

```
<NCCI_DATA_DIR>/
  2027Q1/
    ptp_pra/   the four ccipra-*-f1..f4 text files
    ptp_oph/   the four ccioph-*-f1..f4 text files
    mue_pra/   MCR_MUE_PractitionerServices_*.csv
    mue_oph/   MCR_MUE_OutpatientHospitalServices_*.csv
    mue_dme/   MCR_MUE_DMESupplierServices_*.csv
  2026Q4/      the same names, for the files held
  manifest.json   optional: expected row count per release, for example "2027Q1/ptp_pra"
```

Copy files in; do not point the project at the original download folder. Put one copy of each file in its folder: a second copy would load its rows twice. The DE-SynPUF carrier files (`DE1_0_2008_to_2010_Carrier_Claims_Sample_1A.csv` and `..._1B.csv`) can sit anywhere; they are passed by path.

## Commands

```
export NCCI_DATA_DIR=~/precept-work/ncci                        # the folder above, outside the repository
python datasets_manifest.py <datasets folder> --write DATASETS.md  # refresh the table above (hashes only)
python ingest.py "$NCCI_DATA_DIR" --store ~/precept-work/store --activate   # refuses the whole release on one bad row; counts only
python build_real_cases.py                                      # set B from real rows, written to NCCI_DATA_DIR, counts only
python check.py                                                 # scores sets A, C and, if present, set B
python bench.py --work ~/precept-work/real/bench --out bench_real_results.json \
    --real-carrier <carrier 1A csv> --real-carrier <carrier 1B csv>
python bench.py --reload [--full-speed] --real-store ~/precept-work/store \
    --real-claims ~/precept-work/real/claims/claims-1000000.parquet --out reload_real_results.json
python -m coverage run -m pytest -q && python -m coverage report   # the full suite; it uses made-up data only
```

The measured results of the real run are in DATA.md ("Real-data run") and `bench_real_results.json`, `reload_real_results.json`, `reload_real_full_speed_results.json`.
