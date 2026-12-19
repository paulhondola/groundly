# v1 → v2 parity matrix

Every v1 capability at `d4cc0fb`, the v2 phase that ports, redesigns or retires it, and the tests that prove it. Phase numbers follow the [architecture spec](../superpowers/specs/2026-12-09-v2-architecture-design.md) §7. A row's Decision names the spec decision that changes it, and may be filled while the row is still `pending`. A row becomes `ported` or `redesigned` only when its v2 tests are listed, and `retired` only with a decision; Phase 10 closes when no row is `pending`. Checked by `tests/architecture/test_parity_matrix.py`.

## Capabilities

| Capability | Kind | v1 reference | v2 phase | Status | Decision | v2 tests |
|---|---|---|---|---|---|---|
| `search` | mcp | groundly/mcp/server.py | 1 | ported | | `tests/integration/test_core_paths.py::test_mcp_search_returns_the_same_hits_as_http` |
| `list_subjects` | mcp | groundly/mcp/server.py | 2 | ported |  | `tests/integration/test_core_paths.py::test_one_broken_subject_does_not_hide_the_others` |
| `get_page` | mcp | groundly/mcp/server.py | 3 | ported | | `tests/integration/test_core_paths.py::test_get_page_round_trips_a_search_uri`, `tests/e2e/test_acceptance.py::test_8_get_page_opens_the_cited_page_through_the_relay` |
| `groundly://{subject}/{filename}` | mcp | groundly/mcp/server.py | 3 | redesigned | group 5: citations name the source, `groundly://<subject>/<source>/<relative-path>` | `tests/integration/test_core_paths.py::test_get_page_round_trips_a_search_uri` |
| `outline` | mcp | groundly/mcp/server.py | 6 | redesigned | 6a spec: source tree and page headings with `omitted`; topics added once a map exists; 6b spec: question counts on each topic, and `not_indexed` and `truncated` on headings | `tests/integration/test_topic_map.py::test_outline_with_a_path_gives_only_headings`, `tests/integration/test_topic_map.py::test_outline_gives_files_and_map_without_a_path`, `tests/integration/test_topic_map.py::test_the_relay_maps_a_course_as_the_server_does`, `tests/relay/test_relay.py::test_the_relay_lists_the_servers_tools`, `tests/relay/test_relay.py::test_no_server_means_every_call_names_it`, `tests/security/test_trace_privacy.py::test_no_map_or_outline_path_reaches_a_trace`, `tests/integration/test_questions.py::test_questions_follow_their_files` |
| `submit_tree` | mcp | groundly/mcp/server.py, groundly/agents/topics.py | 6 | redesigned | 6a spec: the topic gate checks the map against the course's own passages and stores evidence snapshots | `tests/integration/test_topic_map.py::test_a_submitted_map_is_read_back_with_passages_that_resolve`, `tests/integration/test_topic_map.py::test_a_rejected_tree_is_a_result_not_an_error`, `tests/integration/test_topic_map.py::test_evidence_follows_its_file`, `tests/e2e/test_acceptance.py::test_11_an_agent_maps_the_course_through_the_relay`, `tests/relay/test_relay.py::test_the_relay_lists_the_servers_tools` |
| `topic` | mcp | groundly/mcp/server.py | 6 | redesigned | 6b spec: what an agent reads before writing questions: summary, passages with their handles, and the stems already stored; read-only and answers without the index running | `tests/integration/test_questions.py::test_an_agent_reads_a_topic_writes_questions_and_removes_them`, `tests/integration/test_questions.py::test_topic_answers_while_rag_is_unreachable`, `tests/integration/test_questions.py::test_only_the_topic_reply_carries_stems_and_none_carries_the_rest`, `tests/integration/test_questions.py::test_the_relay_writes_questions_as_the_server_does`, `tests/integration/test_questions.py::test_the_tools_are_annotated_for_the_host`, `tests/e2e/test_acceptance.py::test_12_an_agent_writes_questions_through_the_relay` |
| `submit_questions` | mcp | groundly/mcp/server.py, groundly/agents/verifier.py | 6 | redesigned | 6b spec: the question gate checks each question on its own against the passages it cites by handle and stores them as evidence snapshots; v1's verifier agent is gone | `tests/integration/test_questions.py::test_an_agent_reads_a_topic_writes_questions_and_removes_them`, `tests/integration/test_questions.py::test_a_rejected_question_is_a_result_and_the_others_are_stored`, `tests/integration/test_questions.py::test_questions_are_judged_on_their_own_text`, `tests/integration/test_questions.py::test_a_malformed_call_is_a_tool_error_and_stores_nothing`, `tests/integration/test_questions.py::test_the_refusals_of_a_call_are_tool_errors_with_their_own_message`, `tests/integration/test_questions.py::test_questions_follow_their_files`, `tests/integration/test_questions.py::test_evidence_only_a_question_cites_is_followed`, `tests/integration/test_questions.py::test_both_gates_accept_a_file_on_an_unplugged_source`, `tests/integration/test_questions.py::test_the_descriptions_say_what_the_gate_does_and_does_not_show`, `tests/security/test_trace_privacy.py::test_no_question_text_reaches_a_trace`, `tests/e2e/test_acceptance.py::test_12_an_agent_writes_questions_through_the_relay` |
| `remove_questions` | mcp | groundly/mcp/server.py | 6 | redesigned | 6b spec: removes all the ids or none, names an unknown one, and drops only the evidence nothing else cites; marked destructive | `tests/integration/test_questions.py::test_an_agent_reads_a_topic_writes_questions_and_removes_them`, `tests/integration/test_questions.py::test_the_relay_writes_questions_as_the_server_does`, `tests/integration/test_questions.py::test_the_tools_are_annotated_for_the_host` |
| `progress` | mcp | groundly/mcp/server.py, groundly/core/progress.py | 7 | pending | | |
| `review_answers` | mcp | groundly/mcp/server.py, groundly/agents/quiz.py | 7 | pending | | |
| `groundly index` | cli | groundly/cli/subjects.py | 1 | redesigned | group 5: links folders in place by default, `--copy` for managed copies from Phase 9; runs as a job from Phase 2 | `tests/e2e/test_acceptance.py::test_1_index_links_the_tree_and_cites_the_source`, `tests/e2e/test_acceptance.py::test_5_a_job_survives_refresh_cancel_and_kill_9` |
| `groundly search` | cli | groundly/cli/search.py | 1 | redesigned | group 1: HTTP client of the running server | `tests/e2e/test_acceptance.py::test_1_index_links_the_tree_and_cites_the_source` |
| `groundly start` | cli | groundly/cli/serve.py | 1 | redesigned | group 1: the only way to start Groundly; runs in the background with `status` and `stop` | `tests/cli/test_cli.py::test_every_verb_names_the_missing_server` |
| `groundly mcp` | cli | groundly/cli/mcp.py | 1 | redesigned | group 1: stdio relay to the one server | `tests/relay/test_relay.py::test_no_server_means_every_call_names_it` |
| `groundly serve` | cli | groundly/cli/serve.py | 1 | retired | group 1: one server, started by `groundly start` | |
| `groundly list` | cli | groundly/cli/subjects.py | 2 | redesigned | phase 2 spec: `groundly subjects`; materials through `outline` and the page | `tests/cli/test_cli.py::test_subjects_lists_titles_and_unavailable_sources` |
| `groundly title` | cli | groundly/cli/subjects.py | 2 | ported |  | `tests/integration/test_core_paths.py::test_title_is_a_label_never_an_id` |
| `groundly remove` | cli | groundly/cli/subjects.py | 2 | redesigned | group 5: `groundly remove <subject>` deletes Groundly-owned data, test history included; linked files are never touched | `tests/security/test_linked_folders.py::test_remove_leaves_the_linked_folder_byte_identical`, `tests/cli/test_cli.py::test_title_and_remove_ask_before_deleting` |
| `groundly drop` | cli | groundly/cli/subjects.py | 2 | redesigned | group 5: merged into `groundly remove <subject>` | `tests/security/test_linked_folders.py::test_remove_leaves_the_linked_folder_byte_identical` |
| `groundly models` | cli | groundly/cli/models.py | 4 | redesigned | [Phase 4](../superpowers/specs/2026-12-13-v2-phase-4-services-on-demand-design.md): lists Groundly's own model folder, with sizes and download progress | `tests/cli/test_cli.py::test_models_prints_one_line_per_model`, `tests/integration/test_models.py::test_install_then_list_then_uninstall` |
| `groundly models install` | cli | groundly/cli/models.py | 4 | redesigned | Phase 4: the whole set, docling included, into Groundly's folder; `--force` retired (uninstall, then install) | `tests/cli/test_cli.py::test_models_install_prints_progress_handles_noop_ctrl_c_and_errors`, `tests/integration/test_models.py::test_install_then_list_then_uninstall`, `tests/integration/test_models.py::test_ctrl_c_leaves_the_download_running`, `tests/integration/test_models.py::test_a_failed_install_names_the_model_and_exits_1` |
| `groundly models uninstall` | cli | groundly/cli/models.py | 4 | redesigned | Phase 4: removes Groundly's own models only; refused while RAG is working | `tests/cli/test_cli.py::test_uninstall_asks_and_minus_y_does_not`, `tests/integration/test_models.py::test_install_then_list_then_uninstall`, `tests/rag/test_app.py::test_uninstall_is_refused_by_name_while_rag_works`, `tests/rag/test_store.py::test_uninstall_deletes_everything_under_models_and_nothing_else` |
| `groundly skill install` | cli | groundly/cli/skill.py | 6 | redesigned | 6a spec: installs the mapping skill only; the question and grade skills arrive with their phases; 6b spec: installs the question-writing skill too, asks before replacing a v1 copy and says what to tell the agent; 7 spec: installs `groundly-grade` too (a v1 copy is replaced only after a yes) and names `grade my test` | `tests/cli/test_skill.py::test_a_planted_file_link_is_refused_and_never_followed`, `tests/cli/test_skill.py::test_install_copies_all_skills_and_says_how_to_connect`, `tests/cli/test_skill.py::test_a_v1_questions_copy_is_out_of_date_and_a_no_keeps_it_byte_for_byte`, `tests/cli/test_skill.py::test_the_questions_skill_text_teaches_the_whole_flow`, `tests/cli/test_skill.py::test_a_v1_grade_copy_is_replaced_only_after_yes_and_uninstall_removes_it`, `tests/cli/test_skill.py::test_the_grade_skill_text_teaches_the_whole_flow` |
| `groundly skill uninstall` | cli | groundly/cli/skill.py | 6 | redesigned | 6a spec: removes the mapping skill and its empty folder; 6b spec: removes both skills; 7 spec: removes `groundly-grade` too, also a v1 copy | `tests/cli/test_skill.py::test_uninstall_removes_the_skill_and_its_empty_folder`, `tests/cli/test_skill.py::test_uninstall_asks_once_and_a_no_removes_nothing`, `tests/cli/test_skill.py::test_a_v1_grade_copy_is_replaced_only_after_yes_and_uninstall_removes_it` |
| `groundly export` | cli | groundly/cli/sharing.py, groundly/core/bundle.py | 9 | pending | group 5: bundle keeps the folder tree; knowledge-only or self-contained | |
| `groundly import` | cli | groundly/cli/sharing.py, groundly/core/bundle.py | 9 | pending | group 5: v2 bundles only, v1 bundles are not read | |
| `groundly backup` | cli | groundly/cli/backup.py, groundly/core/backup.py | 9 | pending | | |
| `groundly restore` | cli | groundly/cli/backup.py, groundly/core/restore.py | 9 | pending | | |
| `groundly config` | cli | groundly/cli/models.py | 9 | pending | | |
| `groundly config set` | cli | groundly/cli/models.py | 9 | pending | | |
| `GET /api/subjects` | api | groundly/web/app.py | 2 | ported |  | `tests/integration/test_core_paths.py::test_one_broken_subject_does_not_hide_the_others` |
| `GET /api/subjects/{subject}/tree` | api | groundly/web/app.py | 6 | redesigned | 6a spec: the stored topic map with each topic's evidence and its state; 6b spec: each topic carries `question_count` and `changed_question_count`; a passage's uri only while it resolves | `tests/integration/test_topic_map.py::test_a_submitted_map_is_read_back_with_passages_that_resolve`, `tests/e2e/test_acceptance.py::test_11_an_agent_maps_the_course_through_the_relay`, `tests/integration/test_questions.py::test_questions_follow_their_files`, `tests/browser/test_subject_page.py::test_a_question_is_counted_on_its_topic_and_its_big_topic` |
| `GET /api/subjects/{subject}/test` | api | groundly/web/app.py | 7 | pending | | |
| `GET /api/subjects/{subject}/attempts` | api | groundly/web/app.py | 7 | pending | | |
| `POST /api/subjects/{subject}/attempts` | api | groundly/web/app.py | 7 | pending | | |
| `GET /api/subjects/{subject}/attempts/{id}` | api | groundly/web/app.py | 7 | pending | | |
| `POST /api/subjects/{subject}/questions/{id}/check` | api | groundly/web/app.py | 7 | pending | | |
| `POST /api/subjects/{subject}/runs` | api | groundly/web/app.py, groundly/web/runs.py | 8 | pending | group 3: a run is a job in the run lane; unavailable on Windows until a Windows sandbox exists (group 3, Sandbox service) | |
| `GET /api/runs` | api | groundly/web/app.py, groundly/web/runs.py | 8 | pending | | |
| `POST /api/runs/queue/remove` | api | groundly/web/app.py, groundly/web/runs.py | 8 | pending | | |
| `POST /api/runs/refresh` | api | groundly/web/app.py, groundly/web/runs.py | 8 | pending | | |
| `POST /api/runs/stop` | api | groundly/web/app.py, groundly/web/runs.py | 8 | pending | | |
| `GET /api/runs/stream` | api | groundly/web/app.py, groundly/web/runs.py | 8 | pending | | |
| `GET /api/subjects/{subject}/export` | api | groundly/web/app.py, groundly/core/bundle.py | 9 | pending | | |
| `GET /api/subjects/{subject}/export/info` | api | groundly/web/app.py | 9 | pending | | |
| `GET /api/backup` | api | groundly/web/app.py, groundly/web/backup.py | 9 | pending | | |
| `POST /api/backup/run` | api | groundly/web/app.py, groundly/web/backup.py | 9 | pending | | |
| `POST /api/backup/settings` | api | groundly/web/app.py, groundly/web/backup.py | 9 | pending | | |
| `GET /api/restore` | api | groundly/web/app.py, groundly/web/backup.py | 9 | pending | | |
| `POST /api/restore` | api | groundly/web/app.py, groundly/web/backup.py | 9 | pending | | |
| `POST /api/restore/inspect` | api | groundly/web/app.py, groundly/web/backup.py | 9 | pending | | |
| `GET /api/activity` | api | groundly/web/app.py, groundly/core/activity.py | 9 | pending | | |
| `GET /api/auth` | api | groundly/web/app.py, groundly/web/remote.py | 9 | pending | | |
| `POST /api/pair` | api | groundly/web/app.py, groundly/web/remote.py | 9 | pending | | |
| `GET /api/remote` | api | groundly/web/app.py, groundly/web/remote.py | 9 | pending | | |
| `POST /api/remote/devices/{id}/revoke` | api | groundly/web/app.py, groundly/web/remote.py | 9 | pending | | |
| `POST /api/remote/revoke-all` | api | groundly/web/app.py, groundly/web/remote.py | 9 | pending | | |
| `/` | page | groundly/web/app.py, web/src | 1 | redesigned | phase 1 spec: search view | `tests/integration/test_page.py::test_the_page_and_its_deep_links_serve_the_spa` |
| `/s/{subject}` | page | groundly/web/app.py, web/src | 3 | redesigned | phase 3 spec: source tree; topic map in 6a; 6b spec: question counts on the map and in the panel; the page is tested in Chromium | `tests/integration/test_page.py::test_the_subject_page_deep_link_serves_the_spa`, `tests/integration/test_page.py::test_the_committed_build_uses_the_subject_outline_and_material_routes`, `tests/integration/test_page.py::test_the_committed_build_uses_the_tree_route`, `tests/browser/test_subject_page.py::test_a_topic_without_questions_shows_no_count`, `tests/browser/test_subject_page.py::test_a_question_is_counted_on_its_topic_and_its_big_topic`, `tests/browser/test_subject_page.py::test_the_panel_counts_questions_from_changed_sources`, `tests/browser/test_subject_page.py::test_a_passage_links_only_where_the_file_is_reachable` |
| `/s/{subject}/materials/{id}` | page | groundly/web/app.py, web/src | 3 | redesigned | group 5: addressed by source and relative path | `tests/security/test_material_route.py::test_a_linked_pdf_is_served_inline`, `tests/security/test_material_route.py::test_the_material_route_refuses`, `tests/e2e/test_acceptance.py::test_10_the_material_route_serves_the_cited_pdf` |
| `/s/{subject}/test` | page | groundly/web/app.py, web/src | 7 | pending | | |
| `/s/{subject}/attempts/{id}` | page | groundly/web/app.py, web/src | 7 | pending | | |
| `/pair` | page | groundly/web/app.py, web/src | 9 | pending | | |
| `/connections` | page | groundly/web/app.py, web/src | 9 | pending | | |
| Agent switcher | page | web/src | 8 | pending | | |
| Run queue | page | web/src | 8 | pending | group 3: run lane, 5 running and 10 waiting, one running job per subject | |
| Share dialog | page | web/src | 9 | pending | | |
| Header status pill and devices popover | page | web/src | 9 | pending | | |
| Backup settings | page | web/src | 9 | pending | | |
| `start.json forwarding` | background | groundly/core/startfile.py, groundly/mcp/forward.py | 1 | redesigned | group 1: no local fallback; the relay forwards everything | `tests/contracts/test_runtime.py::test_untrusted_or_stale_file_reads_as_not_running` |
| `extraction isolation per file` | background | groundly/ingestion/extract.py, groundly/ingestion/extract_worker.py | 1 | ported | | `tests/rag/test_extract_session.py::test_a_crash_fails_only_that_file_and_a_fresh_worker_takes_the_next` |
| `schema upgrades` | background | groundly/core/store.py | 3 | redesigned | group 5 / phase 3 spec: rebuild from empty on a schema change | `tests/rag/test_index_store.py::test_an_older_schema_index_is_refused_for_search_and_rebuilt_by_the_next_index`, `tests/rag/test_index_store.py::test_an_index_from_an_earlier_schema_is_outdated_and_rebuilt_on_write` |
| `idle model unload` | background | groundly/llm/embeddings.py | 4 | redesigned | Phase 4: configurable model timers, an idle stop for the service, and a manual unload | `tests/rag/test_engine.py::test_lazy_model_drops_its_weights_after_the_idle_window_and_reloads_on_next_use`, `tests/rag/test_engine.py::test_lazy_model_counts_the_idle_window_from_the_end_of_a_use`, `tests/rag/test_engine.py::test_a_zero_window_never_unloads`, `tests/rag/test_reranker.py::test_bge_reranker_respects_idle_seconds_and_reports_loaded`, `tests/server/test_settings.py::test_rag_supervisor_passes_config_timers`, `tests/server/test_supervisor.py::test_idle_stops_only_after_the_last_use_and_names_the_time`, `tests/server/test_system.py::test_the_idle_timer_stops_rag_through_the_mediator`, `tests/cli/test_cli.py::test_models_unload_prints_what_happened_or_the_refusal` |
| `activity logging` | background | groundly/core/activity.py, groundly/mcp/activity.py | 9 | pending | | |

## High-risk behavior tests

The v1 tests whose intent must survive. Each is ported in its phase, rewritten against v2 interfaces.

| Area | v1 test | v2 phase |
|---|---|---|
| verification gate | `tests/agents/test_verifier.py::test_a_question_that_does_not_retrieve_its_citation_is_rejected` | 6 |
| verification gate | `tests/agents/test_verifier.py::test_structural_faults_are_rejected_and_nothing_is_stored` | 6 |
| verification gate | `tests/agents/test_verifier.py::test_a_duplicate_stored_by_a_concurrent_session_is_rejected_not_stored_twice` | 6 |
| topic gate | `tests/agents/test_topics.py::test_off_topic_node_rejects_whole_tree_with_score_and_nearest` | 6 |
| topic gate | `tests/agents/test_topics.py::test_score_exactly_at_cutoff_passes_and_below_is_rejected` | 6 |
| evidence and citations | `tests/mcp/test_mcp_server.py::test_search_happy_path_returns_ranked_chunks_with_uri` | 1 |
| evidence and citations | `tests/mcp/test_mcp_server.py::test_get_page_round_trips_a_search_uri` | 3 |
| evidence and citations | `tests/agents/test_verifier.py::test_unresolvable_chunk_ids_are_named_in_the_detail` | 6 |
| transactions and cancellation | `tests/mcp/test_mcp_server.py::test_submit_tree_names_a_material_removed_during_the_check` | 6 |
| transactions and cancellation | `tests/ingestion/test_pipeline.py::test_concurrent_failure_race_does_not_abort_run` | 2 |
| transactions and cancellation | `tests/web/test_runs.py::test_stop_race_after_result_emits_single_done_and_sentinel` | 8 |
| transactions and cancellation | `tests/web/test_driver_runner.py::test_runner_stop_and_isolation_abort_race_preserve_confirmed_gate_writes` | 8 |
| import/export trust boundary | `tests/core/test_restore.py::test_zip_slip_and_allowlist_refused` | 9 |
| import/export trust boundary | `tests/core/test_bundle.py::test_hostile_import_leaves_existing_subject_untouched` | 9 |
| import/export trust boundary | `tests/core/test_restore.py::test_a_symlink_swapped_in_after_inspect_is_not_followed` | 9 |
| privacy boundary | `tests/core/test_bundle.py::test_export_never_reads_progress_db_and_bundle_module_never_names_it` | 9 |
| privacy boundary | `tests/core/test_bundle.py::test_export_import_roundtrip_preserves_data_and_resets_progress` | 9 |
| worker isolation | `tests/ingestion/test_extract_session.py::test_a_crash_fails_only_that_file_and_a_fresh_worker_takes_the_next` | 1 |
| worker isolation | `tests/ingestion/test_extract_session.py::test_a_timeout_names_the_limit_and_the_next_file_still_indexes` | 1 |
| worker isolation | `tests/ingestion/test_extract_session.py::test_a_stalled_page_names_the_per_page_limit_and_the_next_file_indexes` | 3 |
| local exposure | `tests/web/test_app.py::test_foreign_host_header_is_rejected` | 1 |
| local exposure | `tests/web/test_app.py::test_start_app_mcp_refuses_foreign_host_and_origin` | 1 |
| local exposure | `tests/web/test_remote.py::test_backup_and_restore_routes_are_404_on_tailscale` | 9 |
| local exposure | `tests/web/test_remote.py::test_pair_commit_and_revoke_all_are_serialized` | 9 |
| ACP isolation | `tests/web/test_acp_driver.py::test_profile_lacking_isolation_enforcement_is_rejected` | 8 |
| ACP isolation | `tests/web/test_acp_driver.py::test_path_based_qualification_survives_cli_and_adapter_updates_while_rejecting_spoofs` | 8 |
| ACP isolation | `tests/web/test_driver_runner.py::test_runner_aborts_immediately_on_audit_violation_and_separates_isolation` | 8 |
