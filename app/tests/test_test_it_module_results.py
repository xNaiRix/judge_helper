import io
import json
from uuid import UUID

import pytest
from scripts import publish_test_it_modules


def test_module_status_requires_every_mandatory_result(tmp_path, monkeypatch):
    required = tmp_path / "required.json"
    required.write_text(
        json.dumps(
            {
                "AUTO-01": ["tests.example::test_pass"],
                "AUTO-02": ["tests.example::test_error", "tests.example::test_missing"],
                "AUTO-03": ["tests.example::test_skipped"],
                "AUTO-04": ["tests.example::test_missing"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(publish_test_it_modules, "REQUIRED_TESTS", required)
    report = tmp_path / "report.xml"
    report.write_text(
        """<testsuites><testsuite>
        <testcase classname="tests.example" name="test_error"><error/></testcase>
        <testcase classname="tests.example" name="test_error"/>
        <testcase classname="tests.example" name="test_skipped"><skipped/></testcase>
        <testcase classname="tests.example" name="test_pass"/>
        <testcase classname="tests.example" name="test_optional"><failure/></testcase>
        </testsuite></testsuites>""",
        encoding="utf-8",
    )

    results = publish_test_it_modules.module_results(report, "config", "https://example.com/run")

    assert [result["statusType"] for result in results] == [
        "Succeeded",
        "Failed",
        "Incomplete",
        "Incomplete",
    ]
    assert results[1]["autoTestExternalId"] == "judge-helper.pytest.AUTO-02"
    assert "tests.example::test_error" in results[1]["message"]
    assert "tests.example::test_missing" in results[1]["message"]


@pytest.mark.parametrize("saved_ids", [["result-1", "result-2"], ["result-1"]])
def test_publish_requires_result_ids_for_every_module(monkeypatch, saved_ids):
    run_id = UUID("27e93b49-8352-44fd-9853-d98118f6da68")
    results = [
        {"autoTestExternalId": "judge-helper.pytest.AUTO-01", "statusType": "Succeeded"},
        {"autoTestExternalId": "judge-helper.pytest.AUTO-02", "statusType": "Incomplete"},
    ]

    def receive(request, timeout):
        assert timeout == 30
        assert request.get_method() == "POST"
        assert request.full_url == f"https://example.com/adapters/testRuns/{run_id}/test-results"
        assert json.loads(request.data) == results
        return io.BytesIO(json.dumps(saved_ids).encode())

    monkeypatch.setattr(publish_test_it_modules, "urlopen", receive)
    if len(saved_ids) == len(results):
        publish_test_it_modules.publish_results(
            "https://example.com/", "test-token", run_id, results
        )
    else:
        with pytest.raises(RuntimeError, match="не подтвердил сохранение"):
            publish_test_it_modules.publish_results(
                "https://example.com/", "test-token", run_id, results
            )
