"""Table test of the model rules of the three launchers: which model and effort run, and what is refused.

The tables are written out here, not read from the scripts. Capability is a rank, 0 to 3 (lowest to
SOTA), so that the test does not depend on what the tiers are called. A fake bwrap records what the
CLI would have got.
"""

import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_setup  # noqa: E402  (imported as a module so that its tests are not collected twice)

FAKE_BWRAP = r"""#!/bin/bash
: >"$FAKE_LOG/started"
printf '%s\n' "$@" >"$FAKE_LOG/args"
for ((i = 1; i <= $#; i++)); do
    if [[ "${!i}" == --bind ]]; then
        j=$((i + 1)); k=$((i + 2))
        [[ "${!k}" != "$HOME/.codex" ]] || cp -- "${!j}/config.toml" "$FAKE_LOG/config.toml"
    fi
done
case " $* " in
    *" exec "*) printf '%s\n' '{"type":"turn.started"}' \
        '{"type":"item.completed","item":{"type":"agent_message","text":"done"}}' '{"type":"turn.completed"}' ;;
    *" --mode "*) printf '%s\n' '{"status":"SUCCESS","response":"done"}' ;;
    *) printf '%s\n' '{"type":"result","subtype":"success","is_error":false,"result":"done"}' ;;
esac
"""

# Model -> rank: 0 lowest, 1, 2, 3 SOTA (needs --sota).
RANKS = {
    "claude": {"haiku": 0, "sonnet": 1, "opus": 2, "fable": 3},
    "codex": {"gpt-6-luna": 0, "gpt-6.1-terra": 1, "gpt-6.2-sol": 2, "gpt-6.3-astra": 3},
    "agy": {
        "gemini-4-hydrogen-low": 0,
        "gemini-4-hydrogen-medium": 1,
        "gemini-4-hydrogen-high": 1,
        "claude-sonnet-5-5-low": 1,
        "claude-sonnet-5-5-medium": 1,
        "claude-sonnet-5-5-high": 1,
        "gemini-4-neon-low": 2,
        "gemini-4-neon-medium": 2,
        "gemini-4-neon-high": 2,
        "gemini-pro-orchestrator-neon": 2,
        "claude-opus-5-5-low": 2,
        "claude-opus-5-5-medium": 2,
        "claude-opus-5-5-high": 2,
        "gemini-4-carbon-low": 3,
        "gemini-4-carbon-medium": 3,
        "gemini-4-carbon-high": 3,
        "gemini-pro-orchestrator": 3,
        "gemini-pro-orchestrator-argon": 3,
    },
}
DEFAULT_MODEL = {
    "claude": {"task": "sonnet", "review": "sonnet", "adversarial": "opus"},
    "codex": {"task": "gpt-6.1-terra", "review": "gpt-6.1-terra", "adversarial": "gpt-6.2-sol"},
    "agy": {
        "task": "gemini-4-hydrogen-medium",
        "review": "gemini-4-hydrogen-medium",
        "adversarial": "gemini-4-neon-medium",
    },
}
MODEL_VAR = {"claude": "CLAUDE_MODEL", "codex": "CODEX_MODEL", "agy": "AGY_MODEL"}
EFFORT_VAR = {"claude": "CLAUDE_EFFORT", "codex": "CODEX_EFFORT"}
MODES = ("task", "review", "adversarial")

SOTA_REFUSAL = r"pass --sota"
ADVERSARIAL_REFUSAL = r"Adversarial mode"
UNKNOWN_REFUSAL = r"Unknown or disallowed \w+_MODEL"
EFFORT_REFUSAL = r"Invalid \w+_EFFORT"


def expect_model(cli, mode, model, sota):
    """What the rules say for an allowed model: ('ok', effort or None) or ('refused', pattern)."""
    rank = RANKS[cli][model]
    if rank == 3 and not sota:
        return "refused", SOTA_REFUSAL
    if mode == "adversarial" and (rank < 2 or (cli == "agy" and model.endswith("-low"))):
        return "refused", ADVERSARIAL_REFUSAL
    if cli == "agy":
        return "ok", None
    return "ok", "low" if rank == 0 and mode != "adversarial" else "medium"


class Tiers(unittest.TestCase):
    setUp_repo = test_setup.PortableSetup.setUp
    run_command = test_setup.PortableSetup.run_command
    git = test_setup.PortableSetup.git
    script = test_setup.PortableSetup.script
    create_worktree = test_setup.PortableSetup.create_worktree
    fake_workers = test_setup.PortableSetup.fake_workers
    object_format = "sha1"

    def setUp(self):
        self.setUp_repo()
        scratch = tempfile.TemporaryDirectory(prefix="tiers-")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.env["TMPDIR"] = str(self.scratch)
        self.create_worktree()
        self.fake_workers()
        wrapper = self.bin / "bwrap"
        wrapper.write_text(FAKE_BWRAP)
        wrapper.chmod(0o755)
        self.counter = 0

    def launch(self, cli, mode, *flags, **env):
        """Run one launcher and return its status, stderr, and the model and effort the CLI got."""
        self.counter += 1
        log = self.scratch / f"log{self.counter}"
        log.mkdir()
        args = [self.setup / "scripts" / f"{cli}.sh", mode, self.tree]
        if mode == "task":
            args.append(self.brief)
        args += flags
        result = subprocess.run(
            args, cwd=self.repo, env=self.env | {"FAKE_LOG": str(log)} | env,
            text=True, capture_output=True,
        )
        started = (log / "args").exists()
        model = effort = None
        if started and cli == "codex":
            for line in (log / "config.toml").read_text().splitlines():
                key, _, value = line.partition(" = ")
                if key == "model":
                    model = value.strip('"')
                elif key == "model_reasoning_effort":
                    effort = value.strip('"')
        elif started:
            argv = (log / "args").read_text().splitlines()
            model = argv[argv.index("--model") + 1]
            effort = argv[argv.index("--effort") + 1] if "--effort" in argv else None
        return result.returncode, result.stderr, started, model, effort

    def run_table(self, cases):
        """cases: (label, cli, mode, flags, env, expected), where expected is
        ("ok", model, effort) or ("refused", stderr pattern). Runs a few at a time."""
        self.launch("claude", "review")  # create the shared repo state before the threads start
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda c: self.launch(c[1], c[2], *c[3], **c[4]), cases))
        for (label, cli, mode, flags, env, expected), got in zip(cases, results):
            with self.subTest(label):
                status, stderr, started, model, effort = got
                if expected[0] == "ok":
                    self.assertEqual(status, 0, stderr)
                    self.assertTrue(started)
                    self.assertEqual((model, effort), expected[1:])
                else:
                    self.assertEqual(status, 2, stderr)
                    self.assertRegex(stderr, expected[1])
                    self.assertFalse(started)
                    self.assertEqual(len(stderr.strip().splitlines()), 1, stderr)

    def model_case(self, cli, mode, model, sota):
        verdict, detail = expect_model(cli, mode, model, sota)
        flags = ("--sota",) if sota else ()
        label = f"{cli} {mode} {model} sota={sota}"
        env = {MODEL_VAR[cli]: model}
        if verdict == "ok":
            return label, cli, mode, flags, env, ("ok", model, detail)
        return label, cli, mode, flags, env, ("refused", detail)

    def test_every_allowed_model_in_every_mode_with_and_without_sota(self):
        cases = [
            self.model_case(cli, mode, model, sota)
            for cli, models in RANKS.items()
            for model in models
            for mode in MODES
            for sota in (False, True)
        ]
        self.assertEqual(len(cases), (4 + 4 + 18) * 3 * 2)
        self.run_table(cases)

    def test_default_model_of_each_launcher_in_each_mode(self):
        cases = []
        for cli, by_mode in DEFAULT_MODEL.items():
            for mode, model in by_mode.items():
                effort = None if cli == "agy" else "medium"
                cases.append((f"{cli} {mode}", cli, mode, (), {}, ("ok", model, effort)))
        self.run_table(cases)

    def test_unknown_models_are_refused(self):
        cases = [
            (f"{cli} {mode} {model}", cli, mode, ("--sota",), {MODEL_VAR[cli]: model}, ("refused", UNKNOWN_REFUSAL))
            for cli in RANKS
            for mode in MODES
            for model in ("no-such-model", "SONNET", "sonnet ", "gpt-6.2-sol-high")
        ]
        self.run_table(cases)

    def test_effort_overrides_and_invalid_values(self):
        cases = []
        for cli in ("claude", "codex"):
            var = EFFORT_VAR[cli]
            default = DEFAULT_MODEL[cli]
            lowest = next(m for m, rank in RANKS[cli].items() if rank == 0)
            for effort in ("low", "medium", "high"):
                for mode in ("task", "review"):
                    cases.append((f"{cli} {mode} {effort}", cli, mode, (), {var: effort}, ("ok", default[mode], effort)))
                    cases.append((
                        f"{cli} {mode} {lowest} {effort}", cli, mode, (),
                        {var: effort, MODEL_VAR[cli]: lowest}, ("ok", lowest, effort),
                    ))
                adversarial = ("ok", default["adversarial"], effort) if effort != "low" else ("refused", ADVERSARIAL_REFUSAL)
                cases.append((f"{cli} adversarial {effort}", cli, "adversarial", (), {var: effort}, adversarial))
            for mode in MODES:
                for bad in ("xhigh", "max", "ultra", "HIGH", "minimal"):
                    cases.append((f"{cli} {mode} {bad}", cli, mode, (), {var: bad}, ("refused", EFFORT_REFUSAL)))
        self.run_table(cases)

    def test_low_effort_with_a_sota_model_in_adversarial_mode_is_refused(self):
        cases = [
            (f"{cli} sota low", cli, "adversarial", ("--sota",),
             {MODEL_VAR[cli]: next(m for m, rank in RANKS[cli].items() if rank == 3), EFFORT_VAR[cli]: "low"},
             ("refused", ADVERSARIAL_REFUSAL))
            for cli in ("claude", "codex")
        ]
        self.run_table(cases)

    def test_empty_model_and_effort_variables(self):
        # Claude and agy treat an empty variable as unset. Codex treats an empty one as a value.
        cases = []
        for mode in MODES:
            cases += [
                (f"claude {mode} empty model", "claude", mode, (), {"CLAUDE_MODEL": ""},
                 ("ok", DEFAULT_MODEL["claude"][mode], "medium")),
                (f"claude {mode} empty effort", "claude", mode, (), {"CLAUDE_EFFORT": ""},
                 ("ok", DEFAULT_MODEL["claude"][mode], "medium")),
                (f"agy {mode} empty model", "agy", mode, (), {"AGY_MODEL": ""},
                 ("ok", DEFAULT_MODEL["agy"][mode], None)),
                (f"codex {mode} empty model", "codex", mode, (), {"CODEX_MODEL": ""},
                 ("refused", UNKNOWN_REFUSAL)),
                (f"codex {mode} empty effort", "codex", mode, (), {"CODEX_EFFORT": ""},
                 ("refused", EFFORT_REFUSAL)),
            ]
        # An empty effort on an entry-level Claude model still gets that model's default.
        cases.append(("claude task empty effort lowest", "claude", "task", (),
                      {"CLAUDE_MODEL": "haiku", "CLAUDE_EFFORT": ""}, ("ok", "haiku", "low")))
        self.run_table(cases)


if __name__ == "__main__":
    unittest.main()
