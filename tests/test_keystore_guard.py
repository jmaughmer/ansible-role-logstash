"""Offline guard-prefix fixtures for corrupt Logstash keystore state."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
GUARD_NAME = "Keystore | Refuse empty or corrupt state before reconciliation"


class KeystoreGuardPrefixTest(unittest.TestCase):
    """Run the real guard prefix with only temporary files and a mock CLI."""

    def run_guard(self, keystore_exists, state_content):
        tasks = yaml.safe_load((ROOT / "tasks/keystore.yml").read_text())
        guard_index = next(
            index for index, task in enumerate(tasks) if task.get("name") == GUARD_NAME
        )
        # Stop at the guard, then use a mock executable as a CLI sentinel. Thus
        # a passing guard proves that the sentinel ran; a failing guard proves
        # that no keystore command could have run afterward.
        prefix = tasks[: guard_index + 1]

        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp)
            keystore = fixture / "logstash.keystore"
            state = fixture / ".ansible-keystore-state.json"
            cli_log = fixture / "keystore-cli.log"
            mock_cli = fixture / "logstash-keystore"
            if keystore_exists:
                keystore.write_text("mock keystore")
            if state_content is not None:
                state.write_text(state_content)
            mock_cli.write_text(
                "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$FIXTURE_CLI_LOG\"\n"
            )
            mock_cli.chmod(0o755)

            sentinel = {
                "name": "Fixture | keystore CLI sentinel",
                "ansible.builtin.command": {
                    "argv": [str(mock_cli), "list"]
                },
                "environment": {"FIXTURE_CLI_LOG": str(cli_log)},
                "changed_when": False,
            }
            playbook = [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "_ls_keystore_path": str(keystore),
                        "_ls_keystore_state_file": str(state),
                    },
                    "tasks": prefix + [sentinel],
                }
            ]
            playbook_path = fixture / "playbook.yml"
            playbook_path.write_text(yaml.safe_dump(playbook, sort_keys=False))
            env = os.environ.copy()
            env.update(
                {
                    "ANSIBLE_NOCOLOR": "1",
                    "ANSIBLE_RETRY_FILES_ENABLED": "False",
                    "ANSIBLE_LOCALHOST_WARNING": "False",
                    "ANSIBLE_INVENTORY_UNPARSED_WARNING": "False",
                }
            )
            result = subprocess.run(
                ["ansible-playbook", "-i", "localhost,", str(playbook_path)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            cli_calls = cli_log.read_text() if cli_log.exists() else ""
            return result, cli_calls

    def assert_rejected_before_cli(self, keystore_exists, state_content):
        result, cli_calls = self.run_guard(keystore_exists, state_content)
        self.assertNotEqual(
            result.returncode,
            0,
            msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        self.assertIn("keystore state file is empty, unreadable", result.stdout)
        self.assertEqual(cli_calls, "", msg="keystore CLI sentinel was invoked")

    def test_absent_keystore_rejects_blank_and_malformed_existing_state(self):
        for state_content in ("", "{not valid json"):
            with self.subTest(state_content=state_content):
                self.assert_rejected_before_cli(False, state_content)

    def test_existing_keystore_rejects_malformed_state_before_cli(self):
        self.assert_rejected_before_cli(True, "{not valid json")

    def test_valid_and_missing_state_controls_allow_mocked_cli(self):
        valid_state = json.dumps({"salt": "fixture-salt", "entries": {}})
        cases = (
            (False, valid_state, "valid state without keystore"),
            (True, valid_state, "valid state with existing keystore"),
            (False, None, "missing state is a normal first run"),
        )
        for keystore_exists, state_content, label in cases:
            with self.subTest(label=label):
                result, cli_calls = self.run_guard(keystore_exists, state_content)
                self.assertEqual(
                    result.returncode,
                    0,
                    msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
                )
                self.assertEqual(cli_calls.strip(), "list")


if __name__ == "__main__":
    unittest.main()
