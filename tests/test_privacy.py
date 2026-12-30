"""Student names must never reach the AI."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'dot_github_folder' / 'scripts'))

from parse_report import parse_quarto
from privacy import REMOVED, names_in_header, redact, scrub_prompt, split_header

NAME = 'Zebulon Quackenbush'


@pytest.mark.parametrize('report', [
    f'---\ntitle: P4\nauthor: "{NAME}"\n---\nBody\n',
    f'\n\n---\ntitle: P4\nauthor: {NAME}\n---\nBody\n',          # blank lines first
    f'\ufeff---\nauthor: {NAME}\n---\nBody\n',                     # byte-order mark
    f'---\r\nauthor: {NAME}\r\n---\r\nBody\r\n',                   # Windows line ends
    f'---   \nauthor: {NAME}\n---  \nBody\n',                      # trailing spaces
    f'---\nauthor: {NAME}\n...\nBody\n',                           # closed with dots
    f'---\ntitle: "P4: bad\nauthor: {NAME}\n---\nBody\n',          # broken YAML
    f'Body\n\n---\nauthor: {NAME}\n---\n',                         # header not at the top
    f'---\ntitle: P4\n---\nBody\n\n---\nauthor: {NAME}\n---\n',    # second header
])
def test_header_never_reaches_body(report):
    header, body = split_header(report)
    assert 'Quackenbush' not in body
    assert 'Body' in body
    assert names_in_header(header) == [NAME]


def test_unclosed_header_stops_the_run():
    with pytest.raises(ValueError, match='never closed'):
        split_header(f'---\nauthor: {NAME}\n\n# Abstract\n')


def test_section_rules_are_kept():
    text = '# A\n\ntext\n\n---\n\n# B\n\nmore: text\n\n---\n\n# C\n'
    assert split_header(text) == ('', text)


@pytest.mark.parametrize('header, expected', [
    ('author: "Jane Doe"', ['Jane Doe']),
    ('author: "Doe, Jane"', ['Jane Doe']),
    ('author:\n  - Jane Doe\n  - name: Raj Patel\n    email: raj@x.edu', ['Jane Doe', 'Raj Patel', 'raj@x.edu']),
    ('author:\n  - name:\n      given: Jane\n      family: Doe', ['Jane Doe']),
    ('author: Jane Doe and Raj Patel', ['Jane Doe', 'Raj Patel']),
    ('author: Jane Doe, Raj Patel, Li Wei', ['Jane Doe', 'Raj Patel', 'Li Wei']),
    ('author: Jane Doe\npartners: [Raj Patel]', ['Jane Doe', 'Raj Patel']),
    ('author: "Your Name"', []),
    ('title: P4', []),
])
def test_names_in_header(header, expected):
    assert names_in_header(header) == expected


@pytest.mark.parametrize('text', [
    'By Jane Doe', 'by JANE DOE.', 'Doe, Jane', 'jane_doe_p4.ipynb', 'JaneDoe',
    'Jane Q. Doe', 'Jane\nDoe', '/home/jane.doe/x'])
def test_name_removed_in_all_forms(text):
    assert REMOVED in redact(text, ['Jane Doe'])
    assert 'doe' not in redact(text, ['Jane Doe']).lower()


def test_ordinary_words_survive():
    text = "Young's modulus and the electric field will grow in May."
    assert redact(text, ['May Young', 'Will Field']) == text


def make_report(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('GITHUB_REPOSITORY', 'my-course/p4-zquack')
    monkeypatch.setenv('GITHUB_ACTOR', 'zquack')
    notebook = {'cells': [{'id': 'c1', 'outputs': [{
        'output_type': 'stream',
        'text': f'{NAME}: R = 5\nWarning: /home/runner/work/p4-zquack/p4-zquack/x.py'}]}]}
    Path('nb.ipynb').write_text(json.dumps(notebook))
    Path('zebulon_quackenbush.png').write_bytes(b'x')
    Path('index.qmd').write_text(
        f'---\ntitle: "P4 by {NAME}"\nauthor: {NAME}\n---\n# Results of {NAME}\n\n'
        f'![Scope trace, {NAME}](zebulon_quackenbush.png)\n\n'
        '{{< embed nb.ipynb#c1 >}}\n\nMeasured by Quackenbush, Zebulon.\n')


def test_parsed_report_holds_no_name(tmp_path, monkeypatch):
    make_report(tmp_path, monkeypatch)
    parsed = parse_quarto('index.qmd')
    figure = parsed['figures']['details'][0]
    assert figure['path'] == 'zebulon_quackenbush.png'  # needed to open the file; never sent
    del figure['path']
    text = json.dumps(parsed).lower()
    assert 'quackenbush' not in text and 'zquack' not in text
    assert 'R = 5' in json.dumps(parsed)


def test_every_prompt_is_scrubbed(tmp_path, monkeypatch):
    make_report(tmp_path, monkeypatch)
    prompt = scrub_prompt(f'Report by {NAME} in my-course/p4-zquack', 'index.qmd')
    assert 'quack' not in prompt.lower()
