# PairRelay

## Local Python 3.11

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m pairrelay --db /tmp/pairrelay.sqlite demo
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m pairrelay fuzz --size 13
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m pairrelay bench --size 240
```

PairRelay ingests pairwise model response judgments, consolidates judge revisions and stores released preference files. The command `load STREAM FILE --width 4096` accepts a framed byte file. Use `execute ACTION FILE.json` for JSON operations, or `serve --port 8080` for the local HTTP service. See [SPEC](docs/SPEC.md) and [DESIGN](docs/DESIGN.md).

## Optional container

```sh
docker compose up --build
```
