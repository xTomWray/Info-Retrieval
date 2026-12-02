# Datasets

This document covers where datasets come from, how to download and prepare them, and what licensing restrictions apply.

---

## Dataset Registry

<!-- Add a row for each dataset used in the project -->

| Dataset | Source | License | Size (approx.) | Download command |
|---|---|---|---|---|
| [Dataset A] | [Link to source] | [e.g. CC BY 4.0] | [e.g. 2 GB] | `python scripts/download.py --dataset dataset_a` |
| [Dataset B] | [Link to source] | [e.g. MIT] | [e.g. 500 MB] | `python scripts/download.py --dataset dataset_b` |

<!-- Replace placeholders above with your actual datasets -->

---

## Directory Structure

All data lives under `data/` in the repo root. **Do not commit data files** — `data/` is in `.gitignore`.

```
data/
├── raw/                     # Immutable source files — never modified after download
│   ├── dataset_a/
│   │   ├── train.csv
│   │   ├── val.csv
│   │   └── test.csv
│   └── dataset_b/
│       └── images/
│
└── processed/               # Derived artifacts (splits, features, tokenised sequences)
    ├── dataset_a/
    │   ├── train.pt
    │   └── val.pt
    └── dataset_b/
        └── features.npy
```

> **Rule:** `data/raw/` is read-only after download. All transformations produce new files in `data/processed/`.

---

## Download & Preparation

### Step 1 — Download raw data

```bash
python scripts/download.py --dataset all
# or a specific dataset:
python scripts/download.py --dataset dataset_a
```

<!-- If there is no download script yet, show the manual curl/wget command -->
<!-- curl -L <url> -o data/raw/dataset_a.zip && unzip data/raw/dataset_a.zip -d data/raw/dataset_a/ -->

### Step 2 — Verify integrity

```bash
python scripts/verify_checksums.py
```

Expected output:

```
data/raw/dataset_a/train.csv  OK  (sha256: d4e5f6...)
data/raw/dataset_b/images/    OK  (sha256: 7a8b9c...)
All checksums passed.
```

<!-- Replace with actual checksums once data is finalised -->

### Step 3 — Preprocess

```bash
python scripts/preprocess.py --dataset all
```

Output is written to `data/processed/`. This step is **idempotent** — re-running overwrites existing processed files.

---

## Adding a New Dataset

- [ ] Add raw data to `data/raw/<dataset_name>/`
- [ ] Add a download function to `scripts/download.py`
- [ ] Add a preprocessing step to `scripts/preprocess.py`
- [ ] Add SHA-256 checksums to `scripts/checksums.json`
- [ ] Add a `Dataset` class (or loader) in `src/<project>/data/`
- [ ] Add a Hydra config at `configs/data/<dataset_name>.yaml`
- [ ] Register the dataset in the table at the top of this file
- [ ] Note the license and confirm it permits your intended use (see Licensing Notes below)

---

## Data Versioning

This project uses **manual hash-checking** (see `scripts/checksums.json`) rather than a DVC remote.

If the project grows to require full data versioning (e.g. multiple versions of processed data, large binary files), consider:

```bash
pip install dvc
dvc init
dvc add data/raw/
```

DVC stores a `data/raw.dvc` pointer file that can be committed, while the actual data lives in a remote (S3, GCS, SSH, etc.).

---

## Licensing Notes

Before using any dataset in a paper or releasing results publicly, verify:

1. **License permits your use case** — academic research, commercial use, redistribution, and derivative works each have different requirements.
2. **Attribution is included** — cite the dataset paper and include the license text where required.
3. **No personal data** — confirm the dataset complies with GDPR / CCPA if it contains user-generated content.
4. **Download terms accepted** — some datasets (e.g. ImageNet, LLaMA) require signing a data use agreement before access is granted.

> When in doubt, ask your supervisor or check with your institution's research office before publishing results derived from a dataset whose license is unclear.
