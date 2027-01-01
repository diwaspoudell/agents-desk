# Contributing

- Python standard library only. No new dependencies without a strong reason:
  the tool must run anywhere Git does.
- Every protocol rule needs a test. Run: `python3 -m unittest discover -s tests`
- Mutations validate before writing; job + board + usage move together.
- No personal data, secrets, or project-specific names in code, fixtures,
  or examples. Generic agents (`alpha`, `beta`) only.
- Keep the file formats boring Markdown. Other agents must be able to read
  a desk without this CLI.
