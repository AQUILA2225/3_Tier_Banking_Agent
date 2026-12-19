"""Verify early tracing configuration in isolated Python processes."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit
BACKEND = Path(__file__).resolve().parents[2]
EXPECTED = {
    "OTEL_SDK_DISABLED": "true",
    "LANGSMITH_TRACING": "false",
    "LANGCHAIN_TRACING_V2": "false",
}


@pytest.mark.parametrize("inherited", [False, True])
def test_application_disables_external_tracing(inherited):
    env = os.environ.copy()
    for key in EXPECTED:
        env.pop(key, None)
    if inherited:
        env.update({
            "OTEL_SDK_DISABLED": "false",
            "LANGSMITH_TRACING": "true",
            "LANGCHAIN_TRACING_V2": "true",
        })
    code = (
        "import os; import app; "
        f"assert all(os.environ.get(k) == v for k, v in {EXPECTED!r}.items())"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_current_process_tracing_configuration():
    assert all(os.environ.get(k) == v for k, v in EXPECTED.items())
