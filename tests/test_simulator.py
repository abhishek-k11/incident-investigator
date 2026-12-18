import pytest

from investigator.scenarios import BY_PUBLIC_ID, CATEGORIES, SCENARIOS
from investigator.simulator import culprit_id, simulate
from investigator.tools import Toolbox


@pytest.mark.parametrize("sc", SCENARIOS.values(), ids=lambda s: s.id)
def test_fault_raises_an_alert_and_only_the_right_fix_helps(sc):
    tel = simulate(sc)
    assert tel.alert_minute >= sc.onset
    assert max(tel.metrics["gateway"]["error_pct"][: sc.onset]) < 1

    def healthy(t):
        gw = t.metrics["gateway"]
        return gw["error_pct"][-1] < 2 and gw["p95_ms"][-1] < 600 and t.metrics["worker"]["queue_depth"][-1] < 200

    assert healthy(simulate(sc, (sc.fixes[0], culprit_id(sc, tel))))
    if sc.change:
        unrelated = next(c.id for c in tel.changes if c.id != culprit_id(sc, tel))
        assert not healthy(simulate(sc, ("rollback_change", unrelated)))


def test_runs_are_repeatable():
    sc = SCENARIOS["leak-a"]
    assert simulate(sc) == simulate(sc)


def test_balanced_split():
    assert len(SCENARIOS) == 3 * len(CATEGORIES)
    assert sum(s.split == "test" for s in SCENARIOS.values()) == 2 * len(CATEGORIES)


def test_agent_never_sees_the_answer():
    for public_id, sc in BY_PUBLIC_ID.items():
        box = Toolbox(simulate(sc))
        seen = "\n".join([box.briefing, box.list_services(), box.summarize_logs(), box.search_logs(limit=40), box.list_changes(),
                          *(box.read_change(c.id) for c in box.tel.changes)])
        assert public_id in seen
        assert sc.id not in seen
        assert not any(c in seen for c in CATEGORIES)
