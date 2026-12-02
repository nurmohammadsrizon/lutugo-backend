from app.db.seeds import EXPECTED_COUNTS, load_location_records


def test_location_seed_dataset_has_expected_hierarchy_counts() -> None:
    records = load_location_records()
    counts = {
        level: sum(record["level"] == level for record in records)
        for level in EXPECTED_COUNTS
    }

    assert counts == EXPECTED_COUNTS
