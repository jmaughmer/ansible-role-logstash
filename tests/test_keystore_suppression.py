"""Execution-backed LS-21 Logstash keystore secret-suppression checks.

The replays execute the role's real task file with a temporary fake CLI and
temporary state.  They use ``ansible-playbook -vvv`` and never invoke Molecule,
Logstash, a live keystore, an API, or a service.
"""

import base64
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
KS_SECRET = "ls-entry-secret-canary"
KS_SALT = "ls21-raw-salt-canary"
STATE = {"salt": KS_SALT, "entries": {}}
STATE_RAW = json.dumps(STATE, sort_keys=True).encode("utf-8")
STATE_BASE64 = base64.b64encode(STATE_RAW).decode("ascii")


def walk_tasks(value):
    if isinstance(value, list):
        for item in value:
            yield from walk_tasks(item)
    elif isinstance(value, dict):
        if "name" in value:
            yield value
        for key, child in value.items():
            if key != "name":
                yield from walk_tasks(child)


FAKE_KEYSTORE = '''#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys

conf = Path(os.environ["LS_PATH_CONF"])
path = conf / "logstash.keystore"
log = conf / "keystore-invocations.jsonl"
args = sys.argv[1:]
operations = ("create", "list", "add", "remove")
operation = next((arg for arg in args if arg in operations), "")
index = args.index(operation) if operation else -1
key = args[index + 1] if operation in ("add", "remove") and index + 1 < len(args) else None
with log.open("a", encoding="utf-8") as stream:
    stream.write(json.dumps({"operation": operation, "key": key}) + "\\n")

if operation == "list":
    entries = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for name in sorted(entries):
        print(name)
elif operation == "create":
    path.write_text("{}", encoding="utf-8")
elif operation == "add":
    if os.environ.get("LS_FAIL_ADD") == "1":
        # Deliberately echo a credential on stderr.  The real task must censor
        # this error as well as its stdin and loop arguments.
        sys.stderr.write("ls-entry-secret-canary\\n")
        sys.exit(1)
    entries = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    entries[key] = sys.stdin.read()
    path.write_text(json.dumps(entries, sort_keys=True), encoding="utf-8")
elif operation == "remove":
    entries = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    entries.pop(key, None)
    path.write_text(json.dumps(entries, sort_keys=True), encoding="utf-8")
else:
    sys.exit(2)
'''


def run_playbook(root, play):
    playbook_path = Path(root) / "playbook.yml"
    playbook_path.write_text(yaml.safe_dump([play], sort_keys=False), encoding="utf-8")
    environment = os.environ.copy()
    environment.update(
        {
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_RETRY_FILES_ENABLED": "0",
            "ANSIBLE_LOCALHOST_WARNING": "False",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "False",
        }
    )
    return subprocess.run(
        [
            "ansible-playbook",
            "-i",
            "localhost,",
            "-vvv",
            "-c",
            "local",
            str(playbook_path),
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        env=environment,
    )


class KeystoreFixture:
    """Temporary keystore, recorded state, and fake CLI for the real tasks."""

    def __init__(self, root):
        self.root = Path(root)
        self.conf = self.root / "conf"
        self.home = self.root / "home"
        self.bin = self.home / "bin"
        self.bin.mkdir(parents=True)
        self.conf.mkdir()
        self.keystore = self.conf / "logstash.keystore"
        self.state = self.conf / ".ansible-keystore-state.json"
        self.cli = self.bin / "logstash-keystore"
        self.cli.write_text(FAKE_KEYSTORE, encoding="utf-8")
        self.cli.chmod(0o755)
        self.keystore.write_text("{}", encoding="utf-8")
        self.state.write_bytes(STATE_RAW)
        self.state_base64 = STATE_BASE64

        tasks = yaml.safe_load((ROOT / "tasks/keystore.yml").read_text())
        replay_tasks = []
        for original in tasks:
            task = copy.deepcopy(original)
            if task.get("name") == "Keystore | Ensure keystore permissions":
                # Avoid changing ownership on the temporary fixture.  The real
                # task remains covered by the static suppression checks.
                task = {
                    "name": task["name"],
                    "ansible.builtin.debug": {"msg": "mocked local permissions"},
                    "no_log": True,
                }
            elif task.get("name") == "Keystore | Record checksums":
                task["ansible.builtin.copy"].pop("owner", None)
                task["ansible.builtin.copy"].pop("group", None)
            replay_tasks.append(task)
        self.replay_tasks = self.root / "keystore-replay.yml"
        self.replay_tasks.write_text(
            yaml.safe_dump(replay_tasks, sort_keys=False), encoding="utf-8"
        )

    def run(self, no_log=False, fail_add=False):
        variables = {
            "logstash_home": str(self.home),
            "logstash_conf_dir": str(self.conf),
            "logstash_keystore_purge": False,
            "logstash_keystore_password": "",
            "logstash_keystore_allow_unprotected": False,
            "_ls_keystore_path": str(self.keystore),
            "_ls_keystore_state_file": str(self.state),
            "_ls_keystore_env": {
                "LS_PATH_CONF": str(self.conf),
                "LS_FAIL_ADD": "1" if fail_add else "0",
            },
            "_ls_keystore_desired": {"ls-entry": KS_SECRET},
        }
        if no_log is not None:
            variables["logstash_no_log"] = no_log
        fixture_vars = self.root / "fixture_vars.yml"
        fixture_vars.write_text(yaml.safe_dump(variables, sort_keys=False), encoding="utf-8")
        play = {
            "name": "LS-21 fake-CLI keystore secret-suppression replay",
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars_files": [str(ROOT / "defaults/main.yml"), str(fixture_vars)],
            "tasks": [
                {
                    "name": "Replay the real Logstash keystore tasks",
                    "ansible.builtin.include_tasks": str(self.replay_tasks),
                }
            ],
        }
        return run_playbook(self.root, play)

    def add_events(self):
        log = self.conf / "keystore-invocations.jsonl"
        if not log.exists():
            return []
        return [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if json.loads(line)["operation"] == "add"
        ]


class LS21SecretSuppressionReplayTests(unittest.TestCase):
    def assert_suppressed(self, result, expected_rc=0, state_fixture=None):
        output = result.stdout + result.stderr
        if expected_rc is None:
            self.assertNotEqual(result.returncode, 0, output)
        else:
            self.assertEqual(result.returncode, expected_rc, output)
        for canary in (KS_SECRET, KS_SALT, STATE_BASE64, STATE_RAW.decode("utf-8")):
            self.assertEqual(output.count(canary), 0, output)
        self.assertIn("censored", output.lower(), output)
        if state_fixture is not None:
            self.assertEqual(output.count(state_fixture.state_base64), 0, output)

    def test_verbose_false_replay_hides_entry_salt_and_state(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = KeystoreFixture(directory)
            result = fixture.run(no_log=False)
            self.assert_suppressed(result, state_fixture=fixture)
            self.assertEqual(len(fixture.add_events()), 1)
            entries = json.loads(fixture.keystore.read_text(encoding="utf-8"))
            self.assertEqual(entries["ls-entry"].rstrip("\n"), KS_SECRET)

    def test_default_replay_hides_entry_salt_and_state(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = KeystoreFixture(directory)
            result = fixture.run(no_log=None)
            self.assert_suppressed(result, state_fixture=fixture)
            self.assertEqual(len(fixture.add_events()), 1)

    def test_verbose_error_output_is_sanitized(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = KeystoreFixture(directory)
            result = fixture.run(no_log=False, fail_add=True)
            self.assert_suppressed(result, expected_rc=None, state_fixture=fixture)


class LS21StaticSuppressionTests(unittest.TestCase):
    def test_keystore_state_and_credential_tasks_are_unconditional(self):
        tasks = list(walk_tasks(yaml.safe_load((ROOT / "tasks/keystore.yml").read_text())))
        required = {
            "Keystore | Read keystore state",
            "Keystore | Refuse empty or corrupt state before reconciliation",
            "Keystore | Parse existing state without hiding malformed JSON",
            "Keystore | Load keystore state",
            "Keystore | Choose checksum salt",
            "Keystore | Compute checksums of desired entries",
            "Keystore | Work out keystore changes",
            "Keystore | Create keystore",
            "Keystore | List entries",
            "Keystore | Remove changed and unmanaged entries",
            "Keystore | Add new and changed entries",
            "Keystore | Record checksums",
            "Keystore | Flag restart for keystore changes",
        }
        names = {task.get("name") for task in tasks}
        self.assertTrue(required <= names, required - names)
        for task in tasks:
            self.assertIs(
                task.get("no_log"),
                True,
                "%s: %s" % (task.get("name"), task.get("no_log")),
            )

    def test_role_tasks_have_no_conditional_no_log(self):
        for path in (ROOT / "tasks").glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("logstash_no_log", text, str(path))
            for task in walk_tasks(yaml.safe_load(text)):
                if "no_log" in task:
                    self.assertIs(
                        task["no_log"],
                        True,
                        "%s: %s" % (path, task.get("name")),
                    )

    def test_credential_http_tasks_are_unconditional(self):
        for path in (ROOT / "tasks").glob("*.yml"):
            for task in walk_tasks(yaml.safe_load(path.read_text(encoding="utf-8"))):
                if "ansible.builtin.uri" in task:
                    self.assertIs(
                        task.get("no_log"),
                        True,
                        "%s: %s" % (path, task.get("name")),
                    )

    def test_molecule_defaults_and_credential_verification_are_safe(self):
        defaults = yaml.safe_load((ROOT / "defaults/main.yml").read_text())
        self.assertIs(defaults["logstash_no_log"], True)
        molecule = yaml.safe_load((ROOT / "molecule/default/molecule.yml").read_text())
        if "logstash_no_log:" in yaml.safe_dump(molecule):
            settings = []

            def find_settings(value):
                if isinstance(value, dict):
                    if "logstash_no_log" in value:
                        settings.append(value["logstash_no_log"])
                    for child in value.values():
                        find_settings(child)
                elif isinstance(value, list):
                    for child in value:
                        find_settings(child)
            find_settings(molecule)
            self.assertTrue(settings)
            self.assertTrue(all(value is True for value in settings))

        verify_path = ROOT / "molecule/default/verify.yml"
        for play in yaml.safe_load(verify_path.read_text(encoding="utf-8")):
            for task in walk_tasks(play.get("tasks", [])):
                self.assertIs(
                    task.get("no_log"),
                    True,
                    "%s: %s" % (verify_path.name, task.get("name")),
                )


if __name__ == "__main__":
    unittest.main()
