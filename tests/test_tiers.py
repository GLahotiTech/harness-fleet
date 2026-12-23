"""Table test of the model rules of the three launchers: which model and effort run, and what is refused.

The tables are written out here, not read from the scripts. Capability is a rank, 0 to 3 (lowest to
SOTA), so that the test does not depend on what the tiers are called. A fake bwrap records what the
CLI would have got.
"""

import json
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

# Runs a launcher's first two steps, parse_worker_args and select_model, without the rest of it. Arguments: the
# scripts directory and then the launcher's own. Stdin has the cases, each a CLI, a count and that many
# VAR=value, all ending in NUL. Prints status, stderr, model and effort of each case, ending in NUL too.
SELECT = r"""
set -euo pipefail
worker_script=$1/claude.sh out=$2
shift 2
source "${worker_script%/*}/worker_box.sh"
usage() { echo usage >&2; exit 2; }
parse_worker_args "$@"
while IFS= read -r -d '' cli; do
    IFS= read -r -d '' count
    vars=()
    for ((i = 0; i < count; i++)); do IFS= read -r -d '' "vars[i]"; done
    # In the background, because "( ... ) || status=$?" would switch off errexit inside.
    (
        worker_name=$cli.sh
        (( ! count )) || export "${vars[@]}"
        select_model "$cli"
        printf '%s\0%s\0' "$model" "$effort" >"$out/chosen"
    ) 2>"$out/stderr" &
    status=0
    wait "$!" || status=$?
    printf '%s\0%s\0' "$status" "$(<"$out/stderr")"
    if (( status )); then printf '\0\0'; else cat "$out/chosen"; fi
done
"""

# Model -> rank: 0 lowest, 1, 2, 3 SOTA (needs --sota).
RANKS = {
    "claude": {"haiku": 0, "sonnet": 1, "opus": 2, "fable": 3},
    "codex": {"gpt-6-luna": 0, "gpt-6.1-terra": 1, "gpt-6.2-sol": 2, "gpt-6.3-astra": 3},
    "agy": {
        "gemini-helium-low": 0,
        "gemini-helium-medium": 1,
        "gemini-helium-high": 1,
        "claude-sonnet-5-5-low": 1,
        "claude-sonnet-5-5-medium": 1,
        "claude-sonnet-5-5-high": 1,
        "gemini-4-neon-low": 2,
        "gemini-4-neon-medium": 2,
        "gemini-4-neon-high": 2,
        "claude-opus-5-5-low": 2,
        "claude-opus-5-5-medium": 2,
        "claude-opus-5-5-high": 2,
        "gemini-4-carbon-low": 3,
        "gemini-4-carbon-medium": 3,
        "gemini-4-carbon-high": 3,
    },
}
DEFAULT_MODEL = {
    "claude": {"task": "sonnet", "review": "sonnet", "adversarial": "opus"},
    "codex": {"task": "gpt-6.1-terra", "review": "gpt-6.1-terra", "adversarial": "gpt-6.2-sol"},
    "agy": {
        "task": "gemini-helium-medium",
        "review": "gemini-helium-medium",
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
    return "ok", "medium"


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
        (self.tree / "feature.txt").write_text("feature\n")
        self.git("add", "feature.txt", cwd=self.tree)
        self.git("commit", "-qm", "Feature", cwd=self.tree)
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

    def select_table(self, cases):
        """Like run_table, but only the model selection that every launcher starts with. The launches in the
        other tests show that a launcher passes on what was selected."""
        groups = {}
        for case in cases:
            groups.setdefault((case[2], case[3]), []).append(case)

        def select(group):
            (mode, flags), members = group
            fields = [f for c in members for f in (c[1], str(len(c[4])), *(f"{k}={v}" for k, v in c[4].items()))]
            with tempfile.TemporaryDirectory(dir=self.scratch) as out:
                args = [mode, self.tree, *([self.brief] if mode == "task" else []), *flags]
                return subprocess.run(
                    ["bash", "-c", SELECT, "bash", self.setup / "scripts", out, *args], cwd=self.repo, env=self.env,
                    input="".join(f + "\0" for f in fields), text=True, capture_output=True,
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(select, groups.items()))
        for members, result in zip(groups.values(), results):
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            fields = result.stdout.split("\0")
            self.assertEqual(len(fields), 4 * len(members) + 1)
            for i, (label, cli, _, _, _, expected) in enumerate(members):
                status, stderr, model, effort = fields[4 * i:4 * i + 4]
                with self.subTest(label):
                    if expected[0] == "ok":
                        self.assertEqual(status, "0", stderr)
                        # agy has no effort option: its launcher passes only the model.
                        self.assertEqual((model, None if cli == "agy" else effort), expected[1:])
                    else:
                        self.assertEqual(status, "2", stderr)
                        self.assertRegex(stderr, expected[1])
                        self.assertEqual(len(stderr.splitlines()), 1, stderr)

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
        self.assertEqual(len(cases), (4 + 4 + 15) * 3 * 2)
        self.select_table(cases)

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
        self.select_table(cases)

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
                    refusal = r"needs an explicit --effort xhigh" if bad == "xhigh" else EFFORT_REFUSAL
                    cases.append((f"{cli} {mode} {bad}", cli, mode, (), {var: bad}, ("refused", refusal)))
        self.select_table(cases)

    def test_low_effort_with_a_sota_model_in_adversarial_mode_is_refused(self):
        cases = [
            (f"{cli} sota low", cli, "adversarial", ("--sota",),
             {MODEL_VAR[cli]: next(m for m, rank in RANKS[cli].items() if rank == 3), EFFORT_VAR[cli]: "low"},
             ("refused", ADVERSARIAL_REFUSAL))
            for cli in ("claude", "codex")
        ]
        self.select_table(cases)

    def test_empty_model_and_effort_variables(self):
        # An empty variable means "not set" for all three CLIs.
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
                 ("ok", DEFAULT_MODEL["codex"][mode], "medium")),
                (f"codex {mode} empty effort", "codex", mode, (), {"CODEX_EFFORT": ""},
                 ("ok", DEFAULT_MODEL["codex"][mode], "medium")),
            ]
        cases.append(("claude task empty effort lowest", "claude", "task", (),
                      {"CLAUDE_MODEL": "haiku", "CLAUDE_EFFORT": ""}, ("ok", "haiku", "medium")))
        self.run_table(cases)

    # ---- scenario 3: project lines ----

    def commit_tiers(self, text, cwd=None, branch=None):
        cwd = cwd or self.repo
        if branch:
            self.git("checkout", "-qb", branch, cwd=cwd)
        (cwd / ".fleet").mkdir(exist_ok=True)
        (cwd / ".fleet/tiers").write_text(text)
        self.git("add", ".fleet/tiers", cwd=cwd)
        self.git("commit", "-qm", "tiers", cwd=cwd)

    PROJECT_LINES = (
        "# comment\n\n"
        "[claude]\n"
        "general = newmodel haiku\n"
        "expert =\n"
        "[codex]\n"
        "efforts = low high\n"
        "general=gpt-new:high gpt-other\n"
        "[agy]\n"
        "expert = gemini-helium:high claude-opus-5-5:high,xhigh\n"
    )

    def test_a_project_line_replaces_the_list_of_its_tier(self):
        self.commit_tiers(self.PROJECT_LINES)
        self.run_table([
            ("new default", "claude", "review", (), {}, ("ok", "newmodel", "medium")),
            ("replaced", "claude", "review", (), {"CLAUDE_MODEL": "sonnet"}, ("refused", UNKNOWN_REFUSAL)),
            ("moved", "claude", "review", (), {"CLAUDE_MODEL": "haiku"}, ("ok", "haiku", "medium")),
            ("the tier it left has the effort nobody moved", "claude", "review", ("--tier", "entry"), {},
             ("refused", r"No entry model for claude")),
            ("emptied tier", "claude", "adversarial", (), {}, ("refused", r"No expert model for claude")),
            ("its model", "claude", "review", (), {"CLAUDE_MODEL": "opus"}, ("refused", UNKNOWN_REFUSAL)),
            ("other tier stays", "codex", "adversarial", (), {}, ("ok", "gpt-6.2-sol", "medium")),
            ("only effort", "codex", "review", (), {}, ("ok", "gpt-new", "high")),
            ("not its effort", "codex", "review", ("--effort", "low"), {},
             ("refused", r"gpt-new of codex may not run at low effort \(allowed: high\)")),
            ("section efforts, no medium", "codex", "review", ("--model", "gpt-other"), {}, ("ok", "gpt-other", "high")),
            ("one effort moved", "agy", "review", ("--model", "gemini-helium-high", "--tier", "expert"), {},
             ("ok", "gemini-helium-high", None)),
            ("the other effort stayed", "agy", "review", (), {}, ("ok", "gemini-helium-medium", None)),
            ("moved away", "agy", "review", ("--tier", "general", "--model", "gemini-helium", "--effort", "high"), {},
             ("refused", r"at high effort is expert, which contradicts --tier general")),
        ])

    def test_xhigh_runs_only_when_the_effort_option_asks_for_it(self):
        self.commit_tiers("[codex]\nentry = gpt-top:xhigh\n[agy]\nexpert = gemini-4-neon:medium,xhigh\n")
        quota = {"WORKER_QUOTA_MIN": "3"}
        explicit = r"xhigh needs an explicit --effort xhigh"
        self.run_table([
            ("claude", "claude", "review", ("--effort", "xhigh"), {}, ("ok", "sonnet", "xhigh")),
            ("attack", "claude", "adversarial", ("--effort", "xhigh"), {}, ("ok", "opus", "xhigh")),
            ("agy", "agy", "review", ("--model", "gemini-4-neon", "--effort", "xhigh"), {},
             ("ok", "gemini-4-neon-xhigh", None)),
            ("full name and option", "agy", "review", ("--model", "gemini-4-neon-xhigh", "--effort", "xhigh"), {},
             ("ok", "gemini-4-neon-xhigh", None)),
            ("full name alone", "agy", "review", ("--model", "gemini-4-neon-xhigh"), quota, ("refused", explicit)),
            ("variable", "agy", "review", (), quota | {"AGY_MODEL": "gemini-4-neon-xhigh"}, ("refused", explicit)),
            ("not offered", "claude", "review", ("--model", "haiku", "--effort", "xhigh"), quota,
             ("refused", r"haiku of claude may not run at xhigh")),
            ("never by default", "codex", "review", ("--tier", "entry"), quota,
             ("refused", r"has no effort that this run may choose \(allowed: xhigh\)")),
            ("strict", "claude", "review", ("--strict", "--effort", "xhigh"), {}, ("ok", "opus", "xhigh")),
            ("strict default is high", "codex", "review", ("--strict",), {}, ("ok", "gpt-6.2-sol", "high")),
        ])
        status, stderr, started, *_ = self.launch("agy", "review", "--strict", **quota)
        self.assertEqual((status, started), (2, False), stderr)
        self.assertIn("has no effort that this run may choose (allowed: medium xhigh)", stderr)

    def test_models_check_compares_the_list_with_the_clis(self):
        def check():
            result = self.run_command(self.setup / "bin/fleet", "models", "--check", check=False)
            return result.returncode, result.stdout.splitlines()

        efforts = [{"effort": e} for e in ("low", "medium", "high", "xhigh")]
        models = [{"slug": m, "supported_reasoning_levels": efforts} for m in (*RANKS["codex"], "gpt-new")] + [{"slug": "gpt-plain", "supported_reasoning_levels": None}]
        agy = [m for m in RANKS["agy"]] + ["gemini-helium-xhigh", "gemini-4-neon-xhigh", "gemini-pro-orchestrator"]
        (self.bin / "codex").write_text(f"#!/bin/sh\n[ \"$*\" = 'debug models' ] && echo '{json.dumps({'models': models})}'\n")
        (self.bin / "agy").write_text("#!/bin/sh\necho Fetching >&2\nprintf '%s\\tName\\n' " + " ".join(agy) + "\n")
        unknown = "claude: cannot be checked, Claude Code has no command that lists its models"
        self.assertEqual(check(), (0, [
            unknown, "codex: every listed model and effort is offered", "codex: offered but not listed: gpt-new",
            "agy: every listed model and effort is offered"]))
        self.commit_tiers("[agy]\nexpert = gemini-4-neon:high,xhigh gemini-gone:high\n[codex]\nentry = gpt-new\n")
        self.assertEqual(check(), (1, [
            unknown, "codex: every listed model and effort is offered", "codex: offered but not listed: gpt-6-luna",
            "agy: NOT OFFERED: gemini-gone at high (expert)", "agy: offered but not listed: claude-opus-5-5"]))
        for cli in ("codex", "agy"):
            (self.bin / cli).write_text("#!/bin/sh\nexit 1\n")
        code, lines = check()
        self.assertEqual(code, 2)
        self.assertIn("agy: could not be asked", lines[-1])

    def test_one_model_in_two_tiers(self):
        self.run_table([
            ("medium by default", "agy", "review", ("--model", "gemini-helium"), {}, ("ok", "gemini-helium-medium", None)),
            ("the tier decides", "agy", "review", ("--model", "gemini-helium", "--tier", "entry"), {},
             ("ok", "gemini-helium-low", None)),
            ("the effort decides", "agy", "adversarial", ("--model", "gemini-helium-high"), {},
             ("refused", ADVERSARIAL_REFUSAL)),
        ])
        self.assertIn("tier entry", self.launch("agy", "review", "--model", "gemini-helium", "--effort", "low")[1])
        self.commit_tiers("[agy]\ngeneral = gemini-4-neon:low,medium\nexpert = gemini-4-neon:high\nsota = gemini-x:medium\nentry = gemini-x:low\n")
        self.run_table([
            ("attack takes the Expert effort", "agy", "adversarial", ("--model", "gemini-4-neon"), {},
             ("ok", "gemini-4-neon-high", None)),
            ("review takes medium", "agy", "review", ("--model", "gemini-4-neon"), {}, ("ok", "gemini-4-neon-medium", None)),
            ("not the SOTA effort", "agy", "review", ("--model", "gemini-x"), {}, ("ok", "gemini-x-low", None)),
            ("attack with only a SOTA effort", "agy", "adversarial", ("--model", "gemini-x"), {}, ("refused", SOTA_REFUSAL)),
        ])

    def test_the_same_lines_on_a_task_branch_change_nothing(self):
        self.commit_tiers(self.PROJECT_LINES, cwd=self.tree)
        self.run_table([
            ("sonnet", "claude", "review", (), {}, ("ok", "sonnet", "medium")),
            ("opus", "claude", "review", (), {"CLAUDE_MODEL": "opus"}, ("ok", "opus", "medium")),
        ])

    def test_the_same_lines_on_the_branch_checked_out_in_the_primary_checkout_change_nothing(self):
        # No remote: the default branch is the local main, not the branch that is checked out.
        self.commit_tiers(self.PROJECT_LINES, branch="feature")
        self.assertEqual(self.git("branch", "--show-current"), "feature")
        self.run_table([
            ("sonnet", "claude", "review", (), {}, ("ok", "sonnet", "medium")),
            ("opus", "claude", "review", (), {"CLAUDE_MODEL": "opus"}, ("ok", "opus", "medium")),
        ])

    def test_a_broken_line_is_refused_with_its_number(self):
        for text, number, word in (
            ("# one\n[claude]\nbogus = x\n", 3, "unknown tier"),
            ("\n\nclaude sonnet\n", 3, "expected"),
            ("claude x claude general -\n", 1, "expected"),
            ("general = a\n", 1, "before a"),
            ("[claude]\ngeneral = a a\n", 2, "listed twice"),
            ("[claude]\ngeneral = a\nexpert = a:high\n", 3, "listed twice"),
            ("[claude]\ngeneral = a\ngeneral = b\n", 3, "there twice"),
            ("[claude]\n[codex]\n[claude]\n", 3, "there twice"),
            ("[claude]\ngeneral = gpt-9\n", 2, "does not run"),
            ("[agy]\ngeneral = mystery\n", 2, "does not run"),
            ("[agy]\ngeneral = gemini-x-high\n", 2, "without its effort"),
            ("[agy]\nsota = gemini-pro-orchestrator\n", 2, "orchestrator"),
            ("[codex]\ngeneral = a:max\n", 2, "unknown effort"),
            ("[codex]\ngeneral = a:\n", 2, "no efforts"),
            ("[codex]\ngeneral = a:low,,high\n", 2, "invalid efforts"),
            ("[codex]\ngeneral = a:h*\n", 2, "invalid efforts"),
            ("[codex]\ngeneral = a:low,low\n", 2, "given twice"),
            ("[codex]\nefforts =\n", 2, "no efforts"),
            ("[codex]\nefforts = low\n", 2, "only to the tiers of its own section"),
            ("[cursor]\n", 1, "unknown CLI"),
        ):
            with self.subTest(text):
                self.git("checkout", "-q", "main") if self.git("branch", "--show-current") != "main" else None
                self.commit_tiers(text)
                status, stderr, started, _, _ = self.launch("claude", "review")
                self.assertEqual(status, 2, stderr)
                self.assertFalse(started)
                self.assertIn(f"line {number}: ", stderr)
                self.assertIn(word, stderr)
                self.git("reset", "-q", "--hard", "HEAD~1")

    def test_a_link_or_a_large_or_binary_file_is_refused(self):
        for label, data, word in (("binary", b"[claude]\ngeneral = a\0\n", "NUL"), ("large", b"#" * 32769, "32 KiB")):
            with self.subTest(label):
                (self.repo / ".fleet").mkdir(exist_ok=True)
                (self.repo / ".fleet/tiers").write_bytes(data)
                self.git("add", ".fleet/tiers")
                self.git("commit", "-qm", label)
                status, stderr, started, _, _ = self.launch("claude", "review")
                self.assertEqual(status, 2, stderr)
                self.assertIn(word, stderr)
                self.assertFalse(started)
                self.git("reset", "-q", "--hard", "HEAD~1")
        (self.repo / ".fleet").mkdir(exist_ok=True)
        (self.repo / ".fleet/tiers").symlink_to("../tracked.txt")
        self.git("add", ".fleet/tiers")
        self.git("commit", "-qm", "link")
        status, stderr, started, _, _ = self.launch("claude", "review")
        self.assertEqual(status, 2, stderr)
        self.assertIn("regular file", stderr)

    def test_no_default_branch_stops_a_project_with_settings_and_not_one_without(self):
        self.git("branch", "-m", "main", "work")
        status, stderr, started, model, _ = self.launch("claude", "review", "--base", "work")
        self.assertEqual((status, model), (0, "sonnet"), stderr)
        status, stderr, started, _, _ = self.launch("claude", "review")
        self.assertEqual(status, 2)
        self.assertIn("No default branch", stderr)
        # The primary checkout counts too, not only the worktree.
        (self.repo / ".fleet").mkdir()
        (self.repo / ".fleet/tiers").write_text("")
        status, stderr, started, _, _ = self.launch("claude", "task", "--read-only")
        self.assertEqual((status, started), (2, False), stderr)
        self.assertIn("no default branch to read them from", stderr)
        (self.repo / ".fleet/tiers").unlink()
        (self.tree / ".fleet").mkdir()
        (self.tree / ".fleet/config").write_text("")
        status, stderr, started, _, _ = self.launch("claude", "review", "--base", "work")
        self.assertEqual(status, 2)
        self.assertIn("no default branch to read them from", stderr)
        self.assertFalse(started)

    def test_the_model_name_rule_keeps_codex_toml_safe(self):
        self.commit_tiers("[codex]\ngeneral = my.model_1-x\n")
        status, stderr, started, model, _ = self.launch("codex", "task", CODEX_MODEL="my.model_1-x")
        self.assertEqual((status, model), (0, "my.model_1-x"), stderr)
        for name in ('x"\nsandbox_mode = "off', "-x", 'q"', "x\\y", "é", "a/b"):
            with self.subTest(name):
                self.commit_tiers(f"[codex]\ngeneral = {name}\n")
                status, stderr, started, _, _ = self.launch("codex", "task")
                self.assertEqual(status, 2, stderr)
                self.assertFalse(started)
                self.git("reset", "-q", "--hard", "HEAD~1")
            with self.subTest("env " + name):
                status, stderr, started, _, _ = self.launch("codex", "task", CODEX_MODEL=name)
                self.assertEqual(status, 2, stderr)
                self.assertRegex(stderr, UNKNOWN_REFUSAL)
                self.assertFalse(started)

    # ---- scenario 4: --tier and --effort ----

    def test_tier_and_effort_pick_the_model_and_effort(self):
        by_tier = {
            "claude": {"entry": "haiku", "general": "sonnet", "expert": "opus", "sota": "fable"},
            "codex": {"entry": "gpt-6-luna", "general": "gpt-6.1-terra", "expert": "gpt-6.2-sol", "sota": "gpt-6.3-astra"},
        }
        agy = {
            "entry": {"": "gemini-helium-low", "low": "gemini-helium-low"},
            "general": {"": "gemini-helium-medium", "medium": "gemini-helium-medium",
                        "high": "gemini-helium-high"},
            "expert": {"": "gemini-4-neon-medium", "medium": "gemini-4-neon-medium",
                       "high": "gemini-4-neon-high", "low": "gemini-4-neon-low"},
            "sota": {"": "gemini-4-carbon-medium", "medium": "gemini-4-carbon-medium",
                     "high": "gemini-4-carbon-high", "low": "gemini-4-carbon-low"},
        }
        cases = []
        for mode in MODES:
            for tier in ("entry", "general", "expert", "sota"):
                ok_tier = mode != "adversarial" or tier in ("expert", "sota")
                for cli in ("claude", "codex"):
                    for effort in ("", "low", "medium", "high"):
                        flags = ("--tier", tier, "--sota") + (("--effort", effort) if effort else ())
                        label = f"{cli} {mode} {tier} {effort}"
                        if not ok_tier:
                            cases.append((label, cli, mode, flags, {}, ("refused", ADVERSARIAL_REFUSAL)))
                        elif mode == "adversarial" and effort == "low":
                            cases.append((label, cli, mode, flags, {}, ("refused", ADVERSARIAL_REFUSAL)))
                        else:
                            cases.append((label, cli, mode, flags, {}, ("ok", by_tier[cli][tier], effort or "medium")))
                for effort in ("", "low", "medium", "high"):
                    flags = ("--tier", tier, "--sota") + (("--effort", effort) if effort else ())
                    label = f"agy {mode} {tier} {effort}"
                    if not ok_tier or (mode == "adversarial" and effort == "low"):
                        cases.append((label, "agy", mode, flags, {}, ("refused", ADVERSARIAL_REFUSAL)))
                    elif effort in agy[tier]:
                        cases.append((label, "agy", mode, flags, {}, ("ok", agy[tier][effort], None)))
                    else:
                        cases.append((label, "agy", mode, flags, {}, ("refused", r"of agy may not run at")))
        self.select_table(cases)

    def test_attack_defaults_to_expert_and_the_option_wins_over_the_variable(self):
        self.run_table([
            ("attack default", "claude", "adversarial", (), {}, ("ok", "opus", "medium")),
            ("review default", "claude", "review", (), {}, ("ok", "sonnet", "medium")),
            ("option wins", "claude", "review", ("--effort", "high"), {"CLAUDE_EFFORT": "low"}, ("ok", "sonnet", "high")),
            ("variable", "codex", "review", (), {"CODEX_EFFORT": "high"}, ("ok", "gpt-6.1-terra", "high")),
            ("bad variable ignored when option given", "codex", "review", ("--effort", "low"),
             {"CODEX_EFFORT": "max"}, ("ok", "gpt-6.1-terra", "low")),
            ("agy model name, no option", "agy", "review", (), {"AGY_MODEL": "claude-sonnet-5-5-high"},
             ("ok", "claude-sonnet-5-5-high", None)),
            ("agy family stays", "agy", "review", ("--effort", "high"), {"AGY_MODEL": "claude-sonnet-5-5-medium"},
             ("refused", r"contradicts --effort")),
        ])

    def test_the_model_option_in_each_launcher_and_mode(self):
        cases = []
        for mode in MODES:
            cases += [
                (f"claude {mode}", "claude", mode, ("--model", "opus"), {}, ("ok", "opus", "medium")),
                (f"codex {mode}", "codex", mode, ("--model", "gpt-6.2-sol"), {}, ("ok", "gpt-6.2-sol", "medium")),
                (f"agy {mode}", "agy", mode, ("--model", "claude-opus-5-5-high"), {},
                 ("ok", "claude-opus-5-5-high", None)),
            ]
        self.run_table(cases)

    def test_the_model_option_wins_over_the_variable_and_follows_the_same_rules(self):
        quota = {"WORKER_QUOTA_MIN": "3"}
        self.run_table([
            ("valid variable", "claude", "review", ("--model", "haiku"), {"CLAUDE_MODEL": "opus"},
             ("ok", "haiku", "medium")),
            ("unknown variable", "codex", "task", ("--model", "gpt-6-luna"), {"CODEX_MODEL": "no-such"},
             ("ok", "gpt-6-luna", "medium")),
            ("other family variable", "agy", "review", ("--model", "claude-sonnet-5-5-medium"),
             {"AGY_MODEL": "gemini-4-neon-low"}, ("ok", "claude-sonnet-5-5-medium", None)),
            ("last one wins", "claude", "review", ("--model", "opus", "--model", "haiku"), {},
             ("ok", "haiku", "medium")),
            ("matching tier", "claude", "review", ("--tier", "expert", "--model", "opus"), {},
             ("ok", "opus", "medium")),
            ("sota allowed", "claude", "review", ("--model", "fable", "--sota"), {}, ("ok", "fable", "medium")),
            ("orchestrator", "agy", "adversarial", ("--model", "gemini-pro-orchestrator-neon", "--sota"), quota,
             ("refused", r"Unknown or disallowed --model")),
            ("unknown", "claude", "review", ("--model", "no-such"), quota,
             ("refused", r"Unknown or disallowed --model: no-such")),
            ("other CLI's model", "claude", "review", ("--model", "gpt-6.2-sol"), quota,
             ("refused", r"Unknown or disallowed --model")),
            ("tier contradicts", "claude", "review", ("--tier", "expert", "--model", "sonnet"), quota,
             ("refused", r"--model sonnet is general, which contradicts --tier expert")),
            ("sota", "claude", "review", ("--model", "fable"), quota, ("refused", SOTA_REFUSAL)),
            ("attack general", "claude", "adversarial", ("--model", "sonnet"), quota,
             ("refused", ADVERSARIAL_REFUSAL)),
            ("attack low model", "agy", "adversarial", ("--model", "gemini-4-neon-low"), quota,
             ("refused", ADVERSARIAL_REFUSAL)),
            ("agy effort contradicts", "agy", "review",
             ("--model", "claude-sonnet-5-5-medium", "--effort", "high"), quota,
             ("refused", r"--model claude-sonnet-5-5-medium has effort medium, which contradicts")),
            ("strict agy", "agy", "review", ("--strict", "--model", "claude-opus-5-5-high"), {},
             ("ok", "claude-opus-5-5-high", None)),
            ("strict claude", "claude", "review", ("--strict", "--model", "opus"), {"CLAUDE_MODEL": "sonnet"},
             ("ok", "opus", "high")),
        ])
        status, stderr, *_ = self.launch("agy", "review", "--strict", "--model", "claude-opus-5-5-high")
        self.assertIn("yet: fleet review codex --strict, fleet review agy --model gemini-4-neon --strict", stderr)
        for cli, model, pattern in (
            ("claude", "sonnet", r"needs an Expert model: --model sonnet is general"),
            ("agy", "claude-opus-5-5-medium", r"needs high effort: --model claude-opus-5-5-medium"),
        ):
            status, stderr, started, *_ = self.launch(cli, "review", "--strict", "--model", model)
            self.assertEqual((status, started), (2, False), stderr)
            self.assertRegex(stderr, pattern)

    def test_an_agy_name_without_the_effort_gets_it_added(self):
        quota = {"WORKER_QUOTA_MIN": "3"}
        cases = []
        for name in ("gemini-4-neon", "claude-opus-5-5"):
            cases += [
                (f"{name} default", "agy", "review", ("--model", name), {}, ("ok", f"{name}-medium", None)),
                (f"{name} variable", "agy", "task", (), {"AGY_MODEL": name}, ("ok", f"{name}-medium", None)),
                (f"{name} high", "agy", "adversarial", ("--model", name, "--effort", "high"), {},
                 ("ok", f"{name}-high", None)),
            ]
        cases += [
            ("general", "agy", "review", ("--model", "claude-sonnet-5-5", "--effort", "high"), {},
             ("ok", "claude-sonnet-5-5-high", None)),
            ("option wins", "agy", "review", ("--model", "claude-sonnet-5-5"), {"AGY_MODEL": "gemini-4-neon-low"},
             ("ok", "claude-sonnet-5-5-medium", None)),
            ("tier contradicts", "agy", "review", ("--tier", "general", "--model", "gemini-4-neon"), quota,
             ("refused", r"contradicts --tier general")),
            ("sota", "agy", "review", ("--model", "gemini-4-carbon"), quota, ("refused", SOTA_REFUSAL)),
            ("attack low", "agy", "adversarial", ("--model", "gemini-4-neon", "--effort", "low"), quota,
             ("refused", ADVERSARIAL_REFUSAL)),
            ("unknown", "agy", "review", ("--model", "gemini-9"), quota,
             ("refused", r"Unknown or disallowed --model: gemini-9$")),
            ("unknown variable", "agy", "review", ("--effort", "low"), quota | {"AGY_MODEL": "gemini-9"},
             ("refused", r"Unknown or disallowed AGY_MODEL: gemini-9$")),
            ("suffix is not added twice", "agy", "review", ("--model", "gemini-9-high"), quota,
             ("refused", r"Unknown or disallowed --model: gemini-9-high$")),
            ("claude adds nothing", "claude", "review", ("--model", "op", "--effort", "high"), quota,
             ("refused", r"Unknown or disallowed --model: op$")),
        ]
        self.select_table(cases)
        # Through the launcher, which also shows that the joined name is what agy gets. A strict review adds high.
        self.run_table([
            ("option", "agy", "review", ("--model", "gemini-4-neon", "--effort", "high"), {},
             ("ok", "gemini-4-neon-high", None)),
            ("strict option", "agy", "review", ("--strict", "--model", "claude-opus-5-5"), {},
             ("ok", "claude-opus-5-5-high", None)),
            ("strict variable", "agy", "review", ("--strict",), {"AGY_MODEL": "gemini-4-neon"},
             ("ok", "gemini-4-neon-high", None)),
        ])
        status, stderr, started, *_ = self.launch("agy", "review", "--strict", "--model", "claude-sonnet-5-5")
        self.assertEqual((status, started), (2, False), stderr)
        self.assertIn("needs an Expert model: --model claude-sonnet-5-5 is general", stderr)

    def test_the_model_option_needs_a_value(self):
        for flags in (("--model",), ("--model", ""), ("--model", "--sota")):
            for mode in ("task", "review"):
                status, stderr, started, *_ = self.launch("claude", mode, *flags)
                self.assertEqual((status, started), (2, False), (flags, stderr))

    def test_the_session_effort_that_claude_code_sets_is_ignored(self):
        inside = {"CLAUDECODE": "1", "CLAUDE_EFFORT": "max"}
        self.run_table([
            ("default", "claude", "review", (), inside, ("ok", "sonnet", "medium")),
            ("option", "claude", "review", ("--effort", "low"), inside, ("ok", "sonnet", "low")),
            ("strict", "claude", "review", ("--strict",), inside, ("ok", "opus", "high")),
            ("outside", "claude", "review", (), {"CLAUDE_EFFORT": "max"}, ("refused", "Invalid CLAUDE_EFFORT")),
        ])
        self.assertIn("ignoring CLAUDE_EFFORT", self.launch("claude", "review", **inside)[1])
        self.assertNotIn("ignoring", self.launch("claude", "review", "--effort", "low", **inside)[1])

    def test_refusals_come_before_any_quota_query(self):
        # A quota query would add a second stderr line (the fake CLIs fail), and run_table counts lines.
        quota = {"WORKER_QUOTA_MIN": "3"}
        cases = [
            ("sota without --sota", "claude", "review", ("--tier", "sota"), quota, ("refused", SOTA_REFUSAL)),
            ("sota agy", "agy", "review", ("--tier", "sota"), quota, ("refused", SOTA_REFUSAL)),
            ("tier contradicts model", "claude", "review", ("--tier", "expert"), quota | {"CLAUDE_MODEL": "sonnet"},
             ("refused", r"contradicts --tier expert")),
            ("tier contradicts agy model", "agy", "review", ("--tier", "general"), quota | {"AGY_MODEL": "gemini-4-neon-low"},
             ("refused", r"contradicts --tier general")),
            ("attack general", "codex", "adversarial", ("--tier", "general"), quota, ("refused", ADVERSARIAL_REFUSAL)),
            ("attack entry agy", "agy", "adversarial", ("--tier", "entry"), quota, ("refused", ADVERSARIAL_REFUSAL)),
            ("attack low", "claude", "adversarial", ("--effort", "low"), quota, ("refused", ADVERSARIAL_REFUSAL)),
            ("attack low agy", "agy", "adversarial", ("--effort", "low"), quota, ("refused", ADVERSARIAL_REFUSAL)),
            ("bad tier", "claude", "review", ("--tier", "huge"), quota, ("refused", r"Invalid --tier")),
            ("bad effort", "claude", "review", ("--effort", "max"), quota, ("refused", r"Invalid --effort")),
            ("agy no such effort", "agy", "review", ("--tier", "entry", "--effort", "high"), quota,
             ("refused", r"gemini-helium of agy may not run at high")),
        ]
        self.run_table(cases)

    def test_the_run_names_cli_model_tier_and_effort(self):
        status, stderr, *_ = self.launch("codex", "review", "--tier", "expert", "--effort", "high")
        self.assertEqual(status, 0, stderr)
        self.assertIn("codex.sh: model gpt-6.2-sol, tier expert, effort high", stderr.splitlines())

    def test_the_agy_quota_pool_follows_the_registry_family(self):
        self.commit_tiers("[agy]\nentry = gemini-x:low claude-y:low\n")
        bin_log = self.scratch / "quota-args"
        agy = self.bin / "agy"
        agy.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >>'{bin_log}'\n"
                       "echo '{\"command\":{\"data\":{\"groups\":[{\"name\":\"Gemini Models\",\"buckets\":"
                       "[{\"window\":\"w\",\"remaining_fraction\":0.01}]},{\"name\":\"Claude and GPT\",\"buckets\":"
                       "[{\"window\":\"w\",\"remaining_fraction\":0.9}]}]}}}'\n")
        for model, code in (("gemini-x-low", 2), ("claude-y-low", 0)):
            status, stderr, *_ = self.launch("agy", "review", AGY_MODEL=model, WORKER_QUOTA_MIN="3")
            self.assertEqual(status, code, (model, stderr))
        # --model decides the pool, not the variable it overrides.
        status, stderr, *_ = self.launch("agy", "review", "--model", "claude-y-low",
                                         AGY_MODEL="gemini-x-low", WORKER_QUOTA_MIN="3")
        self.assertEqual(status, 0, stderr)


if __name__ == "__main__":
    unittest.main()
