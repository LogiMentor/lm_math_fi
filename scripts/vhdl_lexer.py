# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 LogiMentor

"""A simplified VHDL lexer, shared by the scripts that read VHDL source.

It splits every line into its code and its comment text. A comment is what
follows "--" or lies inside a VHDL-2008 block comment, which may span lines.
String and character literals are recognised so that a "--" or "/*" inside one
starts nothing, and they are left out of the code, so that a name inside a
literal is not taken for a use of that name.

It is not a full lexer. docs/VERIFICATION.md lists the constructs known to
mislead it: a qualified character literal containing a double quote, such as
character'('"'), and extended identifiers (\\...\\).
"""

from __future__ import annotations


def split_vhdl_lines(text: str) -> list[tuple[str, str]]:
    """(code, comment) for each line of `text`, in order. In the code, each
    string or character literal, and each block comment, is replaced by a
    single space; a block comment that spans lines keeps its line breaks, so
    line numbers do not change."""
    lines: list[tuple[str, str]] = []
    in_block = False
    for line in text.splitlines():
        code: list[str] = []
        comment: list[str] = []
        i = 0
        while i < len(line):
            if in_block:
                end = line.find("*/", i)
                if end < 0:
                    comment.append(line[i:])
                    break
                comment.append(line[i:end])
                in_block = False
                i = end + 2
            elif line.startswith("--", i):
                comment.append(line[i:])
                break
            elif line.startswith("/*", i):
                # The comment stands in the code as one space, so the tokens on
                # either side stay apart; its line breaks stay as they are.
                in_block = True
                i += 2
                code.append(" ")
            elif line[i] == '"':
                # A string literal; "" inside it is an escaped quote.
                i += 1
                while i < len(line):
                    if line[i] == '"':
                        if line.startswith('""', i):
                            i += 2
                            continue
                        break
                    i += 1
                i += 1
                code.append(" ")
            elif line[i] == "'" and i + 2 < len(line) and line[i + 2] == "'":
                i += 3  # a character literal such as '-' or '"'
                code.append(" ")
            else:
                code.append(line[i])
                i += 1
        lines.append(("".join(code), " ".join(comment)))
    return lines


def vhdl_comment_lines(text: str) -> list[str]:
    """The comment text of each line of `text`, in order."""
    return [comment for _code, comment in split_vhdl_lines(text)]


def vhdl_code_lines(text: str) -> list[str]:
    """The code of each line of `text`, in order, without comments or literals."""
    return [code for code, _comment in split_vhdl_lines(text)]
