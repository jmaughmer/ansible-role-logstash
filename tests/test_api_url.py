"""Offline expression fixtures for the Logstash API client URL."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]


class ApiUrlExpressionTest(unittest.TestCase):
    """Render the role's actual expressions without making a connection."""

    def test_ipv6_literals_are_bracketed_and_ipv4_is_unchanged(self):
        variables = yaml.safe_load((ROOT / "vars/main.yml").read_text())
        facts_tasks = yaml.safe_load((ROOT / "tasks/facts.yml").read_text())
        client_host = variables["_ls_api_client_host"]
        url_task = next(
            task
            for task in facts_tasks
            if "_ls_api_url" in task.get("ansible.builtin.set_fact", {})
        )
        api_url = url_task["ansible.builtin.set_fact"]["_ls_api_url"]

        cases = (
            ("::1", "https://[::1]:9600"),
            ("2001:db8::1", "https://[2001:db8::1]:9600"),
            ("127.0.0.1", "https://127.0.0.1:9600"),
        )
        for host, expected in cases:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as tmp:
                playbook = [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": {
                            "logstash_api_http_host": host,
                            "logstash_api_tls_enabled": True,
                            "logstash_api_http_port": 9600,
                            "_ls_api_client_host": client_host,
                        },
                        "tasks": [
                            {
                                "name": "Render the role API URL expression",
                                "ansible.builtin.set_fact": {
                                    "rendered_api_url": api_url
                                },
                            },
                            {
                                "name": "Check the rendered API URL",
                                "ansible.builtin.assert": {
                                    "that": [f"rendered_api_url == {expected!r}"]
                                },
                            },
                        ],
                    }
                ]
                playbook_path = Path(tmp) / "playbook.yml"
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
                self.assertEqual(
                    result.returncode,
                    0,
                    msg=f"host={host}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
                )


if __name__ == "__main__":
    unittest.main()
