"""The Copilot client, tested against a stand-in for the copilot command."""

import base64
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'dot_github_folder' / 'scripts'))

import ai_feedback_criterion
import copilot_client
from copilot_client import (CopilotAccessError, CopilotError, DEFAULT_MODEL, ask,
                            parse_json_answer, resolve_model)

FAKE = '''#!{python}
import json, os, sys
from pathlib import Path
here = Path(__file__).parent
args = sys.argv[1:]
calls = len(list(here.glob('call-*.json')))
(here / f'call-{{calls}}.json').write_text(json.dumps(dict(
    args=args, prompt=sys.stdin.read(), env=dict(os.environ), cwd=os.listdir('.'))))
mode = (here / 'mode').read_text().split()
mode = mode[min(calls, len(mode) - 1)]
if mode == 'denied':
    sys.exit('Error: Access denied by policy settings')
if mode == 'broken':
    sys.exit('Error: server problem')
Path(args[args.index('--usage-output-file') + 1]).write_text(json.dumps(dict(
    totalNanoAiu=250000000, tokenDetails=dict(input=dict(tokenCount=10),
    cache_write=dict(tokenCount=90), output=dict(tokenCount=5)))))
print('```json\\n{{"summary": "fine"}}\\n```' if mode == 'ok' else 'Sorry, no JSON')
'''


@pytest.fixture
def copilot(tmp_path, monkeypatch):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    script = bin_dir / 'copilot'
    script.write_text(FAKE.format(python=sys.executable))
    script.chmod(0o755)
    work = tmp_path / 'repo'
    work.mkdir()
    (work / 'index.qmd').write_text('---\nauthor: Zebulon Quackenbush\n---\nBody\n')
    monkeypatch.chdir(work)
    monkeypatch.setenv('PATH', str(bin_dir))
    monkeypatch.setenv('GITHUB_TOKEN', 'test-token')
    monkeypatch.setenv('GITHUB_REPOSITORY', 'course/p4-zquack')
    monkeypatch.setattr(copilot_client.time, 'sleep', lambda s: None)

    class Copilot:
        def mode(self, value):
            (bin_dir / 'mode').write_text(value)

        def calls(self):
            return [json.loads(p.read_text()) for p in sorted(bin_dir.glob('call-*.json'))]
    fake = Copilot()
    fake.mode('ok')
    return fake


def test_answer_and_usage(copilot):
    answer, usage = ask('hello', DEFAULT_MODEL, {})
    assert parse_json_answer(answer) == {'summary': 'fine'}
    assert usage == {'prompt_tokens': 100, 'completion_tokens': 5,
                     'total_tokens': 105, 'ai_credits': 0.25}


def test_runs_without_tools_names_or_environment(copilot):
    image = {'path': 'zebulon_quackenbush.png',
             'base64_data': 'data:image/jpeg;base64,' + base64.b64encode(b'x').decode()}
    ask('Report by Zebulon Quackenbush', DEFAULT_MODEL, {}, [image])
    call = copilot.calls()[0]
    assert '--available-tools=' in call['args']
    assert '--disable-builtin-mcps' in call['args']
    assert not any(a.startswith(('--allow', '--yolo')) for a in call['args'])
    assert call['cwd'] == []
    assert 'GITHUB_REPOSITORY' not in call['env']
    assert 'quack' not in json.dumps(call).lower()
    assert any(a.endswith('figure-1.jpg') for a in call['args'])


def test_policy_error_is_not_retried(copilot):
    copilot.mode('denied')
    with pytest.raises(CopilotAccessError, match='copilot-requests: write'):
        ask('hello', DEFAULT_MODEL, {})
    assert len(copilot.calls()) == 1


def test_other_errors_are_retried(copilot):
    copilot.mode('broken broken ok')
    assert 'fine' in ask('hello', DEFAULT_MODEL, {})[0]
    assert len(copilot.calls()) == 3
    copilot.mode('broken')
    with pytest.raises(CopilotError, match='server problem'):
        ask('hello', DEFAULT_MODEL, {})


def test_bad_json_is_asked_again(copilot):
    copilot.mode('words ok')
    feedback, _, _ = ai_feedback_criterion.request_feedback('hello', DEFAULT_MODEL, {})
    assert feedback == {'summary': 'fine'}


@pytest.mark.parametrize('name, expected', [
    ('gpt-4o', DEFAULT_MODEL), ('gpt-4o-mini', DEFAULT_MODEL), (None, DEFAULT_MODEL),
    ('gpt-5.6-sol', 'gpt-5.6-sol'), ('claude-haiku-4.5', 'claude-haiku-4.5')])
def test_retired_models_are_replaced(name, expected):
    assert resolve_model(name) == expected


@pytest.mark.parametrize('mode, exit_code', [('denied', 1), ('ok', None), ('ok denied', None)])
def test_run_fails_only_when_nothing_worked(copilot, monkeypatch, mode, exit_code):
    copilot.mode(mode)
    Path('.github/feedback').mkdir(parents=True)
    Path('.github/config.yml').write_text('model: {primary: gpt-4o}\n')
    Path('.github/feedback/guidance.md').write_text('Be kind.\n')
    Path('.github/feedback/rubric.yml').write_text(
        'criteria:\n- {id: a, name: A, description: d}\n- {id: b, name: B, description: d}\n')
    Path('parsed_report.json').write_text(json.dumps({'content': 'Body'}))
    if exit_code:
        with pytest.raises(SystemExit) as stop:
            ai_feedback_criterion.main()
        assert stop.value.code == exit_code
    else:
        ai_feedback_criterion.main()
    results = json.loads(Path('feedback.json').read_text())
    assert sum(r['success'] for r in results) == {'denied': 0, 'ok': 2, 'ok denied': 1}[mode]
