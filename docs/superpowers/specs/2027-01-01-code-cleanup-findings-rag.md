# Findings for `cleanup-rag`

Part of the [code cleanup spec](2027-01-01-code-cleanup-design.md) · [Card](https://github.com/paulhondola/groundly/issues/247)

From an audit of `d482f94b` on 1 January 2027, made by reading. Lines and counts are from that commit, and line savings are estimates. `[recheck #N]` marks a file that card changes. A finding that no longer holds on `main` is dropped, not forced. `cleanup-cli` deletes this file.


Paths without a folder are under `services/rag/src/groundly_rag/`. "Searched" means `rg` over services, apps, packages, tests, bench and tooling (`*.py`, `*.ipynb`, plus `*.toml`, `*.yml`, `*.ts` for the worker names).

**Stored data.** No finding changes a cache key, a revision or a stored index if it is applied as written. Three touch values that feed them and say so: RG-1, RG-3 and RG-7. The pinned digests in `tests/rag/test_engines.py:47` and `tests/rag/gate_answers.json` must stay green and unedited.

**Seams.** All carry real extensions, so none is proposed for removal: chunkers (structural, fixed, semantic in #113), engines (Docling, Granite, MinerU), fusion (rrf, score-sum), channels (dense, sparse, bm25), presets (4).

## Code

**RG-1 shrink** — `models/catalog.py:80-527`: 53 `_hf_file(...)` calls repeat repo, revision and destination, 6 to 12 lines each. Replacement: per model, one text block of `sha256 size path` rows (the format of `sha256sum`) and a small parser that takes repo, revision and a destination function. The repo's ruff settings don't refuse the long rows. Net −300 lines. Risk: low. Install folder names come from file order and revisions (`:48-55`), so a mistake would make installed models look missing; no cache key, no stored index. Compare `catalog(mlx=True)` and `catalog(mlx=False)` before and after, apart from the `finish` callables. Evidence: only the file itself uses the helpers; order and folders are covered by `test_fetch.py:301-345, 398-450`.

**RG-2 merge** — `embedder.py:25-57` `BgeM3` wraps `embedding/embeddings.py:333` `BgeM3Embedder` so that the module is imported late, but `app.py:67` and `reranker.py` already import it. Production only reaches `encode_stream`; `BgeM3Embedder.encode` (`embeddings.py:354-367`) has test callers only. Replacement: one class whose `encode` is `list(self.encode_stream(texts))`; drop the list path of `validate_dense_row` with its three overloads (`:43-67`), `as_numpy` and `expected_dim`. Net −75 lines. Risk: low. Vectors keep the same float32 path; no key, no index change. Evidence: searched `BgeM3`, `.encode(`, `as_numpy`. `bench/retrieval/rebuild.py:16,61,89,167,179` needs the new name. Misaligned model output must keep a case: move `test_engine.py:436-449` to `encode_stream`. [recheck #113: its semantic chunker calls `validate_dense_row(..., expected_dim=, as_numpy=True)`]

**RG-3 delete** — OCR language plumbing. The Phase 5 spec says: "OCR languages are dropped … a language setting would change nothing." (`2026-12-14-v2-phase-5-extension-proofs-design.md:30`). No product or bench code passes one. Goes: `pins.py:52-63`, the language branch and comment in `extraction/extract_worker.py:196-210`, its parsing at `:983-987` and `:1126-1127`, `extraction/extract.py:351-355`, `pipeline.py:102,155,169,342`, and the parameter of the page readers. Net −40 lines. Risk: low. **Could change Docling's cache key**: `settings` must keep `"ocr_lang": None` (`pipeline.py:134`), or everything is extracted again. Evidence: searched `ocr_lang`; only `test_engines.py:134,136`, `test_cuda.py` and key builders in tests set a value.

**RG-4 delete** — page ranges in a worker request. No sender in production: `_build_request` (`extraction/extract.py:195-216`) has no `pages`. Goes: `_parse_pages` (`extraction/extract_worker.py:947-954`), `_page_runs` (`:227-235`), the branches at `:345-348`, `:363-367`, `:995`, `:1140-1146`, and the field. `expected_pages` stays for engines. Net −45 lines. Risk: low; no key or index change. Evidence: only `test_extract_session.py:344-349` sends it and `stub_worker.py:24` reads it. The batch-filter assertion there must move to a whole-document read.

**RG-5 delete** — `extract_worker.py:370-386, 885-889` and the branches at `:835-845, 1052-1069`: `docling_pages`, `_REAL_DOCLING_PAGES` and `_docling_page_reader` exist so that tests can monkeypatch; production always takes `_docling_batch_pages`. Replacement: register `_docling_batch_pages` directly and keep `filter_by_page` on the reader. Net −35 lines. Risk: low; the production path is unchanged. Evidence: searched; users are `test_cuda.py:148,159,217` and `test_engine.py:965,983`, which can call `_docling_batch_pages`.

**RG-6 delete** — `extract_worker.py:824-856` `extract_pages` repeats `_iter_pages` in `_handle_document`. Net −34 lines. Risk: none. Evidence: only `test_engine.py:932,967,985` call it; they can call `_extract_plain_text_pages` and `_iter_paged_document_pages`.

**RG-7 delete** — `extract_worker.py:105-135` `_BgeM3Tokenizer` and `_bge_m3_tokenizer`, then `GROUNDLY_DOCLING` (`extract.py:155`), which nothing else reads. Chunking uses `chunking.load_tokenizer`. Net −34 lines (and −37 in tests, `test_extract_session.py:198-234`). Risk: none; chunks don't come from this tokenizer. Evidence: searched all three names.

**RG-8 yagni** — the `handle` parameter of `serve` and `serve_stdio` (`extract_worker.py:1166-1212, 1233`) with `require_document` (`:958, 974-981, 1000-1007`) and optional key and version. Net −30 lines. Risk: low. Evidence: the only caller is `tests/rag/test_lifeline.py:62`. That case, a worker that notices its parent's end during a request, is a worker-isolation test: keep it, with a slow `Reader` passed through `readers=` and a full request.

**RG-9 merge** — `_handle` (`extract_worker.py:1107-1163`) checks reader, mode and key again after `_parse_request` did, then only calls `_handle_document`. Make them one function; also drop the plain-callable branch of `_resolve_readers` (`:910-913`) and `Reader.suffixes`, which is always `PAGED_SUFFIXES`. Keep the symlink refusal at `:1133`. Net −30 lines. Risk: low. Evidence: `engine_worker.py` passes `Reader` objects only.

**RG-10 merge** — the page and pixel limits reach the worker twice: by environment (`extract.py:147-148`) and in each request (`:210-213`), joined by a global (`extract_worker.py:76, 92-102, 1148-1163`). Keep the request. Net −15 lines. Risk: low; the limits' values in the key don't change. Keep the constants as the worker's own upper bound. `stub_worker.py:159` and `test_extract_session.py:149-154` must read `settings`.

**RG-11 merge** — `pipeline.py:391-407` and `:435-451` are the same publish block with the same warnings; `:270-277` and `:293-304` both compute the highest page. Replacement: a `_publish` helper and one page counter. Net −28 lines. Risk: low; same calls in the same order. Evidence: failure cases are in `test_extraction_cache.py`.

**RG-14 merge** — `document_io.py:332-357` and `:370-392` read and check the same header; the page-order check is written at `:264-276` and `:424-440`. Two helpers. Net −22 lines. Risk: low; no byte written changes. Evidence: `test_document_io.py` checks the messages.

**RG-15 delete** — `max_file_size_mb`: `pins.py:71`, `extract.py:116, 320-327, 356`. Nothing sets it, so the check never runs. Net −12 lines. Risk: none. Evidence: searched `max_file_size`; no test names it either.

**RG-16 small cuts, one line per file** — net −70 lines together, risk none or low:
- `chunking.py`: method `_context_fits` (`:335-336`) has no caller; `_join_ranking` and `_build_context_prefix` methods (`:332-346`) only delegate; the packing loop is written at `:474-487` and `:502-512`. −20. The merged loop must keep token counts and breaks exactly, or chunks change. [recheck #113: that branch still has all of these]
- `presets.py:67,92`: `SETTINGS_BEFORE` is empty. −3. [recheck #113: still empty there]
- `embedding/mlx_xlmr.py`: `rerank_ids` (`:232-237`) and `SPECIAL_IDS` (`:26`) have no user; `_MlxProbe` (`:50-60`) exists for tests' `cache_clear`. −16.
- `reranker.py`: `__all__` re-exports of pins nobody imports from there. −8.
- `extract_worker.py:79`, `extract.py:58`: `_is_strict_int` repeats `document.is_strict_int`; `extract.py:283-286` repeats the handler below it. −10.
- `models/store.py`: three near-identical `ModelInfo` constructions in the listing. −8.
- `extraction/granite.py`, `extraction/mineru.py`: same GPU-failure wrapper. −5. Their `settings()` feed the cache key: leave those alone.

**Not counted, the owner's choice:** `IndexStore.replace_file` (`index_store.py:260-302`) inserts chunks only in tests (54 of its 55 callers); production calls it with `None, [], []` (`pipeline.py:205`) to forget a file. Splitting off `forget_file` saves about 25 lines but rewrites some 50 test calls, and `test_index_store.py:512-518` compares both paths' handles.

## Tests

**RG-17 merge** — `test_extraction_cache.py:268-841` builds pipeline, store, file and request again about ten times. One `_Course` helper (`index() -> outcomes`, counting worker starts). Net −200 lines. Risk: low, all cases stay.

**RG-18 merge** — the in-process client: `httpx.AsyncClient(transport=ASGITransport(app), base_url=…, headers=…)` is written out 25 times across 11 files of `tests/rag` (12 in `test_app.py`, which already has `_client`, `:386`), with about 20 inline `create_app(token="t", …STUB)`. One `rag_client(app)` and one `stub_app(home, **over)` in `tests/rag`. Net −160 lines. Risk: none. [recheck #122 for `test_app.py`, `test_transfer.py`; #113 for `test_citations.py`, `test_presets.py`]

**RG-19 delete** — `test_app.py:1609-1665` `test_cancel_finishes_current_file_only` and `:1668-1700` `test_next_file_recovery_after_parser_failure`. Net −93 lines. Risk: none. The same outcomes through the route: `test_cancel_after_a_commit_keeps_that_file` (`:422`) and `test_a_failed_file_does_not_stop_the_next` (`:150`). [recheck #122]

**RG-20 shrink** — `stub_worker.py`: the same `Page`/`Block` literals in most behaviors; one `_page(n, text)`. Net −60 lines. Risk: none.

**RG-21 delete** — tests of code removed above: `test_extract_session.py:198-234` (RG-7), list-returning halves of `test_engine.py:427-449, 508-546` (RG-2). Net −55 lines. Risk: low; keep the misalignment case. Streaming, dimension and finiteness stay covered through `encode_stream`.

**RG-22 merge** — `test_extract_session.py:251-295` repeats the time limits of `:67-75` and `:131-139`. Move its empty-middle-page assertion there and delete it. Net −40 lines. Risk: low.

**RG-23 merge** — "importing X loads no framework" is a subprocess test in `test_engine.py:67`, `test_reranker.py:51`, `test_embedder.py:10`, `test_chunking.py:490`, `test_fetch.py:588` and `test_granite.py:43`. One parametrized test with each module's own forbidden list. Net −40 lines. Risk: low. [recheck #113 for `test_chunking.py`]

**RG-24 merge** — `test_document_io.py:263-470`: the footer is rebuilt five times; one `_with_footer(lines)`. Net −40 lines. Risk: none.

**RG-25 merge** — `test_retrieval.py`: the same `search_many` keywords nine times; `:309-344` and `:166-171` overlap `test_index_store.py:68-111`. Net −40 lines. Risk: low.

**RG-26 merge** — `test_fetch.py:454-540` three process blocks, `test_store.py` two identical download threads. Net −45 lines. Risk: none.

**RG-27 merge** — load, build and missing-model tests of the embedder (`test_engine.py:210-253`) and the reranker (`test_reranker.py:69-115`) are the same test twice. Net −35 lines. Risk: none.

**RG-28 merge** — worker scripts written inline: `test_extraction_cache.py:49-71` is the stub's `echo`; `:545` and `test_app.py:1781-1792` are one bad worker. Net −35 lines. Risk: none.

**RG-29 merge** — the `DocumentKey` builder four times: `test_engine.py:746`, `test_extract_session.py:237`, `test_extraction_cache.py:84`, `test_document_io.py:59`. Net −30 lines. Risk: none.

**RG-30 merge** — `test_engine.py:583-613` and `:686-726` share corpus reading and a torch index. Net −25 lines. Risk: none (both `slow`).

**RG-31 delete** — tests that restate a constant or constructor: `test_retrieval.py:41-42`, `test_fusion.py:11-12`, `test_reranker.py:35-36, 62-66`, `test_engine.py:138-139, 365-366`, `test_document_io.py:473-477`. Net −25 lines. Risk: low. `gate_answers.json` and ranking tests catch a changed search constant; keep the pins of model revisions.

**RG-32 small** — imports inside functions that the module already has (`test_app.py:1352, 1462, 1610, 1669, 1706`), and `OutOfMemoryError` with `_wrapped` in both `test_granite.py` and `test_mineru.py`. Net −20 lines. Risk: none.

## Broken rules

**RG-33 rule** — conventions.md: "Comments and docstrings state intent and invariants, never history." Net about −8 lines, risk none.
- `index_store.py:37-40`: what each schema version added.
- `extraction/extract_worker.py:42`: HybridChunker, which the worker no longer uses.
- `extraction/extract_worker.py:5, 197, 218`: point to v1's "UC-01 A2", "decision 15" and "decision 14".
- `embedding/embeddings.py:3, 214-216`: describe v1's hosts. The second says a stdio `groundly mcp` holds model weights, while architecture.md says the relay "loads no model".

No layer, import, network or worker-boundary rule was found broken.

**AG-1, RAG's part** — when `cleanup-agents` has landed, `services/rag/src/groundly_rag/__main__.py:22-83` uses its shared start-up too. `tests/rag/test_presets.py:358-364` patches nine names of that file and must patch the helper instead. Until then RAG keeps its own.

## Looks redundant, keep

- RG-12 and RG-13, left out by the owner: the routes' thread handling in `app.py`, and the repeated open-and-close in `extraction_cache.py`, which refuses links and unsafe folders.
- `_sha256(path)` before extraction and again before the commit (`pipeline.py:354, 456`): a file that changes meanwhile must not be indexed.
- The no-follow opens in `pipeline.py:71`, `staging.py` and `extraction/formats.py`: similar, but each guards another step; merging them saves little and risks the link refusal.
- Repeated staging checks in `models/fetch.py`: they run around the network step.
- Dense and sparse checks in the spool and in the transfer: two trust boundaries.
- `validate=` of `extract_document`: bench passes it through (`bench/retrieval/rebuild.py:192`).
- `"ocr_lang": None` in Docling's key, and the pinned digests.
- `OfflineTokenizer`, `HashEmbedder`, `OverlapReranker`: in `src`, used by the stub service, tooling and browser tests.
- Windows branches of the cache: a Windows CI job runs them.
- `test_extract_session.py:367`: guards the suite's own worker fixture.
- `_format_bytes` in `models/fetch.py:45` and `apps/cli/src/groundly_cli/app.py:711` is identical, but the CLI may not import RAG, and sharing it would put a formatter in contracts.

## Also fix

- `extract_worker.py:258` tells the student to run `groundly config set`, a command that doesn't exist. Say only what the limit is. `test_engine_reading.py:291` and `test_cause_paths.py:62` repeat the text.
