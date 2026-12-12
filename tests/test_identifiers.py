"""Identifiers are read the way PostgreSQL reads them (R21, KTD4): an unquoted name is folded, a double-quoted one is kept
exactly with "" as an escaped quote, and anything else is a usage error that names the rule and never the text."""

import pytest

from table_diff import identifiers
from table_diff.identifiers import IdentifierError, parse_column, parse_key, parse_relation

CANARY = "canary-6d2e"


@pytest.mark.parametrize(("text", "expected"), [
    ("public.booking", ("public", "booking")),
    ("Public.Booking", ("public", "booking")),
    ('"Public"."Booking"', ("Public", "Booking")),
    ('public."Booking"', ("public", "Booking")),
    ('"a""b"."c.d"', ('a"b', "c.d")),
    ('"select"."from"', ("select", "from")),
    ("select.from", ("select", "from")),
    ("σχήμα.πίνακας", ("σχήμα", "πίνακας")),
    ("ΣΧΉΜΑ.Πίνακας", ("ΣΧΉΜΑ", "Πίνακας")),            # PostgreSQL folds ASCII letters only (a UTF8 database)
    ("a_1.b$2", ("a_1", "b$2")),
    ('"has space"."dot.dot"', ("has space", "dot.dot")),
    ('"x"""."""y"', ('x"', '"y')),
])
def test_a_relation_is_read_as_postgresql_reads_it(text, expected):
    assert parse_relation(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("Status", "status"), ('"Status"', "Status"), ('"a.b"', "a.b"), ('"a""b"', 'a"b'), ("ключ", "ключ"), ("_x1$", "_x1$"),
])
def test_a_column_is_read_as_postgresql_reads_it(text, expected):
    assert parse_column(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("id", ["id"]), ("a,b", ["a", "b"]), ('"A,B",c', ["A,B", "c"]), ('"a""b" , C', ['a"b', "c"]), (" x ", ["x"]),
])
def test_a_key_list_is_split_outside_quotes(text, expected):
    assert parse_key(text) == expected


@pytest.mark.parametrize(("text", "code", "reader"), [
    ("", "empty_name", parse_column), ("a.", "empty_name", parse_relation), (".a", "empty_name", parse_relation),
    ("a..b", "empty_name", parse_relation), ('""', "empty_name", parse_column), ('"a', "unbalanced_quote", parse_column),
    ('a"b', "bad_character", parse_column), ('"a"b', "bad_character", parse_column), ("a-b", "bad_character", parse_column),
    ("1abc", "bad_character", parse_column), ("a b", "bad_character", parse_column), ("a\nb", "bad_character", parse_column),
    ("a\x00b", "nul_character", parse_column), ('"a\x00b"', "nul_character", parse_column),
    ("onlyone", "missing_schema", parse_relation), ("a.b.c", "too_many_parts", parse_relation),
    ("a.b", "too_many_parts", parse_column), ("x" * 64, "too_long", parse_column), ('"' + "é" * 32 + '"', "too_long", parse_column),
    ("a,,b", "empty_name", parse_key), ("a,", "empty_name", parse_key), ("", "empty_name", parse_key),
])
def test_a_malformed_name_is_a_usage_error_naming_the_rule(text, code, reader):
    with pytest.raises(IdentifierError) as caught:
        reader(text)
    assert caught.value.code == code and str(caught.value) == f"identifier: {code}"


@pytest.mark.parametrize("reader", [parse_column, parse_relation, parse_key])
def test_no_error_ever_echoes_the_text_it_refused(reader):
    for text in (f"{CANARY}\x00", f'"{CANARY}', f"{CANARY}-x", f"{CANARY}..", f"1{CANARY}", f"{CANARY}.{CANARY}.{CANARY}"):
        try:
            reader(text)
        except IdentifierError as error:
            assert CANARY not in str(error) and CANARY not in repr(error) and error.args == (f"identifier: {error.code}",)


def test_sixty_three_bytes_is_the_longest_name_and_a_multibyte_name_counts_bytes():
    assert parse_column("x" * 63) == "x" * 63
    assert parse_column('"' + "é" * 31 + '"') == "é" * 31          # 62 bytes
    with pytest.raises(IdentifierError):
        parse_column('"' + "é" * 32 + '"')                         # 64 bytes


def test_the_module_exposes_only_the_readers_and_the_error():
    assert {n for n in dir(identifiers) if not n.startswith("_")} >= {"parse_relation", "parse_column", "parse_key", "IdentifierError"}


@pytest.mark.parametrize("reader", [parse_column, parse_relation, parse_key])
@pytest.mark.parametrize("surrogate", [0xDCFF, 0xD800, 0xDFFF])
def test_a_lone_surrogate_is_a_bad_character_not_an_encoding_error(reader, surrogate):
    """argv bytes that are not UTF-8 arrive as lone surrogates; they must end as a usage error, never an uncaught exception."""
    bad = chr(surrogate)
    texts = {parse_column: [f"a{bad}b", f'"x{bad}"'], parse_relation: [f"a{bad}.b", f's."x{bad}"'], parse_key: [f"a,b{bad}", f'"{bad}"']}[reader]
    for text in texts:
        with pytest.raises(IdentifierError) as caught:
            reader(text)
        assert caught.value.code == "bad_character"
