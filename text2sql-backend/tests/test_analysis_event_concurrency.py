import concurrent.futures

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.db import Base
from core.models import AnalysisEvent, AnalysisRun, Tenant, User
from repositories.analysis import append_event, create_run


def test_concurrent_event_writers_produce_unique_monotonic_sequences(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'events.sqlite'}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    setup = sessions()
    setup.add(Tenant(id="tenant_events", customer_id="tenant_events", settings={}))
    setup.add(User(username="event_user", tenant_id="tenant_events", password_hash="x", role="user"))
    run = create_run(
        setup, tenant_id="tenant_events", username="event_user", session_id="s",
        db_name="db", question="q", trigger_mode="auto", policy_snapshot={}, context_snapshot={},
    )
    setup.commit()
    run_id = run.id
    setup.close()

    def write_event(index):
        db = sessions()
        try:
            owned_run = db.query(AnalysisRun).filter(AnalysisRun.id == run_id).one()
            append_event(db, owned_run, "concurrency.test", {"index": index})
            db.commit()
        finally:
            db.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write_event, range(24)))

    verify = sessions()
    try:
        seqs = [item[0] for item in verify.query(AnalysisEvent.seq).filter(
            AnalysisEvent.run_id == run_id
        ).order_by(AnalysisEvent.seq.asc()).all()]
        stored_run = verify.query(AnalysisRun).filter(AnalysisRun.id == run_id).one()
        assert seqs == list(range(1, 25))
        assert stored_run.event_seq == 24
    finally:
        verify.close()
        engine.dispose()
