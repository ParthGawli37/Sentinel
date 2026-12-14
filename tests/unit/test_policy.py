import pytest

from sentinel.policy import Decision, EnvClass, Permission, PolicyEngine

P, E, D = Permission, EnvClass, Decision


@pytest.mark.parametrize(
    ("perm", "env", "want"),
    [
        (P.READ, E.LOCAL, D.ALLOW),
        (P.EXECUTE, E.LOCAL, D.ALLOW),
        (P.WRITE, E.LOCAL, D.ASK),
        (P.READ, E.STAGING, D.ALLOW),
        (P.EXECUTE, E.STAGING, D.ASK),
        (P.DELETE, E.STAGING, D.ASK),
        (P.READ, E.PRODUCTION, D.ALLOW),
        (P.ANALYSE, E.PRODUCTION, D.ASK),
        (P.EXECUTE, E.PRODUCTION, D.DENY),
        (P.DELETE, E.PRODUCTION, D.DENY),
        (P.READ, E.UNCLASSIFIED, D.ASK),
        (P.EXECUTE, E.UNCLASSIFIED, D.DENY),
    ],
)
def test_default_matrix(perm: Permission, env: EnvClass, want: Decision) -> None:
    assert PolicyEngine().decide(perm, env) is want


def test_grants_lift_ask_and_production_deny_but_never_production_delete() -> None:
    engine = PolicyEngine([P.EXECUTE, P.DELETE, P.READ])
    assert engine.decide(P.EXECUTE, E.STAGING) is D.ALLOW
    assert engine.decide(P.EXECUTE, E.PRODUCTION) is D.ALLOW
    assert engine.decide(P.DELETE, E.PRODUCTION) is D.DENY
    assert engine.decide(P.READ, E.UNCLASSIFIED) is D.ALLOW
    assert engine.decide(P.EXECUTE, E.UNCLASSIFIED) is D.DENY
    assert engine.decide(P.WRITE, E.LOCAL) is D.ASK
