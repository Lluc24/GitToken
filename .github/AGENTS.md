# CI/CD: GitHub Actions.

## Workflow
- Every PR runs the backend, frontend and workflow checks; a push to main that changes
  supabase/migrations applies them to the database.
- smoke.yml calls the production site after every production promotion; it fails when the app
  cannot start or a profile lookup fails.
- review.yml has Claude Code review every non-draft PR against AGENTS.md as inline comments.
- Actions pinned to a major version; Dependabot updates them and the Python dependencies weekly.
