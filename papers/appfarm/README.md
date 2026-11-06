# AppFarm paper artifact

LaTeX skeleton for the tool/artifact paper. Tables are **generated** — do not
hand-edit numbers; copy from [`../../docs/paper-tables.md`](../../docs/paper-tables.md).

## Reproduce evaluation

```bash
cd ../..
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
python3 scripts/paper_eval.py --run
python3 scripts/paper_eval.py --run --include-sanitize   # C1b
python3 scripts/paper_eval.py --timing                   # C3 wall / csperf
# optional Docker T5:
./scripts/docker_tier1.sh ubuntu clang baseline
python3 scripts/paper_eval.py --docker-report results/batch/tier1-docker-clang-baseline.json
```

Claims: [`../../docs/CLAIMS.md`](../../docs/CLAIMS.md).

## Build PDF

```bash
cd papers/appfarm
pdflatex main.tex
# or: latexmk -pdf main.tex
```
