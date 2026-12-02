"""services/llm_watch.py: fires on_up when the LLM server comes back or restarts."""

from langrobo_core.services.llm_watch import ServerWatch


class Probe:
    def __init__(self, *states):
        self.states = list(states)

    def __call__(self, root):
        return self.states.pop(0)


def run(*states):
    ups, downs = [], []
    w = ServerWatch("http://x:8080", on_up=ups.append, on_down=lambda: downs.append(1),
                    probe=Probe(*states))
    for _ in states:
        w.poll()
    return ups, len(downs), w


def test_first_poll_only_records():
    ups, downs, w = run((True, 10.0))
    assert ups == [] and downs == 0 and w.up is True


def test_up_from_start_is_not_an_event():
    ups, downs, w = run((True, 10.0), (True, 20.0), (True, 30.0))
    assert ups == [] and downs == 0 and w.up is True


def test_down_then_up_fires_once():
    ups, downs, _ = run((True, 50.0), (False, None), (False, None), (True, 0.0), (True, 5.0))
    assert ups == ["back after an outage"] and downs == 1


def test_down_at_boot_then_up_fires():
    ups, downs, _ = run((False, None), (False, None), (True, 0.0))
    assert ups == ["back after an outage"] and downs == 0


def test_restart_between_polls_is_seen_by_the_counter():
    ups, downs, _ = run((True, 9000.0), (True, 120.0))
    assert ups == ["restarted (cache empty)"] and downs == 0


def test_no_metrics_means_no_restart_guess():
    ups, _, _ = run((True, None), (True, None), (True, 5.0), (True, None))
    assert ups == []


def test_callback_errors_never_escape():
    def boom(_why):
        raise RuntimeError("x")
    w = ServerWatch("http://x", on_up=boom, probe=Probe((False, None), (True, 1.0)))
    w.poll()
    w.poll()          # must not raise
    assert w.up is True
