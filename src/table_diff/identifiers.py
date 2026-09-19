"""Names read the way PostgreSQL reads them (R21, KTD4; PostgreSQL manual 4.1.1, "Identifiers and Key Words").

An unquoted name is folded to lower case, ASCII letters only (a UTF8 database does not fold others), and may hold letters,
digits, `_` and `$`; a double-quoted name is kept exactly, `""` standing for one quote. A relation is `schema.relation`, a key
is a comma-separated list of columns. Anything else is an IdentifierError that names the rule and never the text."""

import re

LIMIT = 63                      # bytes; PostgreSQL would truncate a longer name silently, which would change what is meant
UNQUOTED = re.compile(r"[A-Za-z_\u0080-\U0010ffff][A-Za-z0-9_$\u0080-\U0010ffff]*(?![\s\S])")

SURROGATE = re.compile("[" + chr(0xD800) + "-" + chr(0xDFFF) + "]")   # argv bytes that are not UTF-8 arrive as these


class IdentifierError(Exception):
    """A malformed name: a usage error, naming only the rule."""

    def __init__(self, code):
        self.code = code
        super().__init__(f"identifier: {code}")


def fold(name):
    return "".join(c.lower() if "A" <= c <= "Z" else c for c in name)


def read_part(text, position, stops):
    """(name, position after it) of the name starting at `position`; `stops` are the characters that may end it."""
    if position < len(text) and text[position] == '"':
        out, position = [], position + 1
        while True:
            if position >= len(text):
                raise IdentifierError("unbalanced_quote")
            if text[position] == '"':
                if text[position + 1:position + 2] == '"':
                    out.append('"')
                    position += 2
                    continue
                position += 1
                break
            out.append(text[position])
            position += 1
        name = "".join(out)
        if "," in stops:                               # in a key list a quoted name may be followed by spaces
            while text[position:position + 1] == " ":
                position += 1
        if position < len(text) and text[position] not in stops:
            raise IdentifierError("bad_character")
    else:
        start = position
        while position < len(text) and text[position] not in stops:
            position += 1
        raw = text[start:position].strip(" ") if "," in stops else text[start:position]
        if not raw:
            raise IdentifierError("empty_name")
        if UNQUOTED.match(raw) is None:
            raise IdentifierError("bad_character")
        name = fold(raw)
    if "\x00" in name:
        raise IdentifierError("nul_character")
    if not name:
        raise IdentifierError("empty_name")
    if len(name.encode("utf-8")) > LIMIT:
        raise IdentifierError("too_long")
    return name, position


def check_nul(text):
    if "\x00" in text:
        raise IdentifierError("nul_character")
    if SURROGATE.search(text):
        raise IdentifierError("bad_character")


def parse_parts(text, stops="."):
    check_nul(text)
    parts, position = [], 0
    while True:
        name, position = read_part(text, position, stops)
        parts.append(name)
        if position >= len(text):
            return parts
        position += 1              # the dot
        if position >= len(text):
            raise IdentifierError("empty_name")


def parse_column(text):
    parts = parse_parts(text)
    if len(parts) != 1:
        raise IdentifierError("too_many_parts")
    return parts[0]


def parse_relation(text):
    parts = parse_parts(text)
    if len(parts) == 1:
        raise IdentifierError("missing_schema")
    if len(parts) != 2:
        raise IdentifierError("too_many_parts")
    return parts[0], parts[1]


def parse_key(text):
    """The column names of a comma-separated key, each read as one column name."""
    check_nul(text)
    names, position = [], 0
    while True:
        while position < len(text) and text[position] == " ":
            position += 1
        name, position = read_part(text, position, ",")
        while position < len(text) and text[position] == " ":
            position += 1
        names.append(name)
        if position >= len(text):
            return names
        if text[position] != ",":
            raise IdentifierError("bad_character")
        position += 1
        if position >= len(text):
            raise IdentifierError("empty_name")
