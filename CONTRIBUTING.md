# Contributing

Open a GitHub issue for a reproducible bug or a feature proposal. For a bug, include the Linux distribution, Git and Python versions, affected agent CLI and version, and the smallest command or fixture that reproduces it. Share redacted output. Use the [security reporting instructions](SECURITY.md) for suspected isolation or credential-handling issues.

Run the checks from the repository root before submitting a pull request.

```bash
for script in bin/fleet install.sh scripts/*.sh templates/hooks/*.sh; do
    bash -n "$script" || exit
done
python3 -B -m unittest discover -s tests -v
```

Tests use temporary Git repositories, fake logins, and fake CLI binaries. The real bubblewrap smoke test requires user namespaces and skips when they are unavailable. For launcher changes, include the CLI and install layout you verified. Keep fixtures synthetic and reusable across projects.
