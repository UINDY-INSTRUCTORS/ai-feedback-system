#!/usr/bin/env python3
"""
Criterion-based AI feedback using GitHub Copilot with AI-based section extraction.
"""

import os
import json
import yaml
import sys
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, Tuple, List, Optional

# Add parent dir to path to allow local imports
sys.path.append(str(Path(__file__).parent))
from section_extractor import extract_sections_for_criterion_ai
from copilot_client import ask, parse_json_answer, resolve_model
from image_utils import optimize_images_for_payload

# Load environment variables from .env file if it exists (for local testing)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Global debug configuration (set in main())
DEBUG_CONFIG = None
DEBUG_SESSION_DIR = None


def load_config():
    """Load course-specific configuration."""
    try:
        with open('.github/config.yml') as f:
            return yaml.safe_load(f)
    except Exception as e:
        print(f"ERROR: Failed to load config: {e}", file=sys.stderr)
        sys.exit(1)


def load_rubric():
    """Load machine-readable rubric."""
    try:
        with open('.github/feedback/rubric.yml') as f:
            return yaml.safe_load(f)
    except Exception as e:
        print(f"ERROR: Failed to load rubric: {e}", file=sys.stderr)
        sys.exit(1)


def load_guidance():
    """Load AI instruction guidance."""
    try:
        with open('.github/feedback/guidance.md') as f:
            return f.read()
    except Exception as e:
        print(f"ERROR: Failed to load guidance: {e}", file=sys.stderr)
        sys.exit(1)


def load_report():
    """Load parsed report content."""
    try:
        with open('parsed_report.json') as f:
            return json.load(f)
    except Exception as e:
        print(f"ERROR: Failed to load parsed report: {e}", file=sys.stderr)
        sys.exit(1)


def init_debug_mode(config: dict):
    """Initialize debug mode if enabled."""
    global DEBUG_CONFIG, DEBUG_SESSION_DIR
    debug_mode = config.get('debug_mode', {})
    if not debug_mode.get('enabled', False):
        return
    DEBUG_CONFIG = debug_mode
    output_dir = Path(debug_mode.get('output_dir', '.github/debug'))
    timestamp = datetime.now().strftime(debug_mode.get('timestamp_format', '%Y%m%d_%H%M%S'))
    tag_name = os.environ.get('TAG_NAME', 'manual-run')
    session_name = f"{timestamp}_{tag_name}"
    DEBUG_SESSION_DIR = output_dir / session_name
    DEBUG_SESSION_DIR.mkdir(parents=True, exist_ok=True)
    print(f"🐛 Debug mode enabled. Output: {DEBUG_SESSION_DIR}")


def save_debug_criterion_data(
    metadata: dict,
    context: str = "",
    prompt: str = "",
    feedback: str = ""
):
    """Save debug data for a single criterion analysis."""
    if not DEBUG_CONFIG:
        return

    criterion_id = metadata.get('criterion_id', 'unknown')
    criterion_dir = DEBUG_SESSION_DIR / "criteria" / f"{metadata.get('criterion_index', 0):02d}_{criterion_id}"
    criterion_dir.mkdir(parents=True, exist_ok=True)

    if DEBUG_CONFIG.get('save_context', False):
        (criterion_dir / "context.txt").write_text(context)
    if DEBUG_CONFIG.get('save_prompts', False) and prompt:
        (criterion_dir / "prompt.txt").write_text(prompt)
    if DEBUG_CONFIG.get('save_responses', False) and feedback:
        (criterion_dir / "feedback.md").write_text(feedback)
    if DEBUG_CONFIG.get('save_api_metadata', False):
        (criterion_dir / "metadata.json").write_text(json.dumps(metadata, indent=2))


def get_criterion_guidance(guidance: str, criterion: dict) -> str:
    """
    Extract relevant guidance for this specific criterion.

    The guidance file has two parts:
    - PART I: GENERAL GUIDANCE (applied to all criteria)
    - PART II: CRITERION-SPECIFIC GUIDANCE (one section per criterion)

    This function extracts:
    - All of Part I
    - The specific criterion section from Part II that matches this criterion's name

    Returns combined guidance, or full guidance if structured format not found.
    """
    criterion_name = criterion.get('name', '')

    # Split guidance into lines for processing
    lines = guidance.split('\n')

    # Extract Part I (General Guidance)
    part1_start = None
    part1_end = None

    for i, line in enumerate(lines):
        line_stripped = line.strip().upper()
        # Only match markdown headers (lines starting with #)
        # Check for Part II first to avoid substring match (Part I is in Part II)
        if line_stripped.startswith('#') and 'PART II' in line_stripped:
            part1_end = i
            break
        elif line_stripped.startswith('#') and 'PART I' in line_stripped:
            part1_start = i

    # If we don't find the structured format, return the whole guidance
    if part1_start is None and part1_end is None:
        return guidance

    # Extract Part I text
    if part1_start is not None and part1_end is not None:
        general_guidance = '\n'.join(lines[part1_start:part1_end])
    elif part1_end is not None:
        # Part I marker not found, but Part II is - take everything before Part II
        general_guidance = '\n'.join(lines[:part1_end])
    else:
        # No Part II found - return all guidance
        return guidance

    # Extract criterion-specific section from Part II
    criterion_section = ""
    criterion_header = f"## CRITERION: {criterion_name}"

    # Find the criterion section
    criterion_start = None
    criterion_end = None

    for i in range(part1_end, len(lines)):
        line = lines[i].strip()

        # Found the start of our criterion section
        if line.startswith('## CRITERION:') and criterion_name in line:
            criterion_start = i

        # Found the start of the next criterion section (end of ours)
        elif criterion_start is not None and line.startswith('## CRITERION:'):
            criterion_end = i
            break

        # Found the end of Part II (could be a major section marker)
        elif criterion_start is not None and line.startswith('# ') and 'CRITERION' not in line:
            criterion_end = i
            break

    # Extract criterion-specific guidance
    if criterion_start is not None:
        if criterion_end is not None:
            criterion_section = '\n'.join(lines[criterion_start:criterion_end])
        else:
            # This is the last criterion section, take until end of file
            criterion_section = '\n'.join(lines[criterion_start:])

    # Combine general + specific guidance
    if criterion_section:
        combined = general_guidance + '\n\n---\n\n' + criterion_section
        return combined
    else:
        # No specific section found for this criterion, just return general guidance
        # (Better than returning nothing - at least we have general context)
        return general_guidance


def build_criterion_prompt(report: dict, criterion: dict, guidance_excerpt: str, config: dict) -> tuple:
    """Build focused prompt for analyzing one criterion.

    Returns:
        tuple: (prompt, context, image_paths)
    """
    extraction_model = resolve_model(config.get('model', {}).get('extractor'))
    relevant_content, image_paths, _ = extract_sections_for_criterion_ai(
        report, criterion, config, model=extraction_model
    )

    levels_text = ""
    levels = criterion.get('levels', {})
    for level_name, level_info in levels.items():
        point_range = level_info.get('point_range', '[N/A]')
        levels_text += f"- **{level_name.title()}** (Score: {point_range[0]}-{point_range[1]}): {level_info.get('description', '')}\n"

    level_choices = ', '.join(f"'{name.title()}'" for name in levels) or 'one of the rubric levels'

    max_score = criterion.get('weight', 0)

    # Check if numerical scoring is enabled (defaults to false for formative assessment)
    scoring_enabled = config.get('feedback', {}).get('scoring_enabled', False)

    # Build JSON schema based on scoring setting
    if scoring_enabled:
        json_schema = f"""{{
  "summary": "A concise, one-paragraph summary of your overall assessment for this criterion.",
  "strengths": [
    "A list of specific strengths of the student's work on this criterion."
  ],
  "areas_for_improvement": [
    {{
      "issue": "A specific, concise description of an area for improvement.",
      "suggestion": "An actionable suggestion for how the student can improve."
    }}
  ],
  "score": <A numerical score from 0 to {max_score}>,
  "overall_assessment": "<One of: {level_choices}>"
}}"""
        scoring_instruction = f"Base your feedback and score on the rubric levels provided. The 'overall_assessment' should correspond to the rubric level that best describes the work. The 'score' must be an integer within the point range specified for that level in the rubric."
    else:
        json_schema = f"""{{
  "summary": "A concise, one-paragraph summary of your overall assessment for this criterion.",
  "strengths": [
    "A list of specific strengths of the student's work on this criterion."
  ],
  "areas_for_improvement": [
    {{
      "issue": "A specific, concise description of an area for improvement.",
      "suggestion": "An actionable suggestion for how the student can improve."
    }}
  ],
  "overall_assessment": "<One of: {level_choices}>"
}}"""
        scoring_instruction = "Base your feedback on the rubric levels provided. The 'overall_assessment' must be exactly one of the level names listed above."

    prompt = f"""{guidance_excerpt}

## Your Task
Evaluate the following criterion based on the relevant sections extracted from the student's report.

### {criterion['name']} ({max_score}%)
{criterion['description']}

{levels_text}

## Output Format
Your response MUST be a single JSON object. Do not include any text outside of this JSON object.
The JSON object must have the following schema:
{json_schema}

{scoring_instruction}

## Report Sections Relevant to This Criterion
---
{relevant_content}
---
"""

    # Add instructions for analyzing images if they are provided
    if image_paths:
        captions = {f['path']: f['caption'] for f in report.get('figures', {}).get('details', [])}
        image_list = '\n'.join(f"{i}. {captions.get(path) or 'No caption'}"
                               for i, path in enumerate(image_paths, 1))
        prompt += f"""
## Images Provided
You have been provided with {len(image_paths)} image(s) from the report related to this criterion, in this order:
{image_list}

Please analyze these images and incorporate your visual observations into the feedback:

- For circuit schematics: Verify component values, connections, and proper symbols.
- For simulations: Check if waveforms match expectations, proper scaling, and labeling.
- For lab photos: Check for proper setup, wiring, and equipment configuration.

Refer to an image by its caption or by what it shows, never by a file name or number, because the student does not see this list.
"""
    return prompt, relevant_content, image_paths


def request_feedback(prompt: str, model: str, config: dict,
                     image_paths: Optional[List[str]] = None) -> tuple:
    """
    Ask for feedback on one criterion.

    Returns:
        tuple: (feedback, usage, images_sent)
    """
    prompt = ("You are an expert instructor providing constructive, specific feedback on "
              "student technical reports in JSON format.\n\n" + prompt)
    images = []
    if image_paths:
        print(f"   Processing {len(image_paths)} image(s)...")
        images = optimize_images_for_payload(image_paths, len(prompt.encode('utf-8')), config)

    print(f"   Asking {model}... (images: {len(images)})")
    for attempt in (1, 2):
        answer, usage = ask(prompt, model, config, images)
        print(f"   ✅ {usage['total_tokens']} tokens, {usage['ai_credits']} AI credits")
        try:
            return parse_json_answer(answer), usage, len(images)
        except ValueError:
            if attempt == 2:
                raise
            print("   ⚠️  The answer was not valid JSON. Asking once more...")


def analyze_criterion(report: dict, criterion: dict, guidance: str, config: dict, criterion_index: int = 0) -> dict:
    """Analyze a single criterion and return feedback."""
    criterion_name = criterion['name']
    criterion_id = criterion.get('id', f'criterion_{criterion_index}')
    model = resolve_model(config.get('model', {}).get('primary'))
    print(f"\n📊 Analyzing: {criterion_name}")

    prompt, context, image_paths = "", "", []
    metadata = {
        "criterion_id": criterion_id,
        "criterion_name": criterion_name,
        "criterion_index": criterion_index,
        "timestamp": datetime.now().isoformat(),
        "model_used": model,
        "success": False
    }

    try:
        guidance_excerpt = get_criterion_guidance(guidance, criterion)
        prompt, context, image_paths = build_criterion_prompt(report, criterion, guidance_excerpt, config)
        metadata["image_paths"] = image_paths
        metadata["requested_images"] = len(image_paths)

        start_time = datetime.now().timestamp()
        feedback_content, tokens, images_sent = request_feedback(
            prompt, model, config, image_paths=image_paths
        )
        end_time = datetime.now().timestamp()

        metadata.update({
            "request_time_seconds": round(end_time - start_time, 2),
            "tokens": tokens,
            "success": True,
            "context_word_count": len(context.split()),
            "images_included": images_sent,
        })

        save_debug_criterion_data(metadata, context, prompt,
                                  feedback=json.dumps(feedback_content, indent=2))

        return {
            'criterion': criterion_name,
            'feedback': feedback_content,
            'success': True,
            'tokens': tokens
        }

    except Exception as e:
        print(f"   ❌ Failed: {e}")
        metadata["error"] = str(e)
        save_debug_criterion_data(metadata, context, prompt)
        return {
            'criterion': criterion_name,
            'feedback': f"Error analyzing this criterion: {e}",
            'success': False,
            'error': str(e),
            'tokens': {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}
        }


def main():
    """Generate AI feedback for all criteria."""
    start_time = datetime.now().timestamp()
    print("\n" + "="*60 + "\nAI Feedback System\n" + "="*60)

    config = load_config()
    rubric = load_rubric()
    guidance = load_guidance()
    report = load_report()

    init_debug_mode(config)
    
    print(f"\nAnalyzing {len(rubric.get('criteria', []))} criteria...\n")

    all_feedback_json = []
    total_tokens = 0

    for i, criterion in enumerate(rubric.get('criteria', []), 1):
        result = analyze_criterion(report, criterion, guidance, config, criterion_index=i)
        all_feedback_json.append(result)
        if result['success']:
            total_tokens += result.get('tokens', {}).get('total_tokens', 0)

    # --- Create final feedback document ---
    # This part would now format the collected JSON into a nice .md file
    # For now, we'll just dump the raw JSON list.
    final_output_path = "feedback.json"
    print(f"\n\n{'='*60}\nCOMBINED FEEDBACK JSON\n{'='*60}\n")
    try:
        with open(final_output_path, 'w') as f:
            json.dump(all_feedback_json, f, indent=2)
        print(f"✅ Feedback saved to {final_output_path}")
    except Exception as e:
        print(f"ERROR: Failed to save final feedback JSON: {e}", file=sys.stderr)

    if DEBUG_SESSION_DIR:
        debug_feedback_file = DEBUG_SESSION_DIR / "final_feedback.json"
        debug_feedback_file.write_text(json.dumps(all_feedback_json, indent=2))
        print(f"🐛 Combined feedback saved to debug: {debug_feedback_file.name}")

    end_time = datetime.now().timestamp()
    print(f"\n📊 Total tokens: {total_tokens}")
    succeeded = sum(1 for r in all_feedback_json if r['success'])
    print(f"{succeeded} of {len(all_feedback_json)} criteria analyzed")
    print(f"⏱️  Total time: {round(end_time - start_time, 2)}s")

    # Stop here if nothing worked, so the run shows as failed and no issue is
    # created. A partly successful run still posts what it has.
    if succeeded == 0:
        print("::error::No feedback was generated. See the errors above.")
        sys.exit(1)
    if succeeded < len(all_feedback_json):
        print(f"::warning::{len(all_feedback_json) - succeeded} criteria got no feedback.")


if __name__ == '__main__':
    main()