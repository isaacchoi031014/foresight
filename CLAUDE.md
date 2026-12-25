# Instructions for AI agents

## Before starting work
- Read [the plan](docs/planning/plan.md) for the current status and next step.
- Read [docs/decisions/decisions.md](docs/decisions/decisions.md) before proposing a design change.
- Do not install tools or write code until the plan shows the plan as approved.

## Working with the project owner
- The owner is new to Python and statistics. Use plain language and everyday examples, and define technical terms on first use.
- Present one decision at a time, with options, trade-offs and a recommendation. The owner makes the important decisions.
- Challenge assumptions, and state limitations openly.

## Spending rules
- The hard limit for all API costs of the project is **$75**, including the $33.41 already spent. Never raise it without the owner's approval.
- Ask for approval before **every** step that makes paid API calls, including small checks.
- Send every paid call through the spending guard.
- Automated tests must use simulated AI replies and cost nothing.

## Experiment rules
- Do not change the pass criteria in [docs/experiments/](docs/experiments/README.md) after seeing results.
- Report failed, refused and incomplete jobs. Never remove them silently.
- Confirm current model prices before any paid run.

## Code and review
- Use the tools listed in the plan. Add a dependency only when it is needed.
- Test each build step, then have the `code-reviewer` subagent review it before starting the next step.
- Use Claude Sonnet 5.6 for implementation and Claude Opus 5.6 for reviews. Critical components must always be reviewed by Opus, especially the predictor, the grader and the spending guard.
- Have the `statistics-reviewer` subagent, also on Opus, review the statistical design before the predictor or grader is implemented or changed, and the implementation afterward.
- The reviewers do not run automatically after an edit. The main agent must start them.

## Keeping documents current
- **docs/planning/plan.md:** update when the status, scope or design changes.
- **docs/decisions/decisions.md:** add an entry for each major decision. If a decision changes, add a new entry and move the old one to "Superseded decisions".
- **docs/experiments/README.md:** record every paid run, including its date, settings, cost and result.
- Write in clear, formal English, and avoid unnecessary jargon.
