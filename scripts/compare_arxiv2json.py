#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compare two ap-arxiv2json outputs of the same input, e.g. of two extractor versions.
Usage: compare_arxiv2json.py OLD_DIR NEW_DIR  (both directories hold the four jsonl files); the result is printed as JSON."""

import json
import statistics
import sys
from collections import Counter, defaultdict


OLD, NEW = sys.argv[1], sys.argv[2]  # schema5_2601 (0.7.0), NEW
out = {}


def canon(d):
    return json.dumps(d, sort_keys=True, ensure_ascii=False)


def strip(d):
    return {k: v for k, v in d.items() if k != "extractor_version"}


def lines(path):
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            yield json.loads(line)


# A. submissions, line by line, without extractor_version
subs_new = []
diff = n_old = 0
ex = []
new_iter = lines(f"{NEW}/submissions.jsonl")
for o in lines(f"{OLD}/submissions.jsonl"):
    n_old += 1
    nw = next(new_iter)
    subs_new.append(nw)
    if o["arxiv_id"] != nw["arxiv_id"] or canon(strip(o)) != canon(strip(nw)):
        diff += 1
        if len(ex) < 5:
            ex.append(o["arxiv_id"])
extra = sum(1 for _ in new_iter)
out["A_submissions"] = {
    "OLD": n_old,
    "NEW": len(subs_new) + extra,
    "differ_without_extractor_version": diff,
    "examples": ex,
}

# B. entries, line by line, without extractor_version; keep the counted cite_count per key
counted_cite = {}
diff = n_old = 0
ex = []
new_e = lines(f"{NEW}/entries.jsonl")
for o in lines(f"{OLD}/entries.jsonl"):
    n_old += 1
    nw = next(new_e)
    if canon(strip(o)) != canon(strip(nw)):
        diff += 1
        if len(ex) < 5:
            ex.append((o["arxiv_id"], o["key"]))
    if nw["cited"] and nw["duplicate_of"] is None:
        counted_cite[(nw["arxiv_id"], nw["key"])] = nw["cite_count"]
extra = sum(1 for _ in new_e)
out["B_entries"] = {
    "OLD": n_old,
    "NEW": n_old + extra,
    "differ_without_extractor_version": diff,
    "examples": ex,
}

# C. texmeta: one line per submission
meta = list(lines(f"{NEW}/texmeta.jsonl"))
ids_meta = [m["arxiv_id"] for m in meta]
ids_subs = [s["arxiv_id"] for s in subs_new]
out["C_texmeta"] = {
    "lines": len(meta),
    "unique_ids": len(set(ids_meta)),
    "same_ids_as_submissions": ids_meta == ids_subs,
}

# D. citations: count per submission vs counts; has_entry; cite_count vs counted entry
cits = defaultdict(list)
for c in lines(f"{NEW}/citations.jsonl"):
    cits[c["arxiv_id"]].append(c)
mismatch_n = mismatch_missing = mismatch_cite = 0
ex_n, ex_m, ex_c = [], [], []
total_cit = 0
for s in subs_new:
    rows = cits.get(s["arxiv_id"], [])
    total_cit += len(rows)
    counts = s.get("counts") or {}
    ck = counts.get("cited_keys", 0)
    if len(rows) != ck:
        mismatch_n += 1
        if len(ex_n) < 5:
            ex_n.append((s["arxiv_id"], len(rows), ck))
    miss = sum(1 for r in rows if not r["has_entry"])
    if miss != counts.get("keys_missing_entry", 0):
        mismatch_missing += 1
        if len(ex_m) < 5:
            ex_m.append((s["arxiv_id"], miss, counts.get("keys_missing_entry")))
    for r in rows:
        if r["has_entry"]:
            want = counted_cite.get((r["arxiv_id"], r["key"]))
            if want != r["cite_count"]:
                mismatch_cite += 1
                if len(ex_c) < 5:
                    ex_c.append((r["arxiv_id"], r["key"], r["cite_count"], want))
out["D_citations"] = {
    "rows": total_cit,
    "submissions_with_row_count_not_cited_keys": mismatch_n,
    "examples_n": ex_n,
    "submissions_with_missing_count_mismatch": mismatch_missing,
    "examples_missing": ex_m,
    "cite_count_mismatch_vs_counted_entry": mismatch_cite,
    "examples_cite": ex_c,
}

# E. plausibility of texmeta
words = [
    m["document"]["body_words"]
    for m in meta
    if m.get("document") and m["document"].get("body_words") is not None
]
zero = sum(1 for w in words if w == 0)
top = sorted(
    (
        (m["document"]["body_words"], m["arxiv_id"])
        for m in meta
        if m.get("document") and m["document"].get("body_words") is not None
    ),
    reverse=True,
)[:10]
fp = [
    (c["arxiv_id"], c["key"], c["first_position"])
    for cl in cits.values()
    for c in cl
    if c.get("first_position") is not None and not (0 <= c["first_position"] <= 1)
]
n_cit_rows = total_cit
n_first_null = sum(
    1 for cl in cits.values() for c in cl if c.get("first_section") is None
)
n_first_pos_null = sum(
    1 for cl in cits.values() for c in cl if c.get("first_position") is None
)
dc = Counter()
pk = Counter()
bs = Counter()
for m in meta:
    d = m.get("document")
    if not d:
        continue
    if d.get("documentclass"):
        dc[d["documentclass"]["name"]] += 1
    for p in d.get("packages") or []:
        pk[p["name"]] += 1
    for b in d.get("bibliographystyles") or []:
        bs[b] += 1
no_cmd = [
    m["arxiv_id"]
    for m in meta
    if m.get("bibliography_files") and not m.get("cite_commands")
]
with_bib = sum(1 for m in meta if m.get("bibliography_files"))
out["E_plausibility"] = {
    "body_words_n": len(words),
    "body_words_median": statistics.median(words) if words else None,
    "body_words_zero": zero,
    "body_words_top10": top,
    "first_position_outside_0_1": len(fp),
    "examples_first_position": fp[:5],
    "citation_rows": n_cit_rows,
    "first_section_null": n_first_null,
    "first_position_null": n_first_pos_null,
    "documentclass_top10": dc.most_common(10),
    "packages_top10": pk.most_common(10),
    "bibliographystyles_top10": bs.most_common(10),
    "submissions_with_bibliography_files": with_bib,
    "with_bibliography_but_no_cite_commands": len(no_cmd),
    "examples_no_cite": no_cmd[:5],
}
print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
