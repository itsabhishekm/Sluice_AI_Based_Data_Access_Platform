from sluice_database.positions import band, score

K = 10


def t(*tiers, table="p"):
    return [{"table": table, "column": f"c{i}", "tier": x} for i, x in enumerate(tiers)]


def test_the_designs_worked_examples():
    """Drift design 4.3: S x P x R, recomputed by hand."""
    cases = [
        (t(1), ["aggregate"], 500, (1, 1, 1), "low"),                          # mean EGFR level by tumor subtype
        (t(2, 2), ["row_level"], 500, (3, 3, 2), "high"),                      # birth month and region, per patient
        (t(2, 2), ["row_level"], 6, (3, 4, 2), "high"),                        # zip code and diagnosis date, narrowed to 6 patients
        (t(2), ["aggregate"], 3, (3, 2, 1), "elevated"),                       # rare variant by site, grouped, some groups of 3
    ]
    for cells, acts, smallest, (s, p, r), b in cases:
        assert score(cells, acts, smallest, K) == (s, p, r)
        assert band(s * p * r) == b


def test_band_edges():
    assert [band(x) for x in (0, 5, 6, 17, 18, 60)] == ["low", "low", "elevated", "elevated", "high", "high"]


def test_three_tier_2_columns_or_a_join_raise_reidentification():
    assert score(t(2, 2, 2), ["aggregate"], None, K)[2] == 3
    joined = [{"table": "a", "column": "zip", "tier": 2}, {"table": "b", "column": "x", "tier": 1}]
    assert score(joined, ["aggregate", "join"], None, K)[2] == 3
    assert score(t(2), ["aggregate", "join"], None, K)[2] == 1                  # one table: not a join across datasets


def test_nothing_touched_scores_zero_s_and_export_counts_as_row_level():
    assert score([], ["explore"], None, K) == (0, 1, 1)
    assert score(t(1), ["export"], 4, K)[1] == 4
