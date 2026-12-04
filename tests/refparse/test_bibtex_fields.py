# SPDX-License-Identifier: MIT
"""Tests for the raw BibTeX field reader (synthetic text only)."""

from __future__ import annotations

from aletheia_refparse.bibtex_fields import (
    entry_texts,
    entry_type,
    field_values,
    string_macros,
)


def test_escaped_quote_does_not_end_a_quoted_value() -> None:
    text = '@article{k, author = "Seemann, M and K{\\"o}dderitzsch, D", year = {2001}}'
    fields = field_values(text, {})
    assert fields["author"] == ('Seemann, M and K{\\"o}dderitzsch, D', "structured")


def test_hash_concatenation_is_joined() -> None:
    text = '@inproceedings{k, booktitle = "Proc. " # {CVPR} # " 2020"}'
    assert field_values(text, {})["booktitle"] == ("Proc. CVPR 2020", "structured")


def test_defined_macro_gives_origin_macro() -> None:
    text = "@string{jr = {Journal X}}\n@article{k, journal = jr, title = {T}}"
    fields = field_values(text, string_macros(text))
    assert fields["journal"] == ("Journal X", "macro")
    assert fields["title"] == ("T", "structured")


def test_macro_defined_from_another_macro() -> None:
    text = '@string{a = "Proc"}\n@string{b = a # " CVPR"}\n@article{k, booktitle = b}'
    macros = string_macros(text)
    assert field_values(text, macros)["booktitle"] == ("Proc CVPR", "macro")


def test_undefined_macro_is_null_and_absent() -> None:
    text = "@inproceedings{k, booktitle = CVPR, organization = AAAI # {x}}"
    fields = field_values(text, {})
    assert fields["booktitle"] == (None, "absent")
    assert fields["organization"] == (None, "absent")


def test_month_name_is_resolved_and_marked_macro() -> None:
    assert field_values("@article{k, month = jan}", {})["month"] == (
        "January",
        "macro",
    )


def test_empty_value_is_absent() -> None:
    assert field_values('@misc{k, note = ""}', {})["note"] == (None, "absent")


def test_entry_texts_map_keys_and_first_wins() -> None:
    text = "@article{a, title = {One}}\n@book{b, title = {Two}}\n@article{a, title = {Dup}}"
    texts = entry_texts(text)
    assert set(texts) == {"a", "b"}
    assert "One" in texts["a"]
    assert texts["b"].startswith("@book{b")


def test_entry_type_is_word_after_last_at() -> None:
    assert entry_type("@article{k, title = {T}}") == "article"
    assert entry_type("@ARTICLE{k, title = {T}}") == "article"


def test_text_before_second_at_is_not_part_of_the_type() -> None:
    assert entry_type("@ar@article{k, title = {T}}") == "article"
    assert entry_type("@@ARTICLE{k, title = {T}}") == "article"


def test_entry_type_of_non_entry_text_is_none() -> None:
    assert entry_type("no entry here") is None
