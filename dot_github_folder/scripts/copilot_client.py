#!/usr/bin/env python3
"""
Send one prompt to GitHub Copilot and return its answer.

Every AI request in this system goes through ask(). It runs the Copilot CLI with
the workflow's built-in token, billed to the organization. The CLI is an agent,
so it is run with no tools, in an empty folder, with almost no environment:
nothing written in a student report can make it read files or run commands.
"""

import base64
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import List, Optional, Tuple

from privacy import scrub_prompt

DEFAULT_MODEL = 'gpt-5.6-luna'

# Names from the GitHub Models service, retired July 30, 2026. Assignments
# already handed out still have these in config.yml.
RETIRED_PREFIXES = ('gpt-4o', 'gpt-4.1', 'o1', 'o3', 'o4', 'llama', 'phi-',
                    'mistral', 'deepseek', 'grok-2', 'grok-3', 'claude-3')

_HOME = None


class CopilotError(RuntimeError):
    """Copilot could not answer."""


class CopilotAccessError(CopilotError):
    """Copilot is switched off for this workflow; retrying will not help."""


def resolve_model(name: Optional[str]) -> str:
    """Use the configured model unless it is missing or retired."""
    if not name or name.startswith(RETIRED_PREFIXES):
        return DEFAULT_MODEL
    return name


def _environment() -> dict:
    global _HOME
    if _HOME is None:
        _HOME = tempfile.mkdtemp(prefix='copilot-home-')
    env = {k: os.environ[k] for k in ('PATH', 'LANG', 'TMPDIR') if k in os.environ}
    env['HOME'] = _HOME
    env['GITHUB_TOKEN'] = os.environ['GITHUB_TOKEN']
    return env


def _usage(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        data = {}
    details = data.get('tokenDetails', {})

    def count(kind):
        return details.get(kind, {}).get('tokenCount', 0)

    prompt = count('input') + count('cache_read') + count('cache_write')
    return {'prompt_tokens': prompt, 'completion_tokens': count('output'),
            'total_tokens': prompt + count('output'),
            'ai_credits': round(data.get('totalNanoAiu', 0) / 1e9, 4)}


def _run(prompt: str, model: str, images: List[dict], config: dict) -> Tuple[str, dict]:
    with tempfile.TemporaryDirectory(prefix='copilot-') as tmp:
        work = Path(tmp, 'empty')
        work.mkdir()
        usage_file = Path(tmp, 'usage.json')
        command = ['copilot', '--model', model, '--silent', '--no-color',
                   '--available-tools=', '--disable-builtin-mcps',
                   '--no-custom-instructions', '--no-ask-user', '--no-auto-update',
                   '--max-ai-credits', str(config.get('max_ai_credits_per_request', 30)),
                   '--usage-output-file', str(usage_file)]
        for i, image in enumerate(images, 1):
            # A neutral filename: the original could contain the student's name.
            path = Path(tmp, f'figure-{i}.jpg')
            path.write_bytes(base64.b64decode(image['base64_data'].split(',', 1)[1]))
            command += ['--attachment', str(path)]
        try:
            result = subprocess.run(command, input=prompt, capture_output=True, text=True,
                                    cwd=work, env=_environment(),
                                    timeout=config.get('request_timeout', 180))
        except FileNotFoundError:
            raise CopilotAccessError('The Copilot CLI is not installed.')
        except subprocess.TimeoutExpired:
            raise CopilotError('Copilot took too long to answer.')

        answer = result.stdout.strip()
        if result.returncode != 0 or not answer:
            detail = (result.stderr.strip() or answer or 'no output')[:600]
            if 'policy' in detail.lower() or 'not available' in detail.lower():
                raise CopilotAccessError(
                    f"{detail}\nCheck that the workflow has 'copilot-requests: write' and that "
                    "the organization allows Copilot CLI billed to the organization. "
                    "See docs/COPILOT_SETUP.md.")
            raise CopilotError(detail)
        return answer, _usage(usage_file)


def ask(prompt: str, model: str, config: dict, images: Optional[List[dict]] = None,
        max_retries: int = 3) -> Tuple[str, dict]:
    """
    Return (answer, usage). Names are removed from the prompt here, so no
    caller can send them by mistake.

    images: items from image_utils.optimize_images_for_payload().
    """
    if not os.environ.get('GITHUB_TOKEN'):
        raise CopilotAccessError('GITHUB_TOKEN environment variable not set')
    prompt = scrub_prompt(prompt, config.get('report_file', 'index.qmd'))
    for attempt in range(1, max_retries + 1):
        try:
            return _run(prompt, model, images or [], config)
        except CopilotAccessError:
            raise
        except CopilotError as error:
            if attempt == max_retries:
                raise
            print(f"   ⚠️  {error} Retrying ({attempt}/{max_retries - 1})...")
            time.sleep(2 ** attempt)


def parse_json_answer(answer: str) -> dict:
    """Read a JSON object, allowing for a code fence or stray words around it."""
    start, end = answer.find('{'), answer.rfind('}')
    if start == -1 or end < start:
        raise ValueError('The AI did not return feedback in the expected format.')
    return json.loads(answer[start:end + 1])
