# What one more engine costs

The code that each extraction engine added, counted by commit. The [Extraction spec](../superpowers/specs/2026-12-27-v2-extraction-design.md#proving-the-extension) says what is claimed, when the claim fails and how the rows are counted.

| | Commit | Files | Lines added / removed |
| --- | --- | --- | --- |
| Benchmarks, counted apart | `f6180714`, `36b6796c`, `ce23a395`, `99c04a53`, `ebca817a`, `375813cb`, `6a4a6df2`, `5e271d25`, `2f36b7e6`, `db84f861` | 9 files under `bench/` | +925 −142 |
| Supporting: exchangeable engines | `ee7164b0`, `bc15f152`, `f2eba12c`, `54e6cb8e` (CI table: `abeb45c5`) | 9 files in `services/rag` (plus `tooling/ci_jobs.py`; 0 in Core or `packages/`) | +286 −54 (`tooling/ci_jobs.py`: +9 −3) |
| Extension: Granite, adapter and registration | `07fd56f5` | 3 files in `services/rag` (`extraction/granite.py`, `engines.py`, `presets.py`) | +170 −3 |
| Extension: Granite, pins and packaging | `dc7e1a2d` | 4 files (`models/catalog.py`, `pins.py`, `services/rag/pyproject.toml`, `pyproject.toml`), plus `uv.lock` and `tooling/ci_jobs.py` | +240 −3 (`uv.lock`: +106 −0; `tooling/ci_jobs.py`: +1 −0) |
| Extension: MinerU, adapter and registration | `8e484c33` | 3 files in `services/rag` (`extraction/mineru.py`, `engines.py`, `presets.py`), plus `tooling/ci_jobs.py` | +342 −5 (`tooling/ci_jobs.py`: +3 −2) |
| Extension: MinerU, pins and packaging | `75cf2e7e` | 4 files (`models/catalog.py`, `pins.py`, `services/rag/pyproject.toml`, `pyproject.toml`), plus `uv.lock`, `ci.yml` and `tooling/ci_jobs.py` | +105 −3 (`uv.lock`: +83 −0; `ci.yml`: +2 −2; `tooling/ci_jobs.py`: +2 −2) |
| Core: citations two engines read differently | `c14dec99`, `bfc2cc15`, `9dabac47`, `136cad24`, `7c27c568` | 18 files: 14 in `apps/server`, the CLI, the client, the contracts and the page (plus the generated `openapi.json`, `schema.d.ts` and the built page; 0 in `services/rag`) | +375 −72 (generated: +15 −1) |
| Offering MinerU: the switch and the help | `1e60bc01`, `89023804` | 3 files (`presets.py` in RAG; `index_help.py` and `app.py` in the CLI) | +22 −9 |
| Core and hosts: installing one model by name | `73546486`, `baf9de71` | 11 files in `apps/server`, the CLI, the client, the contracts and `services/rag` (plus `openapi.json`, `schema.d.ts` and `tooling/ci_jobs.py`) | +134 −47 (generated: +34 −4; `tooling/ci_jobs.py`: +1 −0) |
| Tests of each row, and later fixes | tests in the commits above plus `cfb94a60`, `258742a2`, `5dd63c5c`, `79806d29`, `5e271d25`, `75cf2e7e`, `8e484c33`; later fixes `7b71296e`, `70f7781e`, and for MinerU `c6dffebc`, `8ca099bb`, `2f36b7e6`, `eb1a258f`, `b4c55294`; review fix `e9ed1c9c`; `engine-choice`: tests in its commits above plus `b5a2a120`, `ecbf73a5`, `1d7f6604`, `535869ef`, `16c53708`, `030c4c92`, and for its benchmark `db84f861`, `92186e35` | tests: 4 benchmark, 9 supporting, 5 Granite pins, 2 Granite adapter, 1 MinerU benchmark, 4 MinerU pins, 6 MinerU adapter; later fixes: 1 shared file (`extraction/extract_worker.py`) and 5 test files; MinerU later fixes: 1 adapter file (`extraction/mineru.py`) and 4 test files; review fix: 1 shared file (`app.py`) and 2 test files; `engine-choice`: 1 benchmark, 15 citations, 9 installing by name, 7 offering | tests: benchmarks +828 −20, supporting +882 −38, Granite pins +77 −6, Granite adapter +510 −4, MinerU benchmark +12 −10, MinerU pins +108 −1, MinerU adapter +1053 −140; later fixes (`7b71296e`, `70f7781e`): +59 −8 shared code, +200 −27 tests (+6 −5 spec); MinerU later fixes (`c6dffebc`, `8ca099bb`, `2f36b7e6`, `eb1a258f`, `b4c55294`; `b4c55294` reverts `a1c9c2b3`, and the two count as their net): +108 −8 adapter code, +240 −10 tests; review fix (`e9ed1c9c`): +6 −1 shared code, +45 −1 tests; `engine-choice`: benchmark +110 −19, citations +1346 −53, installing by name +403 −22, offering +90 −28 |

**The claim held for `mineru-engine`.** Its product code changed only in the adapter, its registration, its model pins and its packaging. A later fix for MinerU anywhere else in product code would end that.

- Registration also touched Granite's line: its hardware check in `engines.py` now serves both engines.
- The benchmarks needed one fix (`5e271d25`), because they recognized a failure's cause by Granite's name. A later one (`2f36b7e6`) makes them refuse any engine that can't run before a model is fetched.
- MinerU's later fixes (`c6dffebc`, `8ca099bb`, `eb1a258f`, `b4c55294`) changed product code only in its adapter.
- MinerU's adapter takes two helpers that word causes from Granite's.
