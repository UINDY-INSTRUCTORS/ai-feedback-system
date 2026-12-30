# Copilot setup

Feedback is written by GitHub Copilot, using the workflow's built-in token. There are no API keys, and students do not need Copilot seats.

## Once per organization

1. If your enterprise controls Copilot, allow it there or choose "Let organizations decide".
2. In the organization's Copilot policies, set **Copilot CLI** to Enabled and check **Allow use of Copilot CLI billed to the organization**.
3. Set a budget with "Stop usage when budget limit is reached". A student who can edit the workflow file can also spend Copilot credits.

## In every assignment repository

`.github/workflows/report-feedback.yml` must have these permissions:

```yaml
permissions:
  contents: read
  issues: write
  copilot-requests: write
```

Assignments made before December 2026 have `models: read` in place of the last line and must be changed. Their `config.yml` can stay as it is: retired model names are replaced with the default.

## Student names

Students put their name in the report header and nowhere else:

```yaml
---
title: "Project 4: Circuit Math"
author: "Jane Doe"
---
```

The header is never sent to the AI. `author`, `partner`, `partners` and `name` are read, and those names are removed if they also appear in the body, captions or notebook output. The repository name and GitHub username are removed too.

Two things are not caught:

- Text inside an image, such as a name in a screenshot or on a plot.
- A first or last name used alone, because many are ordinary words.

## Problems

| Message | Cause |
|---|---|
| Access denied by policy settings | The organization or enterprise policy above is off, or the workflow lacks `copilot-requests: write` |
| Model "..." is not available | The organization's Copilot settings do not allow that model. Change `model.primary` in `config.yml` |
| The report header starts with '---' but is never closed | Add a line containing only `---` after the last header line |

A run that produces no feedback is marked as failed and creates no issue.

## Changing the model

Set `model.primary` in `.github/config.yml`. `max_ai_credits_per_request` limits one request (1 AI credit = $0.01).
