from pathlib import Path

import yaml


WORKFLOW_PATH = Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml"


class StrictLoader(yaml.SafeLoader):
    pass


def construct_mapping(loader, node, deep=False):
    keys = [loader.construct_object(key, deep=deep) for key, _ in node.value]
    duplicates = sorted({key for key in keys if keys.count(key) > 1}, key=str)
    assert not duplicates, f"duplicate keys {duplicates} at line {node.start_mark.line + 1}"
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_mapping)


EXPECTED_WORKFLOW = {
    "name": "ci",
    True: {
        "pull_request": None,
        "push": {"branches": ["main", "v*"]},
    },
    "permissions": {"contents": "read"},
    "concurrency": {
        "group": "ci-${{ github.ref }}",
        "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
    },
    "jobs": {
        "test-all": {
            "runs-on": "ubuntu-24.04",
            "timeout-minutes": 20,
            "steps": [
                {
                    "uses": "actions/checkout@v7",
                    "with": {"persist-credentials": False},
                },
                {
                    "uses": "actions/setup-python@v7",
                    "with": {"python-version": "3.13"},
                },
                {
                    "name": "Install pinned Python tools",
                    "run": "python -m pip install pyflakes==3.2.0 pytest==9.1.1 pyyaml==6.0.2",
                },
                {
                    "name": "Install promtool 3.1.0 (checksum verified)",
                    "run": (
                        'curl -fsSLo "$RUNNER_TEMP/prom.tgz" '
                        "https://github.com/prometheus/prometheus/releases/download/v3.1.0/prometheus-3.1.0.linux-amd64.tar.gz\n"
                        'echo "9a9d1e115d1745826b13aec3f1409780b9fcf1d4206746cb4faee46ca5add70c  '
                        '$RUNNER_TEMP/prom.tgz" | sha256sum -c -\n'
                        'tar -xzf "$RUNNER_TEMP/prom.tgz" -C "$RUNNER_TEMP" '
                        "prometheus-3.1.0.linux-amd64/promtool\n"
                        'sudo install -m 0755 "$RUNNER_TEMP/prometheus-3.1.0.linux-amd64/promtool" '
                        "/usr/local/bin/promtool\n"
                    ),
                },
                {
                    "name": "Require a kustomize builder",
                    "run": "command -v kustomize || command -v kubectl",
                },
                {"name": "make test-all", "run": "make test-all"},
            ],
        },
    },
}


def test_ci_workflow_matches_expected_document():
    assert WORKFLOW_PATH.exists()
    assert WORKFLOW_PATH == Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml"
    workflow = yaml.load(WORKFLOW_PATH.read_text(), Loader=StrictLoader)
    assert list(workflow["jobs"]) == ["test-all"]
    assert workflow == EXPECTED_WORKFLOW


def test_permissions_read_only():
    workflow = yaml.load(WORKFLOW_PATH.read_text(), Loader=StrictLoader)
    assert workflow["permissions"] == {"contents": "read"}


def test_promtool_checksum_checked_before_extract():
    workflow = yaml.load(WORKFLOW_PATH.read_text(), Loader=StrictLoader)
    promtool_step = workflow["jobs"]["test-all"]["steps"][3]["run"]
    assert "sha256sum -c -" in promtool_step
    assert promtool_step.index("sha256sum -c -") < promtool_step.index("tar -xzf")
