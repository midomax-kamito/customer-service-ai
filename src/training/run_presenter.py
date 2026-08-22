"""Row -> response mapping for scenario runs.

Its own module for the same reason `conversation_presenter` is: the router is
about routing, and a presenter that grows a business rule is easier to notice
when it is not buried between endpoint definitions.

`cost_vnd` is `Decimal` in the database and `float` on the wire. That narrowing
happens HERE and only here, so the rounding is in one place — the ledger keeps
the exact number, the screen shows a price.
"""

from src.training.models import ScenarioRun
from src.training.schemas import ScenarioRunDetail, ScenarioRunOut


def _base(run: ScenarioRun, scenario_name: str) -> dict:
    return {
        "id": run.id,
        "scenario_id": run.scenario_id,
        "scenario_name": scenario_name,
        "config_version_id": run.config_version_id,
        "batch_id": run.batch_id,
        "conversation_id": run.conversation_id,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "turns": run.turns,
        "tokens_in": run.tokens_in,
        "tokens_out": run.tokens_out,
        "cost_vnd": float(run.cost_vnd or 0),
        "pass_count": run.pass_count,
        "fail_count": run.fail_count,
        "error_message": run.error_message,
    }


def to_run_out(run: ScenarioRun, scenario_name: str) -> ScenarioRunOut:
    return ScenarioRunOut(**_base(run, scenario_name))


def to_run_detail(run: ScenarioRun, scenario_name: str) -> ScenarioRunDetail:
    return ScenarioRunDetail(
        **_base(run, scenario_name),
        transcript=list(run.transcript_json or []),
        assertion_results=list(run.assertion_results_json or []),
    )
