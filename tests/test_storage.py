from __future__ import annotations

from datetime import date

from cfp_watcher.models import Opportunity, compute_uid
from cfp_watcher.storage import OpportunityStore


def _make_opp(
    title: str = "EuroSys Distributed Systems Workshop",
    url: str = "https://example.org/cfp/eurosys",
    deadline: date | None = date(2026, 6, 1),
) -> Opportunity:
    return Opportunity(
        title=title,
        url=url,
        source="Test Feed",
        organization="EuroSys",
        deadline=deadline,
        modality="in-person",
        summary="Call for papers on fault tolerance and consensus.",
        category="cfp",
        score=4,
    )


def test_uid_normalization_handles_trailing_slash_and_whitespace() -> None:
    uid_a = compute_uid("https://Example.org/cfp/eurosys/", "EuroSys   Workshop")
    uid_b = compute_uid("https://example.org/cfp/eurosys", "eurosys workshop")
    assert uid_a == uid_b
    assert len(uid_a) == 24


def test_save_and_deduplicate_across_runs(tmp_path) -> None:
    db_path = tmp_path / "watcher.db"
    opp = _make_opp()

    with OpportunityStore(db_path) as store:
        assert store.filter_new([opp]) == [opp]
        inserted = store.save_many([opp], notified=True)
        assert inserted == 1
        assert store.count() == 1

        # Re-inserting the same opportunity must not create duplicates.
        assert store.save_many([opp], notified=True) == 0
        assert store.filter_new([opp]) == []
        assert store.count() == 1


def test_filter_new_deduplicates_within_same_batch() -> None:
    first = _make_opp(url="https://example.org/grant/1")
    duplicate = _make_opp(url="https://example.org/grant/1/")
    second = _make_opp(title="NLnet Grant", url="https://example.org/grant/2")

    with OpportunityStore(":memory:") as store:
        fresh = store.filter_new([first, duplicate, second])
        assert [item.url for item in fresh] == [first.url, second.url]


def test_mark_notified_updates_database_flag(tmp_path) -> None:
    db_path = tmp_path / "flags.db"
    opp = _make_opp()

    with OpportunityStore(db_path) as store:
        store.save_many([opp], notified=False)
        row = store._conn.execute(
            "SELECT notified FROM opportunities WHERE uid = ?",
            (opp.uid,),
        ).fetchone()
        assert row["notified"] == 0

        store.mark_notified([opp.uid])
        updated = store._conn.execute(
            "SELECT notified FROM opportunities WHERE uid = ?",
            (opp.uid,),
        ).fetchone()
        assert updated["notified"] == 1
