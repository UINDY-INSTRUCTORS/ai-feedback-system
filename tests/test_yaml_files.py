"""The action, workflow and config files must at least be valid YAML."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
FILES = ['action.yml', 'dot_github_folder/config.yml', 'templates/config-template.yml',
         'dot_github_folder/workflows/report-feedback.yml',
         'examples/workflows/report-feedback-action.yml']


@pytest.mark.parametrize('name', FILES)
def test_valid_yaml(name):
    assert isinstance(yaml.safe_load((ROOT / name).read_text(encoding='utf-8')), dict)


@pytest.mark.parametrize('name', [f for f in FILES if 'workflows' in f])
def test_workflow_can_use_copilot(name):
    permissions = yaml.safe_load((ROOT / name).read_text(encoding='utf-8'))['permissions']
    assert permissions['copilot-requests'] == 'write'
    assert 'models' not in permissions
