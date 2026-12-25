"""Offline duplicate-setting fixtures for the Logstash YAML templates."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
EXTRA_SETTINGS_TASK = "Preflight | Verify extra global settings do not duplicate rendered keys"
PIPELINE_SETTINGS_TASK = "Preflight | Verify pipeline settings do not duplicate rendered keys"


class UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader which rejects, rather than hides, duplicate keys."""


def construct_unique_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ValueError(
                f"duplicate YAML key {key!r} at line {key_node.start_mark.line + 1}"
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_unique_mapping
)


def load_yaml(path):
    return yaml.safe_load(path.read_text())


def load_strict_yaml(path):
    return yaml.load(path.read_text(), Loader=UniqueKeyLoader)


def run_playbook(playbook):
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
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def run_fixture(tasks, variables, fixture, stem):
    fixture = Path(fixture)
    vars_path = fixture / f"{stem}_vars.yml"
    vars_path.write_text(yaml.safe_dump(variables, sort_keys=False))
    playbook = [
        {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars_files": [
                str(ROOT / "defaults/main.yml"),
                str(ROOT / "vars/main.yml"),
                str(vars_path),
            ],
            "tasks": tasks,
        }
    ]
    playbook_path = fixture / f"{stem}.yml"
    playbook_path.write_text(yaml.safe_dump(playbook, sort_keys=False))
    return run_playbook(playbook_path)


def full_render_variables():
    queue = {
        "type": "memory",
        "max_bytes": "1gb",
        "max_events": 1000,
        "page_capacity": "64mb",
        "checkpoint_acks": True,
        "checkpoint_writes": 1000,
        "checkpoint_retry": 3,
        "drain": False,
        "path": "/tmp/logstash-queue",
    }
    dead_letter_queue = {
        "enable": True,
        "max_bytes": "1gb",
        "storage_policy": "drop_newer",
        "flush_interval": 1000,
        "retain_age": "7d",
        "path": "/tmp/logstash-dlq",
    }
    pipeline_defaults = {
        "workers": 4,
        "batch_size": 125,
        "batch_delay": 50,
        "ordered": "auto",
        "ecs_compatibility": "v8",
    }
    return {
        "ansible_managed": "offline fixture",
        "logstash_api_enabled": True,
        "logstash_api_tls_enabled": True,
        "logstash_api_tls_certificate": "/tmp/fixture.crt",
        "logstash_api_tls_key": "/tmp/fixture.key",
        "logstash_api_auth_basic_username": "fixture",
        "logstash_api_auth_basic_password": "fixture",
        "logstash_pipeline_buffer_type": "heap",
        "logstash_pipeline_defaults": pipeline_defaults,
        "logstash_queue": queue,
        "logstash_dead_letter_queue": dead_letter_queue,
        "logstash_settings_extra": {},
        "logstash_pipeline_dir": "/opt/pipelines",
        "logstash_pipelines": [
            {
                "id": "full",
                "config": "input {}\n",
                **pipeline_defaults,
                "queue": queue,
                "dead_letter_queue": dead_letter_queue,
                "settings": {},
            }
        ],
    }


class DuplicateSettingsTest(unittest.TestCase):
    def test_api_tls_extra_keys_are_rejected_before_render(self):
        preflight = load_yaml(ROOT / "tasks/preflight.yml")
        extra_task = next(
            task for task in preflight if task.get("name") == EXTRA_SETTINGS_TASK
        )
        cases = (
            ("api.http.ssl.enabled", False),
            ("api.http.ssl.certificate", "/tmp/other.crt"),
            ("api.http.ssl.key", "/tmp/other.key"),
        )
        for key, value in cases:
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                fixture = Path(tmp)
                rendered = fixture / "logstash.yml"
                variables = full_render_variables()
                variables["logstash_settings_extra"] = {key: value}
                result = run_fixture(
                    [
                        extra_task,
                        {
                            "name": "Fixture | logstash.yml render sentinel",
                            "ansible.builtin.template": {
                                "src": str(ROOT / "templates/logstash.yml.j2"),
                                "dest": str(rendered),
                            },
                        },
                    ],
                    variables,
                    fixture,
                    "duplicate",
                )
                self.assertNotEqual(
                    result.returncode,
                    0,
                    msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
                )
                self.assertIn(key, result.stdout)
                self.assertFalse(rendered.exists(), "logstash.yml was rendered")

    def test_pipeline_duplicate_is_rejected_before_render(self):
        preflight = load_yaml(ROOT / "tasks/preflight.yml")
        settings_task = next(
            task for task in preflight if task.get("name") == PIPELINE_SETTINGS_TASK
        )
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp)
            rendered = fixture / "pipelines.yml"
            variables = full_render_variables()
            variables["logstash_pipelines"][0]["settings"] = {
                "pipeline.workers": 8
            }
            result = run_fixture(
                [
                    settings_task,
                    {
                        "name": "Fixture | pipelines.yml render sentinel",
                        "ansible.builtin.template": {
                            "src": str(ROOT / "templates/pipelines.yml.j2"),
                            "dest": str(rendered),
                        },
                    },
                ],
                variables,
                fixture,
                "duplicate-pipeline",
            )
            self.assertNotEqual(
                result.returncode,
                0,
                msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            )
            self.assertIn("pipeline.workers", result.stdout)
            self.assertFalse(rendered.exists(), "pipelines.yml was rendered")

    def test_default_templates_have_no_duplicate_yaml_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp)
            global_file = fixture / "logstash.yml"
            pipelines_file = fixture / "pipelines.yml"
            result = run_fixture(
                [
                    {
                        "name": "Render default logstash.yml",
                        "ansible.builtin.template": {
                            "src": str(ROOT / "templates/logstash.yml.j2"),
                            "dest": str(global_file),
                        },
                    },
                    {
                        "name": "Render default pipelines.yml",
                        "ansible.builtin.template": {
                            "src": str(ROOT / "templates/pipelines.yml.j2"),
                            "dest": str(pipelines_file),
                        },
                    },
                ],
                {"ansible_managed": "offline defaults"},
                fixture,
                "defaults",
            )
            self.assertEqual(
                result.returncode,
                0,
                msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            )
            strict_global = load_strict_yaml(global_file)
            strict_pipelines = load_strict_yaml(pipelines_file)
            self.assertIsInstance(strict_global, dict)
            self.assertTrue(strict_pipelines is None or strict_pipelines == [])

    def test_reserved_lists_cover_every_rendered_template_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp)
            global_file = fixture / "logstash.yml"
            pipelines_file = fixture / "pipelines.yml"
            result = run_fixture(
                [
                    {
                        "name": "Render all optional global settings",
                        "ansible.builtin.template": {
                            "src": str(ROOT / "templates/logstash.yml.j2"),
                            "dest": str(global_file),
                        },
                    },
                    {
                        "name": "Render all optional pipeline settings",
                        "ansible.builtin.template": {
                            "src": str(ROOT / "templates/pipelines.yml.j2"),
                            "dest": str(pipelines_file),
                        },
                    },
                ],
                full_render_variables(),
                fixture,
                "full-render",
            )
            self.assertEqual(
                result.returncode,
                0,
                msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            )
            global_document = load_strict_yaml(global_file)
            pipeline_document = load_strict_yaml(pipelines_file)
            self.assertEqual(len(pipeline_document), 1)
            global_keys = list(global_document)
            pipeline_keys = list(pipeline_document[0])
            for key in (
                "api.http.ssl.enabled",
                "api.http.ssl.certificate",
                "api.http.ssl.key",
            ):
                self.assertIn(key, global_keys)
            for key in ("pipeline.id", "path.config", "pipeline.workers", "queue.type"):
                self.assertIn(key, pipeline_keys)

            coverage_task = {
                "name": "Fixture | Verify reserved key coverage",
                "ansible.builtin.assert": {
                    "that": [
                        "fixture_global_keys | difference(_ls_reserved_logstash_settings) | length == 0",
                        "fixture_pipeline_keys | difference(_ls_reserved_pipeline_settings) | length == 0",
                    ]
                },
            }
            result = run_fixture(
                [coverage_task],
                {
                    "fixture_global_keys": global_keys,
                    "fixture_pipeline_keys": pipeline_keys,
                },
                fixture,
                "coverage",
            )
            self.assertEqual(
                result.returncode,
                0,
                msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            )


if __name__ == "__main__":
    unittest.main()
