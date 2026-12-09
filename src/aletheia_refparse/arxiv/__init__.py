# SPDX-License-Identifier: MIT
"""arXiv source archives to the normalized input format (`ap-arxiv2json`).

`member` reads one submission of a source tar and writes and reads slim files;
it uses the standard library only, so the download machine can run it without
the tool installed. `extract` turns submissions into `submissions.jsonl` and
`entries.jsonl` (and optionally `texmeta.jsonl` and `citations.jsonl`), and
`merge` merges the outputs of several tars.
"""
