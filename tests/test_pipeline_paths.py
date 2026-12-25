"""Offline execution fixtures for effective Logstash pipeline paths."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
UNIQUE_TASK = "Preflight | Verify unique pipeline ids and effective paths"
PIPELINE_PURGE_TASK = "Pipelines | Remove absent and unmanaged pipeline files"


def load_yaml(path):
    return yaml.safe_load(path.read_text())


def run_playbook(playbook, cwd=ROOT):
    env = os.environ.copy()
    env.update(
        {
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_RETRY_FILES_ENABLED": "False",
            "ANSIBLE_LOCALHOST_WARNING": "False",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "False",
        }
    )
    return subprocess.run(
        ["ansible-playbook", "-i", "localhost,", str(playbook)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class PipelinePathExpressionTest(unittest.TestCase):
    """Run the role's real path expressions with temporary sentinels only."""

    def run_path_preflight(self, pipelines, pipeline_dir="/opt/pipelines"):
        preflight = load_yaml(ROOT / "tasks/preflight.yml")
        unique_task = next(
            task for task in preflight if task.get("name") == UNIQUE_TASK
        )
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp)
            sentinel = fixture / "pipeline-write.sentinel"
            fixture_vars = fixture / "fixture_vars.yml"
            fixture_vars.write_text(
                yaml.safe_dump(
                    {
                        "logstash_pipeline_dir": pipeline_dir,
                        "logstash_pipelines": pipelines,
                    },
                    sort_keys=False,
                )
            )
            playbook = [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars_files": [
                        str(ROOT / "defaults/main.yml"),
                        str(ROOT / "vars/main.yml"),
                        str(fixture_vars),
                    ],
                    "tasks": [
                        unique_task,
                        {
                            "name": "Fixture | pipeline write sentinel",
                            "ansible.builtin.copy": {
                                "content": "must not be written",
                                "dest": str(sentinel),
                            },
                        },
                    ],
                }
            ]
            playbook_path = fixture / "playbook.yml"
            playbook_path.write_text(yaml.safe_dump(playbook, sort_keys=False))
            result = run_playbook(playbook_path)
            return result, sentinel.exists()

    def assert_rejected_before_write(self, pipelines, pipeline_dir="/opt/pipelines"):
        result, sentinel_exists = self.run_path_preflight(pipelines, pipeline_dir)
        self.assertNotEqual(
            result.returncode,
            0,
            msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        self.assertIn("Pipeline ids must be unique", result.stdout)
        self.assertFalse(sentinel_exists, "a later pipeline write was executed")

    def test_dot_segment_external_paths_are_rejected_before_write(self):
        self.assert_rejected_before_write(
            [
                {"id": "one", "path_config": "/opt/pipelines/foo.conf"},
                {"id": "two", "path_config": "/opt/pipelines/./foo.conf"},
            ]
        )

    def test_normalized_managed_external_collision_is_rejected(self):
        self.assert_rejected_before_write(
            [
                {"id": "foo", "config": "input {}\n"},
                {"id": "external", "path_config": "/opt/pipelines/./foo.conf"},
            ]
        )

    def test_numeric_and_quoted_ids_remain_a_collision_control(self):
        self.assert_rejected_before_write(
            [{"id": 1, "config": "input {}\n"}, {"id": "1", "config": "input {}\n"}]
        )

    def test_render_and_purge_calculations_use_normalized_paths(self):
        pipelines_tasks = load_yaml(ROOT / "tasks/pipelines.yml")
        purge_task = next(
            task for task in pipelines_tasks if task.get("name") == PIPELINE_PURGE_TASK
        )
        keep_expression = purge_task["vars"]["_ls_keep_paths"]
        absent_expression = purge_task["vars"]["_ls_absent_paths"]

        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp)
            rendered = fixture / "pipelines.yml"
            fixture_vars = fixture / "fixture_vars.yml"
            fixture_vars.write_text(
                yaml.safe_dump(
                    {
                        "ansible_managed": "offline fixture",
                        "logstash_pipeline_dir": "/opt/pipelines/./managed",
                        "logstash_pipelines": [
                            {"id": 1, "config": "input {}\n"},
                            {
                                "id": "external",
                                "path_config": "/opt/external/./foo.conf",
                            },
                            {"id": "gone", "state": "absent"},
                        ],
                    },
                    sort_keys=False,
                )
            )
            playbook = [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars_files": [
                        str(ROOT / "defaults/main.yml"),
                        str(ROOT / "vars/main.yml"),
                        str(fixture_vars),
                    ],
                    "tasks": [
                        {
                            "name": "Evaluate the role purge expressions",
                            "ansible.builtin.set_fact": {
                                "fixture_keep_paths": keep_expression,
                                "fixture_absent_paths": absent_expression,
                            },
                        },
                        {
                            "name": "Check normalized purge paths",
                            "ansible.builtin.assert": {
                                "that": [
                                    "fixture_keep_paths == ['/opt/pipelines/managed/1.conf', '/opt/external/foo.conf']",
                                    "fixture_absent_paths == ['/opt/pipelines/managed/gone.conf']",
                                ]
                            },
                        },
                        {
                            "name": "Render the role pipelines template",
                            "ansible.builtin.template": {
                                "src": str(ROOT / "templates/pipelines.yml.j2"),
                                "dest": str(rendered),
                            },
                        },
                    ],
                }
            ]
            playbook_path = fixture / "playbook.yml"
            playbook_path.write_text(yaml.safe_dump(playbook, sort_keys=False))
            result = run_playbook(playbook_path)
            self.assertEqual(
                result.returncode,
                0,
                msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            )
            document = yaml.safe_load(rendered.read_text())
            self.assertEqual(
                [entry["path.config"] for entry in document],
                ["/opt/pipelines/managed/1.conf", "/opt/external/foo.conf"],
            )


if __name__ == "__main__":
    unittest.main()
