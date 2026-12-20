# Contributing

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

Open a GitHub issue for a reproducible bug or a feature proposal. For a bug, include the Linux distribution, Git and Python versions, affected agent CLI and version, and the smallest command or fixture that reproduces it. Share redacted output. Use the [security reporting instructions](SECURITY.md) for suspected isolation or credential-handling issues.

Run the checks from the repository root before submitting a pull request.

```bash
for script in bin/fleet install.sh scripts/*.sh templates/hooks/*.sh; do
    bash -n "$script" || exit
done
python3 -B tests/run.py
```

Tests use temporary Git repositories, fake logins, and fake CLI binaries. `tests/run.py [jobs]` runs the tests in parallel. While you work, `python3 -B tests/run.py --changed` runs only the test modules that your changes since `main` can affect. Run everything before you submit; `python3 -B -m unittest discover -s tests -v` runs them one after another. The real bubblewrap smoke test requires user namespaces and skips when they are unavailable, except with `FLEET_REQUIRE_BWRAP=1`, as in CI, where it fails. For launcher changes, include the CLI and install layout you verified. Keep fixtures synthetic and reusable across projects.

## Rules for new features

- Installing and using Fleet needs no Python. Only the tests use it.
- A feature that writes to a project or a home directory ships with its removal.
- Keep a feature small, about 400 changed lines or fewer without tests. Build and review each one on its own branch. Then merge the finished features of a batch into one integration branch and open one pull request for it, so that there are few of them.
- Describe what Fleet adds, and make no claims about failures of other tools. Keep the private project that Fleet came from anonymous.
- Planned work is in the [roadmap](docs/plan.md). Remove an item there when it ships.
