# What one more engine costs

The code that each extraction engine added, counted by commit. The [Extraction spec](../superpowers/specs/2026-12-27-v2-extraction-design.md#proving-the-extension) says what is claimed, when the claim fails and how the rows are counted. `mineru-engine` and `engine-choice` fill in their own rows, and `mineru-engine` says below the table whether the claim held.

| | Commit | Files | Lines added / removed |
| --- | --- | --- | --- |
| Benchmarks, counted apart | `f6180714`, `36b6796c`, `ce23a395`, `99c04a53`, `ebca817a`, `375813cb`, `6a4a6df2` | 7 files under `bench/` | +829 −136 |
| Supporting: exchangeable engines | `ee7164b0`, `bc15f152`, `f2eba12c`, `54e6cb8e` (CI table: `abeb45c5`) | 9 files in `services/rag` (plus `tooling/ci_jobs.py`; 0 in Core or `packages/`) | +286 −54 (`tooling/ci_jobs.py`: +9 −3) |
| Extension: Granite, adapter and registration | `07fd56f5` | 3 files in `services/rag` (`extraction/granite.py`, `engines.py`, `presets.py`) | +170 −3 |
| Extension: Granite, pins and packaging | `dc7e1a2d` | 4 files (`models/catalog.py`, `pins.py`, `services/rag/pyproject.toml`, `pyproject.toml`), plus `uv.lock` and `tooling/ci_jobs.py` | +240 −3 (`uv.lock`: +106 −0; `tooling/ci_jobs.py`: +1 −0) |
| Extension: MinerU, adapter and registration | *to be filled in* | | |
| Extension: MinerU, pins and packaging | *to be filled in* | | |
| Core: citations two engines read differently | *to be filled in* | | |
| Offering: the switch and the help, for each engine | *to be filled in* | | |
| Core and hosts: installing one model by name | *to be filled in* | | |
| Tests of each row, and later fixes | tests in the commits above plus `cfb94a60`, `258742a2`, `5dd63c5c`, `79806d29`; later fixes `7b71296e`, `70f7781e`; review fix `e9ed1c9c` | tests: 4 benchmark, 9 supporting, 5 Granite pins, 2 Granite adapter; later fixes: 1 shared file (`extraction/extract_worker.py`) and 5 test files; review fix: 1 shared file (`app.py`) and 2 test files | tests: benchmarks +828 −20, supporting +882 −38, Granite pins +77 −6, Granite adapter +510 −4; later fixes (`7b71296e`, `70f7781e`): +59 −8 shared code, +200 −27 tests (+6 −5 spec); review fix (`e9ed1c9c`): +6 −1 shared code, +45 −1 tests |
