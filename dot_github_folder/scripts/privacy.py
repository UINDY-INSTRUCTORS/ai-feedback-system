#!/usr/bin/env python3
"""
Keep student names out of anything sent to the AI.

Students put their name in the YAML header of the report and nowhere else.
This module:
  1. separates the header from the body, so the header is never sent;
  2. reads the names in the header and removes them if they also turn up in
     the body, captions or notebook output;
  3. removes the repository name and GitHub username, which can appear in
     file paths inside error messages.

It cannot see text inside an image, and it does not remove a first or last name
used alone, because many are ordinary words or physics terms (Young, Field).
"""

import os
import re
from typing import Any, List, Tuple

import yaml

NAME_KEYS = {'author', 'authors', 'name', 'student', 'students',
             'partner', 'partners', 'by-author'}
PLACEHOLDERS = {'your name', 'student name', 'first last', 'name', 'author'}
REMOVED = '[name removed]'

_OPEN = re.compile(r'\A\ufeff?\s*---[ \t]*\n')
_HEADER = re.compile(r'\A\ufeff?\s*---[ \t]*\n(.*?)^(?:---|\.\.\.)[ \t]*(?:\n|\Z)',
                     re.DOTALL | re.MULTILINE)
# Quarto also accepts a metadata block further down the file.
_LATER_BLOCK = re.compile(r'^---[ \t]*\n((?:(?!---|\.\.\.).*\n)+)(?=(?:---|\.\.\.)[ \t]*$)',
                          re.MULTILINE)


def _load_yaml(block: str) -> dict:
    try:
        data = yaml.safe_load(block)
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def _has_name_key(data: dict) -> bool:
    return any(str(key).lower() in NAME_KEYS for key in data)


def split_header(text: str) -> Tuple[str, str]:
    """
    Return (header, body). The body is safe to analyze; the header is not.

    Raises ValueError if a header is opened but never closed, because then
    there is no way to tell where the student's name ends.
    """
    text = text.replace('\r\n', '\n')
    headers = []
    match = _HEADER.match(text)
    if match:
        headers.append(match.group(1))
        text = text[match.end():]
    elif _OPEN.match(text):
        raise ValueError(
            "The report header starts with '---' but is never closed. "
            "Add a line containing only '---' after the last header line.")

    def drop_if_metadata(block):
        if _has_name_key(_load_yaml(block.group(1))):
            headers.append(block.group(1))
            return ''
        return block.group(0)

    text = _LATER_BLOCK.sub(drop_if_metadata, text)
    return '\n'.join(headers), text


def _strings(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    if isinstance(value, dict):
        if 'given' in value or 'family' in value:
            return [f"{value.get('given', '')} {value.get('family', '')}".strip()]
        return [s for key in ('name', 'literal', 'email') if key in value
                for s in _strings(value[key])]
    return []


def _split_people(text: str) -> List[str]:
    people = []
    for part in re.split(r'\s*(?:;|&|\band\b|\n)\s*', text):
        pieces = [p.strip() for p in part.split(',') if p.strip()]
        if len(pieces) == 2 and len(pieces[0].split()) == 1:
            people.append(f"{pieces[1]} {pieces[0]}")  # "Last, First"
        else:
            people.extend(pieces)
    return [p for p in people if p.lower() not in PLACEHOLDERS]


def names_in_header(header: str) -> List[str]:
    """Every person named in the header."""
    data = _load_yaml(header)
    found = [s for key, value in data.items()
             if str(key).lower() in NAME_KEYS for s in _strings(value)]
    if not data:  # The header is not valid YAML; read it line by line.
        keys = '|'.join(sorted(NAME_KEYS, key=len, reverse=True))
        found = re.findall(rf'^[\s-]*(?:{keys})\s*:\s*["\']?(.+?)["\']?\s*$',
                           header, re.MULTILINE | re.IGNORECASE)
    return [person for text in found for person in _split_people(text)]


def _name_patterns(name: str) -> List[str]:
    if '@' in name:
        return [re.escape(name)]
    words = [re.escape(w.strip('.')) for w in name.split() if w.strip('.')]
    if not words:
        return []
    if len(words) == 1:
        return [words[0]] if len(words[0]) > 2 else []
    first, last = words[0], words[-1]
    gap = r'[\s_.\-]*'
    return [gap.join(words),
            rf'{first}(?:\s+[^\W\d_]+\.?)?{gap}{last}',
            rf'{last}[_.\-]+{first}',
            rf'{last}\s*,\s*{first}']


def account_identifiers() -> List[str]:
    """Repository name and GitHub username, which usually identify the student."""
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    values = [repo, repo.split('/')[-1], os.environ.get('GITHUB_ACTOR', '')]
    return [v for v in values if len(v) > 2]


def redact(text: str, names: List[str], accounts: List[str] = ()) -> str:
    """Replace every name and account identifier in the text."""
    for account in sorted(accounts, key=len, reverse=True):
        text = re.sub(rf'(?<![\w-]){re.escape(account)}(?![\w-])', '[account removed]',
                      text, flags=re.IGNORECASE)
    for name in sorted(names, key=len, reverse=True):
        for pattern in _name_patterns(name):
            text = re.sub(rf'(?<![^\W\d_]){pattern}(?![^\W\d_])', REMOVED,
                          text, flags=re.IGNORECASE)
    return text


def redact_all(value: Any, names: List[str], accounts: List[str] = ()) -> Any:
    """Redact every string in a nested structure, except file paths we must open."""
    if isinstance(value, str):
        return redact(value, names, accounts)
    if isinstance(value, list):
        return [redact_all(v, names, accounts) for v in value]
    if isinstance(value, dict):
        return {k: v if k in ('path', 'plots') else redact_all(v, names, accounts)
                for k, v in value.items()}
    return value


def scrub_prompt(prompt: str, report_file: str) -> str:
    """Last check, applied to every prompt immediately before it is sent."""
    with open(report_file, encoding='utf-8') as f:
        header, _ = split_header(f.read())
    return redact(prompt, names_in_header(header), account_identifiers())
