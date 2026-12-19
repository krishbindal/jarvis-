# OpenJarvis components

Copyright 2025 The OpenJarvis Authors. Licensed under the Apache License,
Version 2.0. See the accompanying LICENSE file.

Adapted from [open-jarvis/OpenJarvis at efc83db](https://github.com/open-jarvis/OpenJarvis/tree/efc83dbcf435f1161afdc9f55a20260ba725810f/src/openjarvis).

- `security/credential_stripper.py` → `core/privacy.py`. Extended patterns, recursive metadata handling and explicit planner boundaries.
- `security/file_policy.py` → `core/file_policy.py`. Python-only matching for local notes without the optional Rust bridge.
- `tools/calculator.py` → `executor/calculator.py`. Direct JARVIS dispatch, bounded syntax, arithmetic and output, finite real results only.
- `tools/pdf_tool.py` → `executor/pdf_text_worker.py`. Adapted the page-list and range parser with strict bounds and input limits. JARVIS uses its own isolated Qt extraction worker.

These modules were modified for this project. The upstream daemon, models, services and third-party plugins are not bundled.
