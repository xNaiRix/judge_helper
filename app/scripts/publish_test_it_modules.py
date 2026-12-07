"""Publish the outcomes of the required pytest checks to the linked Test IT run."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import UUID
from xml.etree import ElementTree

REQUIRED_TESTS = Path(__file__).with_name("required_autotests.json")
OUTCOME_PRIORITY = {"Succeeded": 0, "Incomplete": 1, "Failed": 2}


def read_outcomes(report: Path) -> dict[str, str]:
    outcomes = {}
    for testcase in ElementTree.parse(report).iter("testcase"):
        test_id = f"{testcase.get('classname')}::{testcase.attrib['name']}"
        if testcase.find("failure") is not None or testcase.find("error") is not None:
            outcome = "Failed"
        elif testcase.find("skipped") is not None:
            outcome = "Incomplete"
        else:
            outcome = "Succeeded"
        # Pytest can report the same test twice when both the test and its teardown fail.
        previous = outcomes.get(test_id, "Succeeded")
        outcomes[test_id] = max(previous, outcome, key=OUTCOME_PRIORITY.__getitem__)
    return outcomes


def module_results(report: Path, configuration_id: str, actions_url: str) -> list[dict]:
    required = json.loads(REQUIRED_TESTS.read_text(encoding="utf-8"))
    outcomes = read_outcomes(report)
    results = []
    for module, test_ids in required.items():
        if not test_ids or len(set(test_ids)) != len(test_ids):
            raise ValueError(f"Некорректный перечень обязательных тестов {module}")
        failed = [test_id for test_id in test_ids if outcomes.get(test_id) == "Failed"]
        incomplete = [
            test_id for test_id in test_ids if outcomes.get(test_id, "Incomplete") == "Incomplete"
        ]
        status = "Succeeded"
        if failed:
            status = "Failed"
        elif incomplete:
            status = "Incomplete"
        passed = len(test_ids) - len(failed) - len(incomplete)
        message = [f"Обязательные проверки: {passed} из {len(test_ids)} прошли."]
        message.extend(f"Не пройден: {test_id}" for test_id in failed)
        message.extend(f"Нет результата или пропущен: {test_id}" for test_id in incomplete)
        results.append(
            {
                "configurationId": configuration_id,
                "autoTestExternalId": f"judge-helper.pytest.{module}",
                "statusType": status,
                "message": "\n".join(message),
                "links": [
                    {
                        "url": actions_url,
                        "title": "GitHub Actions · Allure",
                        "type": "Related",
                        "hasInfo": False,
                    }
                ],
            }
        )
    return results


def publish_results(url: str, token: str, run_id: UUID, results: list[dict]) -> None:
    request = Request(
        f"{url.rstrip('/')}/adapters/testRuns/{run_id}/test-results",
        data=json.dumps(results, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"PrivateToken {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        result_ids = json.load(response)
    if not isinstance(result_ids, list) or len(set(result_ids)) != len(results):
        raise RuntimeError("Test IT не подтвердил сохранение всех результатов модулей")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("run_id", type=UUID)
    parser.add_argument("actions_url")
    args = parser.parse_args()

    results = module_results(args.report, os.environ["TMS_CONFIGURATION_ID"], args.actions_url)
    publish_results(os.environ["TMS_URL"], os.environ["TMS_TOKEN"], args.run_id, results)
    for result in results:
        print(f"{result['autoTestExternalId']}: {result['statusType']}")


if __name__ == "__main__":
    main()
