"""Rubric level names and embedded plots must reach the AI correctly."""

import base64
import io
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent / 'dot_github_folder' / 'scripts'))

from ai_feedback_criterion import build_criterion_prompt
from parse_report import parse_quarto

VISION = {'vision': {'enabled': True, 'enabled_for_criteria': ['*']}}


def criterion(*levels):
    return {'id': 'a', 'name': 'A', 'weight': 10, 'description': 'd',
            'levels': {name: {'description': 'x', 'point_range': [0, 1]} for name in levels}}


@pytest.mark.parametrize('scoring', [True, False])
def test_only_this_rubrics_levels_are_offered(scoring):
    config = {'feedback': {'scoring_enabled': scoring}}
    prompt, _, _ = build_criterion_prompt({'content': 'Body'}, criterion('excellent', 'good', 'poor'), '', config)
    assert "<One of: 'Excellent', 'Good', 'Poor'>" in prompt
    for other in ('Exemplary', 'Satisfactory', 'Developing'):
        assert other not in prompt


def png(color):
    buffer = io.BytesIO()
    Image.new('RGB', (60, 40), color).save(buffer, 'PNG')
    return base64.b64encode(buffer.getvalue()).decode()


@pytest.fixture
def report(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('RUNNER_TEMP', str(tmp_path))

    def cell(tag, color):
        return {'metadata': {'tags': [tag]}, 'outputs': [
            {'output_type': 'stream', 'text': f'{tag} text'},
            {'output_type': 'display_data', 'data': {'image/png': png(color)}}]}
    Path('nb.ipynb').write_text(json.dumps({'cells': [
        cell('first', 'red'), cell('wanted', 'blue'), cell('last', 'red')]}))
    # Quarto renders a file for every cell, embedded or not.
    figures = Path('index_files/figure-html')
    figures.mkdir(parents=True)
    for n in (2, 3, 4):
        (figures / f'nb-cell-{n}-output-2.png').write_bytes(base64.b64decode(png('red')))
    Path('index.qmd').write_text('---\nauthor: Jane Doe\n---\n# Results\n\n{{< embed nb.ipynb#wanted >}}\n')
    return parse_quarto('index.qmd')


def test_only_the_embedded_plot_is_sent(report):
    prompt, _, images = build_criterion_prompt(report, criterion('good'), '', VISION)
    assert len(images) == 1
    with Image.open(images[0]) as image:
        assert image.convert('RGB').getpixel((5, 5)) == (0, 0, 255)
    assert "1. Plot from notebook cell 'wanted'" in prompt
    assert 'wanted text' in prompt
    assert images[0] not in prompt


def test_a_section_without_the_embed_gets_no_plot(report):
    report['content'] = '# Conclusion\n\nDone.'
    _, _, images = build_criterion_prompt(report, criterion('good'), '', VISION)
    assert images == []
