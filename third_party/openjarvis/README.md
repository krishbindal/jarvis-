# OpenJarvis components

Copyright 2025 The OpenJarvis Authors. Licensed under the Apache License,
Version 2.0. See the accompanying LICENSE file.

Adapted from [open-jarvis/OpenJarvis at efc83db](https://github.com/open-jarvis/OpenJarvis/tree/efc83dbcf435f1161afdc9f55a20260ba725810f/src/openjarvis).

- `security/credential_stripper.py` → `core/privacy.py`. Extended patterns, recursive metadata handling and explicit planner boundaries.
- `security/file_policy.py` → `core/file_policy.py`. Python-only matching for local notes without the optional Rust bridge.
- `tools/calculator.py` → `executor/calculator.py`. Direct JARVIS dispatch, bounded syntax, arithmetic and output, finite real results only.
- `tools/pdf_tool.py` → `executor/pdf_text_worker.py`. Adapted the page-list and range parser with strict bounds and input limits. JARVIS uses its own isolated Qt extraction worker.

- `security/injection_scanner.py` → `core/prompt_evidence.py`. Python patterns with Unicode normalization and omission of matching fields.
- `tools/web_search.py` → `executor/public_data.py`. Keyless You.com endpoint and web/news ordering with bounded retrieval and local approval.
- `tools/weather.py` → `executor/weather.py`. Structured conditions and UTC handling rewritten for the Open-Meteo schema.

- `skills/security.py` and `skills/executor.py` → `core/skill_policy.py` and `skills/__init__.py`. Capability validation and trust checks restricted to bundled skill registrations.
- `learning/routing/complexity.py` and `learning/routing/router.py` → `brain/query_routing.py` and `brain/providers/ollama.py`. Modified English query signals and token budgets for opt-in local conversation routing.
- `agents/deep_research.py` → `brain/source_report.py`. Collect and deduplicate structured URLs across approved public providers with explicit conflict reporting.

- `connectors/hybrid_search.py` → `brain/research_evidence.py`. Reciprocal rank fusion adapted for BM25 and adjacent-word rankings on the current set of passages.

Design references for independent desktop implementations include `templates/data/fact-checker.toml` (evidence review), `evals/scorers/doc_qa.py` (citation scoring), `sessions/compression.py` (history limits), `tools/memory_manage.py` and `tools/user_profile_manage.py` (local entries and preferences), `engine/_discovery.py` (Ollama selection) and `scheduler/scheduler.py` (saved reminders).

These modules were modified for this project. The upstream daemon, models, services and third-party plugins are not bundled.
