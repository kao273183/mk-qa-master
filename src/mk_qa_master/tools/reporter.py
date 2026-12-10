from ..runners import get_runner


def get_report_summary() -> dict:
    return get_runner().get_report_summary()


def get_failure_details(test_id: str | None = None) -> list[dict]:
    return get_runner().get_failure_details(test_id)


def get_history(limit: int = 10) -> list[dict]:
    return get_runner().get_history(limit)


def compare_latest_runs(baseline: str | None = None) -> dict:
    from ..runners.pytest_playwright import PytestPlaywrightRunner

    runner = get_runner()
    if not isinstance(runner, PytestPlaywrightRunner):
        return {"status": "blocked", "reason": "pytest_runner_required"}
    return runner.compare_latest_runs(baseline)
