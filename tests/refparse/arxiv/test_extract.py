# SPDX-License-Identifier: MIT
"""End-to-end test of the arXiv extractor on a synthetic tar (no network, no real data)."""

from __future__ import annotations

import gzip
import io
import json
import tarfile
from pathlib import Path

from aletheia_refparse.arxiv import extract as build
from aletheia_refparse.bibitem import parse_bibitem_file


MAIN_TEX = (
    "\\documentclass{article}\n"
    "\\title{A Test {\\em Paper}}\n"
    "\\begin{document}\n"
    "\\input{sec}\n"
    "Text \\citep[see][p.~3]{a,b} and \\nocite{c}.\n"
    "% \\cite{commented}\n"
    "\\bibliography{refs}\n"
    "\\end{document}\n"
)
SEC_TEX = "Section \\citet{d}.\n"
REFS_BIB = (
    "@string{jr = {Journal}}\n"
    "@article{a, author = {Smith, Ann}, title = {First}, journal = jr, year = {2001}, doi = {10.1000/xyz}}\n"
    "@book{b, author = {Doe, Jo}, title = {Second}, year = {1999}, eprint = {1234.5678}, archiveprefix = {arXiv}}\n"
    "@article{c, author = {Lee, Kim}, title = {Third}, year = {2010}}\n"
    "@misc{e, title = {Unused}, year = {2011}}\n"
)


def _run_all(tars: Path, out: Path) -> dict:
    """Extract with all optional outputs, as the arXiv studies do."""
    return build.run(tars, out, texmeta=True, citations=True)


def _gz_tar(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return gzip.compress(buf.getvalue())


def _outer_tar(path: Path, members: dict[str, bytes]) -> None:
    with tarfile.open(path, mode="w") as tf:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


def test_extract_end_to_end(tmp_path: Path) -> None:
    tars = tmp_path / "tars"
    tars.mkdir()
    _outer_tar(
        tars / "sample.tar",
        {
            "astro-ph0001001.gz": _gz_tar(
                {
                    "main.tex": MAIN_TEX.encode(),
                    "sec.tex": SEC_TEX.encode(),
                    "refs.bib": REFS_BIB.encode(),
                }
            ),
            "1201.0001.gz": b"%PDF-1.4 not tex",
            "bad.gz": b"this is not gzip",
        },
    )
    out = tmp_path / "out"
    summary = _run_all(tars, out)
    assert summary["submissions"] == 3

    subs = {
        s["arxiv_id"]: s
        for s in map(
            json.loads,
            (out / "submissions.jsonl").read_text(encoding="utf-8").splitlines(),
        )
    }
    tex = subs["astro-ph0001001"]
    assert tex["main_tex"] == "main.tex"
    assert tex["title_raw"] == "A Test {\\em Paper}"
    assert tex["title_plain"] == "A Test Paper"
    assert tex["flags"] == {
        "nocite_star": False,
        "multi_begin_document": False,
        "multi_bibtex": False,
        "multi_bibitem": False,
    }
    assert tex["source_kind"] == "bib"
    counts = tex["counts"]
    assert counts["cited_keys"] == 3  # a, b (main) and d (sec.tex, reached by \input)
    assert counts["nocite_keys"] == 1  # c
    assert counts["keys_missing_entry"] == 1  # d has no entry in refs.bib
    assert counts["bibtex_entries_raw"] == 4
    assert counts["bibitem_entries_raw"] == 0
    assert counts["bbl_precision"] is None and counts["bbl_recall"] is None
    assert counts["entries_with_doi"] == 1
    assert counts["entry_types"] == {"article": 2, "book": 1, "misc": 1}

    assert subs["1201.0001"]["member_class"] == "pdf_only"
    assert subs["1201.0001"]["counts"] is None
    assert subs["bad"]["member_class"] == "unreadable"

    entries = {
        e["key"]: e
        for e in map(
            json.loads, (out / "entries.jsonl").read_text(encoding="utf-8").splitlines()
        )
    }
    assert entries["a"]["cited"] is True and entries["a"]["only_nocite"] is False
    assert entries["c"]["cited"] is False and entries["c"]["only_nocite"] is True
    assert entries["e"]["cited"] is False and entries["e"]["only_nocite"] is False
    assert entries["a"]["fields"]["doi"] == "10.1000/xyz"
    assert entries["a"]["entry_type"] == "article"
    assert entries["a"]["raw_text"].startswith("@article{a,") and entries["a"][
        "raw_text"
    ].endswith("}")
    assert (
        entries["b"]["identity_basis"] == "arxiv"
    )  # eprint with archiveprefix arXiv gives the arXiv identity
    assert entries["b"]["fields"]["eprint"] == "1234.5678"
    assert entries["b"]["fields"]["archiveprefix"] == "arXiv"
    assert entries["b"]["fields"]["howpublished"] is None
    assert entries["b"]["fields"]["author"] == "Doe, Jo"
    assert entries["b"]["fields"]["isbn"] is None
    assert entries["b"]["fields"]["series"] is None
    assert entries["b"]["field_origin"]["eprint"] == "structured"
    assert entries["a"]["fields"]["eprint"] is None
    assert entries["a"]["field_origin"]["eprint"] == "absent"
    assert entries["a"]["schema_version"] == "5"
    assert entries["a"]["cite_count"] == 1
    assert entries["c"]["cite_count"] == 0  # \nocite does not count
    assert all(e["duplicate_of"] is None for e in entries.values())
    assert counts["duplicate_entries"] == 0
    assert counts["cited_entries"] == 2  # a, b (d has no entry)
    assert subs["1201.0001"]["skipped_bbl_bibtex"] == []


def test_output_is_deterministic(tmp_path: Path) -> None:
    tars = tmp_path / "tars"
    tars.mkdir()
    _outer_tar(
        tars / "s.tar",
        {
            "astro-ph0001001.gz": _gz_tar(
                {"main.tex": MAIN_TEX.encode(), "refs.bib": REFS_BIB.encode()}
            )
        },
    )
    _run_all(tars, tmp_path / "one")
    _run_all(tars, tmp_path / "two")
    for name in (
        "submissions.jsonl",
        "entries.jsonl",
        "texmeta.jsonl",
        "citations.jsonl",
    ):
        assert (tmp_path / "one" / name).read_bytes() == (
            tmp_path / "two" / name
        ).read_bytes()


def test_commented_thebibliography_is_not_a_bibitem_file() -> None:
    data = b"% \\begin{thebibliography}{00}\n\\cite{x}\n"
    assert build._kind("main.tex", data) is None
    live = b"\\begin{thebibliography}{00}\n\\bibitem{x} A\n\\end{thebibliography}\n"
    assert build._kind("main.tex", live) == "tex_bibitem"


def test_mcitethebibliography_is_read_as_thebibliography(tmp_path: Path) -> None:
    data = b"\\begin{mcitethebibliography}{2}\n\\bibitem{x} A\n\\end{mcitethebibliography}\n"
    assert build._kind("main.bbl", data) == "bbl_bibitem"
    assert build._kind("main.tex", data) == "tex_bibitem"
    path = tmp_path / "main.bbl"
    path.write_bytes(data)
    assert [entry.key for entry in parse_bibitem_file(path).entries] == ["x"]


def _bib_across_files(tmp_path: Path, order: str) -> dict[str, dict]:
    """Run the extractor on a submission whose macros are in abrv.bib and entries in ref.bib."""
    tars = tmp_path / "tars"
    tars.mkdir()
    main = (
        "\\documentclass{article}\n\\begin{document}\n\\cite{k}\n"
        f"\\bibliography{{{order}}}\n\\end{{document}}\n"
    ).encode()
    abrv = b'@STRING{nips = {NeurIPS}}\n@STRING{ieee = "{IEEE} Trans"}\n'
    ref = (
        b"@inproceedings{k, author = {Doe, Jo}, title = {T}, booktitle = nips, year = {2020}}\n"
        b"@article{j, author = {Doe, Jo}, title = {U}, journal = ieee, year = {2021}}\n"
    )
    _outer_tar(
        tars / "s.tar",
        {
            "2601.00001.gz": _gz_tar(
                {"main.tex": main, "abrv.bib": abrv, "ref.bib": ref}
            )
        },
    )
    _run_all(tars, tmp_path / "out")
    lines = (
        (tmp_path / "out" / "entries.jsonl").read_text(encoding="utf-8").splitlines()
    )
    return {e["key"]: e for e in map(json.loads, lines)}


def test_macro_from_earlier_bib_file_is_applied(tmp_path: Path) -> None:
    entries = _bib_across_files(tmp_path, "abrv,ref")
    assert entries["k"]["fields"]["booktitle"] == "NeurIPS"
    assert entries["k"]["field_origin"]["booktitle"] == "macro"
    assert entries["j"]["fields"]["journal"] == "IEEE Trans"
    assert entries["j"]["field_origin"]["journal"] == "macro"


def test_macro_from_later_bib_file_is_not_applied(tmp_path: Path) -> None:
    entries = _bib_across_files(tmp_path, "ref,abrv")
    assert entries["k"]["fields"]["booktitle"] is None
    assert entries["k"]["field_origin"]["booktitle"] == "absent"


def test_string_blocks_return_raw_definitions() -> None:
    text = '@STRING{a = {x {y}}}\n@string(b = "Z")\n@article{k, title = {T}}'
    assert build.string_blocks(text) == ["@STRING{a = {x {y}}}", '@string(b = "Z")']


def test_bibliography_order_follows_the_command() -> None:
    main = "\\bibliography{abrv, ref}\n% \\bibliography{commented}"
    bibs = ["ref.bib", "abrv.bib", "commented.bib"]
    assert build.bibliography_order(main, [main], bibs) == ["abrv.bib", "ref.bib"]
    assert build.bibliography_order(None, ["no bib here"], bibs) == []


AMSREFS_BBL = (
    b"% \\bib, bibdiv, biblist are defined by the amsrefs package.\n"
    b"\\begin{bibdiv}\n\\begin{biblist}\n\n"
    b"\\bib{k1}{article}{\n      author={Doe, J.},\n      author={Roe, R.},\n"
    b"       title={First amsrefs},\n        date={2020},\n     journal={Some Journal},\n}\n\n"
    b"\\end{biblist}\n\\end{bibdiv}\n"
)
BIBTEX_IN_BBL = b"@article{k1, author = {Doe, Jo}, title = {Copy}, year = {2020}}\n"
STARRED_BBL = (
    b"\\begin{thebibliography*}{1}\n"
    b"\\bibitem{s1} Doe, J. (2020). Starred title. \\emph{Journal S}, 1, 2.\n"
    b"\\end{thebibliography*}\n"
)
CITING_MAIN = (
    b"\\documentclass{article}\n\\begin{document}\n\\cite{k1,s1}\n\\end{document}\n"
)


def _run_member(tmp_path: Path, members: dict[str, bytes]) -> tuple[dict, list[dict]]:
    """Run the extractor on one submission (id 2601.00002) and return its line and entries."""
    tars = tmp_path / "tars"
    tars.mkdir()
    _outer_tar(tars / "s.tar", {"2601.00002.gz": _gz_tar(members)})
    out = tmp_path / "out"
    _run_all(tars, out)
    sub = json.loads(
        (out / "submissions.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    lines = (out / "entries.jsonl").read_text(encoding="utf-8").splitlines()
    return sub, [json.loads(line) for line in lines]


def test_amsrefs_bbl_is_read_as_amsrefs(tmp_path: Path) -> None:
    sub, entries = _run_member(
        tmp_path, {"main.tex": CITING_MAIN, "main.bbl": AMSREFS_BBL}
    )
    assert sub["files"] == [
        {"file": "main.bbl", "kind": "bbl_amsrefs", "entries": 1, "error": None}
    ]
    assert sub["source_kind"] == "bbl"
    entry = next(e for e in entries if e["key"] == "k1")
    assert entry["fields"]["year"] == "2020"
    assert entry["fields"]["authors"] == "Doe, J. and Roe, R."
    assert (
        entry["fields"]["eprint"] is None
    )  # BibTeX-only fields are null for .bbl files
    assert entry["raw_text"].startswith("\\bib{k1}{article}{")
    assert entry["cited"] is True


def test_bibtex_bbl_next_to_a_bib_file_is_not_read_again(tmp_path: Path) -> None:
    refs = b"@article{k1, author = {Doe, Jo}, title = {Original}, year = {2020}}\n"
    sub, entries = _run_member(
        tmp_path, {"main.tex": CITING_MAIN, "refs.bib": refs, "main.bbl": BIBTEX_IN_BBL}
    )
    assert sub["skipped_bbl_bibtex"] == ["main.bbl"]
    assert [f["file"] for f in sub["files"]] == ["refs.bib"]
    assert sub["source_kind"] == "bib"
    assert [e["source_file"] for e in entries] == ["refs.bib"]
    assert entries[0]["fields"]["title"] == "Original"


def test_bibtex_bbl_without_a_bib_file_is_read_as_bibtex(tmp_path: Path) -> None:
    sub, entries = _run_member(
        tmp_path, {"main.tex": CITING_MAIN, "main.bbl": BIBTEX_IN_BBL}
    )
    assert sub["files"] == [
        {"file": "main.bbl", "kind": "bib", "entries": 1, "error": None}
    ]
    assert sub["skipped_bbl_bibtex"] == []
    assert entries[0]["fields"]["title"] == "Copy"
    assert entries[0]["entry_type"] == "article"


def test_starred_thebibliography_bbl_is_read_as_bibitem(tmp_path: Path) -> None:
    sub, entries = _run_member(
        tmp_path, {"main.tex": CITING_MAIN, "main.bbl": STARRED_BBL}
    )
    assert sub["files"] == [
        {"file": "main.bbl", "kind": "bbl_bibitem", "entries": 1, "error": None}
    ]
    entry = next(e for e in entries if e["key"] == "s1")
    assert entry["fields"]["year"] == "2020"
    assert entry["cited"] is True


TWO_FILES_MAIN = (
    b"\\documentclass{article}\n\\begin{document}\n\\cite{k1}\\cite{k1,k2}\n"
    b"\\bibliography{second,first}\n\\end{document}\n"
)
BIBITEM_BBL = (
    b"\\begin{thebibliography}{1}\n"
    b"\\bibitem{k1} Doe, J. (2020). Title. \\emph{Journal B}, 1, 2.\n"
    b"\\end{thebibliography}\n"
)


def test_bbl_line_of_a_key_in_the_bib_is_a_duplicate(tmp_path: Path) -> None:
    refs = b"@article{k1, author = {Doe, Jo}, title = {Original}, journal = {Journal A}, year = {2020}}\n"
    sub, entries = _run_member(
        tmp_path, {"main.tex": CITING_MAIN, "refs.bib": refs, "main.bbl": BIBITEM_BBL}
    )
    by_file = {e["source_file"]: e for e in entries}
    assert by_file["refs.bib"]["duplicate_of"] is None
    assert by_file["main.bbl"]["duplicate_of"] == "refs.bib"
    assert (
        by_file["main.bbl"]["cited"] is True
    )  # cited stays as is; duplicate_of decides what counts
    assert sub["counts"]["duplicate_entries"] == 1
    assert sub["counts"]["cited_entries"] == 1


def test_first_bib_file_of_the_bibliography_command_counts(tmp_path: Path) -> None:
    first = b"@article{k1, title = {In first}, journal = {J}, year = {2020}}\n"
    second = b"@article{k1, title = {In second}, journal = {J}, year = {2020}}\n@article{k2, title = {Only}, journal = {J}, year = {2021}}\n"
    sub, entries = _run_member(
        tmp_path, {"main.tex": TWO_FILES_MAIN, "first.bib": first, "second.bib": second}
    )
    k1 = {e["source_file"]: e for e in entries if e["key"] == "k1"}
    # \\bibliography{second,first}: second.bib is read first, so its k1 counts.
    assert k1["second.bib"]["duplicate_of"] is None
    assert k1["first.bib"]["duplicate_of"] == "second.bib"
    assert k1["second.bib"]["cite_count"] == 2
    assert sub["counts"]["cited_entries"] == 2


def test_addbibresource_gives_the_order(tmp_path: Path) -> None:
    main = (
        b"\\documentclass{article}\n\\addbibresource{b.bib}\n\\addbibresource[label=x]{a.bib}\n"
        b"\\begin{document}\\cite{k1}\\printbibliography\\end{document}\n"
    )
    entry = b"@article{k1, title = {T}, journal = {J}, year = {2020}}\n"
    _sub, entries = _run_member(
        tmp_path, {"main.tex": main, "a.bib": entry, "b.bib": entry}
    )
    by_file = {e["source_file"]: e for e in entries}
    assert by_file["b.bib"]["duplicate_of"] is None
    assert by_file["a.bib"]["duplicate_of"] == "b.bib"


def test_key_twice_in_one_bib_file_gives_the_first_entry_only(tmp_path: Path) -> None:
    # The BibTeX reader keeps the first definition, as BibTeX does.
    refs = (
        b"@article{k1, title = {First}, journal = {J}, year = {2020}}\n"
        b"@article{k1, title = {Second}, journal = {J}, year = {2020}}\n"
    )
    sub, entries = _run_member(tmp_path, {"main.tex": CITING_MAIN, "refs.bib": refs})
    assert [(e["fields"]["title"], e["duplicate_of"]) for e in entries] == [
        ("First", None)
    ]
    assert sub["counts"]["cited_entries"] == 1


def test_key_twice_in_one_bbl_file_counts_once(tmp_path: Path) -> None:
    bbl = (
        b"\\begin{thebibliography}{2}\n"
        b"\\bibitem{k1} Doe, J. (2020). One. \\emph{Journal A}, 1, 2.\n"
        b"\\bibitem{k1} Doe, J. (2020). Two. \\emph{Journal B}, 1, 2.\n"
        b"\\end{thebibliography}\n"
    )
    sub, entries = _run_member(tmp_path, {"main.tex": CITING_MAIN, "main.bbl": bbl})
    k1 = [
        (e["fields"]["journal"], e["duplicate_of"]) for e in entries if e["key"] == "k1"
    ]
    assert k1 == [("Journal A", None), ("Journal B", "main.bbl")]
    assert sub["counts"]["cited_entries"] == 1


def test_texmeta_and_citations_lines(tmp_path: Path) -> None:
    tars = tmp_path / "tars"
    tars.mkdir()
    main = (
        "\\documentclass[11pt, a4paper]{article}\n"
        "\\usepackage[numbers]{natbib}\n\\usepackage{graphicx,amsmath}\n"
        "\\usepackage[ngerman]{babel}\n"
        "\\begin{document}\n\\section{Introduction}\nSome words here \\citep{a,b}.\n"
        "\\begin{figure}\\includegraphics{x.pdf}\\end{figure}\n"
        "\\section{Results}\\cite{a} \\input{sec}\n"
        "\\bibliographystyle{plainnat}\\bibliography{refs}\n\\end{document}\n"
    )
    _outer_tar(
        tars / "s.tar",
        {
            "2601.00003.gz": _gz_tar(
                {
                    "main.tex": main.encode(),
                    "sec.tex": SEC_TEX.encode(),
                    "refs.bib": ("% Generated by JabRef\n" + REFS_BIB).encode(),
                    "fig/x.pdf": b"%PDF",
                }
            ),
            "2601.00004.gz": b"%PDF-1.4 not tex",
        },
    )
    out = tmp_path / "out"
    _run_all(tars, out)

    metas = {
        m["arxiv_id"]: m
        for m in map(
            json.loads, (out / "texmeta.jsonl").read_text(encoding="utf-8").splitlines()
        )
    }
    assert set(metas) == {"2601.00003", "2601.00004"}
    meta = metas["2601.00003"]
    assert meta["archive_files"] == 4
    assert (
        meta["archive_bytes"]
        == len(main) + len(SEC_TEX) + len("% Generated by JabRef\n" + REFS_BIB) + 4
    )
    doc = meta["document"]
    assert doc["documentclass"] == {"name": "article", "options": "11pt, a4paper"}
    assert [p["name"] for p in doc["packages"]] == [
        "natbib",
        "graphicx",
        "amsmath",
        "babel",
    ]
    assert doc["packages"][3]["options"] == "ngerman"
    assert doc["bibliographystyles"] == ["plainnat"]
    assert doc["tex_bytes"] == len(main) + len(SEC_TEX)
    assert doc["structure"]["sections"] == 2
    assert doc["structure"]["figures"] == 1
    assert doc["structure"]["includegraphics"] == 1
    # Introduction, Some words here, Results, Section (sec.tex): 6; keys and commands are not words.
    assert doc["body_words"] == 6
    assert meta["cite_commands"] == {"cite": 1, "citep": 1, "citet": 1}
    assert meta["bibliography_files"] == [
        {
            "file": "refs.bib",
            "kind": "bib",
            "bytes": len("% Generated by JabRef\n" + REFS_BIB),
            "head": ("% Generated by JabRef\n" + REFS_BIB)[:300],
        }
    ]
    pdf = metas["2601.00004"]
    assert (
        pdf["document"] is None
        and pdf["archive_files"] is None
        and pdf["bibliography_files"] == []
    )

    citations = {
        c["key"]: c
        for c in map(
            json.loads,
            (out / "citations.jsonl").read_text(encoding="utf-8").splitlines(),
        )
    }
    assert set(citations) == {"a", "b", "d"}
    assert citations["a"]["cite_count"] == 2 and citations["a"]["group_min"] == 1
    assert citations["b"]["group_min"] == 2
    assert citations["a"]["first_section"] == "Introduction"
    assert citations["d"]["first_section"] == "Results"
    assert citations["d"]["has_entry"] is False and citations["a"]["has_entry"] is True
    assert citations["a"]["first_position"] < citations["d"]["first_position"] < 1.0


def _sample_tars(tmp_path: Path) -> Path:
    tars = tmp_path / "tars"
    tars.mkdir()
    _outer_tar(
        tars / "sample.tar",
        {
            "astro-ph0001001.gz": _gz_tar(
                {
                    "main.tex": MAIN_TEX.encode(),
                    "sec.tex": SEC_TEX.encode(),
                    "refs.bib": REFS_BIB.encode(),
                }
            ),
            "1201.0001.gz": b"%PDF-1.4 not tex",
        },
    )
    return tars


def test_optional_outputs_are_written_on_request_only(tmp_path: Path) -> None:
    """texmeta.jsonl and citations.jsonl are options; the summary is the same."""
    tars = _sample_tars(tmp_path)
    plain = build.run(tars, tmp_path / "plain")
    full = build.run(tars, tmp_path / "full", texmeta=True, citations=True)

    assert sorted(p.name for p in (tmp_path / "plain").iterdir()) == [
        "entries.jsonl",
        "submissions.jsonl",
        "summary.json",
    ]
    assert plain == full
    for name in ("submissions.jsonl", "entries.jsonl"):
        assert (tmp_path / "plain" / name).read_bytes() == (
            tmp_path / "full" / name
        ).read_bytes()
