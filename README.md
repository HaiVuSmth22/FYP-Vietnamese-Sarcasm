# Sarcasm and Irony Detection in Vietnamese Social Media Using Transformer-Based Models

Final Year Project — Data Science and Artificial Intelligence, British University Vietnam / University of Stirling.

This project studies whether models can distinguish sarcastic or ironic Vietnamese comments from sincere ones. Sarcasm and irony form one positive class. The v1 annotation dataset contains 2,500 public YouTube comments from 26 videos.

## Project status

| Stage | Status |
| --- | --- |
| Main and supplementary data collection | Complete |
| Main manual quality control (QC) | Complete |
| Supplementary QC | Complete |
| Annotation dataset and two blank workbooks | Prepared and verified |
| Independent annotation, agreement and adjudication | Pending |
| Pilot overlap verification | Deferred. Check before creating experimental splits. |
| Model training and evaluation | Pending |

## Independent annotation

Give each annotator a separate private copy of their workbook from `data/annotated/` and the same [v3 guidelines](annotation/annotation_guidelines_v3.md). See [START_HERE](docs/START_HERE.txt) for the selection and handoff notes. Keep the original archive and blank workbooks private and unchanged. The workbook adds a batch column to the layout described in section 6 of the guidelines.

1. Both annotators label all 2,500 comments independently. Filter column B to work through batches 1–10, each with 250 rows. Keep columns A–D and the row order intact. Column A holds the annotation ID used to pair decisions.
2. Follow the shared context procedure in v3 when using the video links in column D. Links were checked offline against the video IDs and manifest. Live availability is unverified.
3. Use the dropdowns in E and F for label and confidence. Record notes in G as required by v3. Check for missing or invalid entries before analysis.
4. Preserve both independent submissions before discussion. Report incomplete pairs separately. Calculate raw agreement and Cohen’s kappa on the three choices before adjudication.

| Workbook label | Binary modelling |
| --- | --- |
| `Sincere` | 0 — no clear sarcastic or ironic intent |
| `Sarcasm/Irony` | 1 — supported sarcastic or ironic meaning |
| `Uncertain` | Review ambiguity under v3 and exclude unresolved cases from binary training |

## Frozen dataset

The authoritative file is `data/final/main_dataset_2500.csv`. It contains the original text, comment ID, annotation ID (`ID`), batch, video ID, video link and topic. Read it with `pandas.read_csv("data/final/main_dataset_2500.csv", encoding="utf-8-sig", dtype=str, keep_default_na=False)`. Use the workbooks for annotation because Excel can interpret CSV text beginning with `=` as a formula.

| Topic | Comments |
| --- | ---: |
| Entertainment | 847 |
| Music | 731 |
| Lifestyle/technology | 697 |
| Sports | 225 |
| **Total** | **2,500** |

The snapshot combines 2,260 main comments, 90 reserves and 150 supplementary comments. The largest video contributes 118 comments against a cap of 120. The decision log accounts for all 2,893 candidates, including 31 unused approvals.

All 2,500 comment IDs and all 2,500 annotation IDs are unique. No rejected IDs appear in the snapshot. Duplicate checks collapse whitespace, apply Unicode NFKC and casefold for comparison only. The stored strings match the reviewed sources exactly, including Vietnamese characters and emoji.

Keep this snapshot unchanged. Record later exclusions separately. Pilot 1 double annotation and disagreement review informed the guidelines. Overlap between the final dataset and earlier pilots remains unverified.

## Repository structure

```text
FYP-Vietnamese-Sarcasm/
├── .env.example
├── .gitignore
├── README.md
├── requirements.txt
├── annotation/
│   └── annotation_guidelines_v3.md
├── data/
│   ├── video_manifest_main.csv
│   ├── raw/                 # Original local collection
│   ├── cleaned/             # QC235 and supplementary candidates, reports and earlier QC
│   ├── qc/                  # Reviewed workbooks and supplementary baseline
│   ├── final/
│   │   ├── main_dataset_2500.csv
│   │   ├── dataset_summary.json
│   │   ├── qc_decision_log.csv
│   │   └── unused_approved.csv
│   └── annotated/
│       ├── Annotator_1.xlsx
│       └── Annotator_2.xlsx
├── docs/
│   └── START_HERE.txt
├── notebooks/               # Historical notebooks 01–04
└── src/
    ├── annotation_qc.py
    ├── supplementary_collection.py
    └── rebuild.py
```

## Reproduce v1 offline

Use [src/rebuild.py](src/rebuild.py) for v1. [Notebook 03](notebooks/03_freeze_annotation_dataset.ipynb) predates supplementary collection. It fills removals from reserves alone and lacks the supplementary selection, shuffled annotation IDs and batches. The script supersedes it for this snapshot. Leave notebooks 01–04 and their historical input paths intact.

Activate `fyp-sarcasm` with Python 3.11 and `openpyxl`. The rebuild uses the saved reviews and requires no API access. The local filenames below correspond to the numbered copies in the package notes. Use `dataset_summary.json` for the five input hashes. The initial workbook hash in the collection report belongs to the blank supplementary review.

Run this PowerShell block from the repository root with Python assertions enabled. It verifies the inputs, rebuilds in a new temporary directory and removes the temporary copies on exit. Never point `--out` at `data/final/`.

```powershell
@'
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib, json, subprocess, sys

if not __debug__:
    raise RuntimeError("Enable Python assertions before rebuilding.")

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def summary(folder):
    return json.loads((folder / "dataset_summary.json").read_text("utf-8-sig"))

final = Path("data/final")
expected = summary(final)
files = {
    "main": "data/cleaned/main_comments_candidates_qc235.csv",
    "review": "data/qc/final_manual_review.xlsx",
    "new": "data/cleaned/supplementary_candidates.csv",
    "decisions": "data/qc/supplementary_review.xlsx",
    "report": "data/cleaned/supplementary_collection_report.json",
}
args = [sys.executable, "src/rebuild.py"]
for key, name in files.items():
    if sha(Path(name)) != expected["inputs"][key]:
        raise ValueError(f"Input checksum mismatch for {name}")
    args.extend(["--" + key, name])

with TemporaryDirectory(prefix="fyp-rebuild-") as temp:
    subprocess.run(args + ["--out", temp], check=True)
    out = Path(temp)
    assert sha(out / "main_dataset_2500.csv") == expected["dataset_sha256"]
    for name in ("main_dataset_2500.csv", "qc_decision_log.csv", "unused_approved.csv"):
        assert sha(out / name) == sha(final / name), name
    assert summary(out) == expected
    print("Verified all five inputs, three CSVs and summary values.")
'@ | python -
```

Expected dataset SHA-256 is `4ca25ee5a9e90d3a328fc24b7b94d16ef2c27deca16ce0c0dc1a80110cac0fc5`. All five local input hashes matched at import. The isolated rebuild reproduced the three CSVs byte for byte. Compare JSON values across systems because Windows can change the line endings. The Excel templates come from the ZIP and are outside the rebuild.

## Privacy and ethics

Keep the archive, private rebuilds, comment text, identifiers, reviews and annotations within the approved research workflow. Follow university ethics approval and platform requirements. Avoid usernames and profile links in modelling data.

Git ignores `data/raw/`, `data/cleaned/`, `data/qc/`, `data/final/`, `data/annotated/`, `data/pilots/`, Excel lock files, local credentials and caches. The video manifest, code, documentation and notebooks remain eligible for version control. Never commit credentials or saved outputs containing private data.

**Before sharing the repository**, review tracked notebook outputs. At import, `notebooks/01_collect_replacements_qc235.ipynb` contained comment text and IDs in saved outputs. Ignore rules cannot redact tracked content or earlier commits. Keep the repository private until those exposures are addressed.

## Planned experiments

Compare TF-IDF with logistic regression, PhoBERT and XLM-RoBERTa. Use macro F1 as the primary metric and report accuracy, precision, recall, per-class F1 and confusion matrices. Keep repeated or near-duplicate comments from the same thread in one split to prevent leakage. Record split IDs, random seeds, hyperparameters and software versions.

Compare standard text input with explicit emoji and emoticon handling on the selected transformer, keeping other settings fixed. Preserve emoji in the standard input. Analyse ambiguity, errors and Vietnamese linguistic and cultural patterns.

## Full experiment environment (Windows, Miniconda)

```bash
conda create -n fyp-sarcasm python=3.11 -y
conda activate fyp-sarcasm
```

Install a compatible **CUDA-enabled PyTorch** distribution from the [official PyTorch selector](https://pytorch.org/get-started/locally/). Then install project dependencies.

```bash
python -m pip install -r requirements.txt
python -m ipykernel install --user --name fyp-sarcasm --display-name "Python (FYP Sarcasm)"
```

Check GPU support in Python.

```python
import torch
print(torch.__version__)
print(torch.cuda.is_available())
print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU only")
```
