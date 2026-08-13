import datetime

from core.models import Tenant, User
from repositories.analysis import create_run
from services.analysis.lease import mark_expired_runs_recoverable, release_run_lease, try_acquire_run_lease


def test_run_lease_prevents_duplicate_execution_and_can_be_released(test_db):
    test_db.add(Tenant(id="tenant_lease", customer_id="tenant_lease", settings={}))
    test_db.add(User(username="lease_user", tenant_id="tenant_lease", password_hash="x", role="user"))
    run = create_run(
        test_db, tenant_id="tenant_lease", username="lease_user", session_id="s", db_name="db",
        question="q", trigger_mode="auto", policy_snapshot={}, context_snapshot={},
    )
    test_db.commit()

    assert try_acquire_run_lease(test_db, run.id, "worker-1") is True
    assert try_acquire_run_lease(test_db, run.id, "worker-2") is False
    release_run_lease(test_db, run.id, "worker-1")
    assert try_acquire_run_lease(test_db, run.id, "worker-2") is True


def test_expired_running_run_becomes_recoverable(test_db):
    test_db.add(Tenant(id="tenant_recovery", customer_id="tenant_recovery", settings={}))
    test_db.add(User(username="recover_user", tenant_id="tenant_recovery", password_hash="x", role="user"))
    run = create_run(
        test_db, tenant_id="tenant_recovery", username="recover_user", session_id="s", db_name="db",
        question="q", trigger_mode="auto", policy_snapshot={}, context_snapshot={},
    )
    run.status = "EXECUTING"
    run.lease_owner = "dead-worker"
    run.lease_expires_at = datetime.datetime.utcnow() - datetime.timedelta(seconds=1)
    test_db.commit()

    assert mark_expired_runs_recoverable(test_db) == [run.id]
    assert run.status == "RECOVERY_REQUIRED"
