# Contributing

Thanks for helping! Reports from other trainers, sticks and apps are as valuable as code.

## Reporting a problem or a success

Open an issue with:

- the trainer, stick, app and operating system;
- the command you ran;
- the bridge's output, ideally with `--radio-stats` (and `-v` for app traffic).

For radio problems, `--ant-debug ant.log` writes openant's full log; attach the part around the problem.

## Changing code

```bash
uv venv && uv pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

- Keep protocol logic (`fec.py`, `dircon.py`, `commands.py`, `state.py`) free of radio and USB
  code, and add a test for each behaviour you change. Tests must run without hardware.
- If a change affects behaviour on real hardware, say in the pull request what you tested on
  (trainer, stick, app) and what you saw.
- Update `CHANGELOG.md` under *Unreleased*.
- One topic per pull request; describe the problem first, then the fix.

## Code of conduct

Be kind and assume good intent. Harassment or personal attacks lead to removal from the project.
