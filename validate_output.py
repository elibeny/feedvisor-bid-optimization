"""
Output validation checks.

Runs after the optimization pipeline to verify that all output invariants hold.
These are hard constraints that must never be violated regardless of input data.
"""

import pandas as pd
from config import MIN_BID, MAX_BID, OUTPUT_CSV, FEATURES_CSV


def validate(output_path: str = OUTPUT_CSV, features_path: str = FEATURES_CSV) -> bool:
    """
    Run all validation checks on the output. Returns True if all pass.
    Raises AssertionError with a descriptive message on failure.
    """
    output = pd.read_csv(output_path)
    features = pd.read_csv(features_path, index_col=0)

    _check_bid_bounds(output)
    _check_one_row_per_keyword(output, features)
    _check_no_null_bids(output)
    _check_budget_compliance(output, features)

    return True


def _check_bid_bounds(output: pd.DataFrame):
    """All recommended bids must be within marketplace constraints."""
    below = output[output["recommended_bid"] < MIN_BID]
    above = output[output["recommended_bid"] > MAX_BID]
    assert len(below) == 0, (
        f"{len(below)} keywords have bids below MIN_BID (${MIN_BID}): "
        f"{below['keyword_id'].tolist()}"
    )
    assert len(above) == 0, (
        f"{len(above)} keywords have bids above MAX_BID (${MAX_BID}): "
        f"{above['keyword_id'].tolist()}"
    )


def _check_one_row_per_keyword(output: pd.DataFrame, features: pd.DataFrame):
    """Output must have exactly one row per keyword in the input."""
    expected_count = len(features)
    actual_count = len(output)
    assert actual_count == expected_count, (
        f"Expected {expected_count} rows, got {actual_count}"
    )

    duplicates = output[output["keyword_id"].duplicated()]
    assert len(duplicates) == 0, (
        f"Duplicate keyword_ids in output: {duplicates['keyword_id'].tolist()}"
    )


def _check_no_null_bids(output: pd.DataFrame):
    """No recommended bid may be null/NaN."""
    nulls = output[output["recommended_bid"].isna()]
    assert len(nulls) == 0, (
        f"{len(nulls)} keywords have null recommended_bid: "
        f"{nulls['keyword_id'].tolist()}"
    )


def _check_budget_compliance(output: pd.DataFrame, features: pd.DataFrame):
    """No campaign's estimated spend should exceed its daily budget."""
    merged = features.copy()
    merged["recommended_bid"] = output.set_index("keyword_id")["recommended_bid"]

    bid_ratio = merged["recommended_bid"] / merged["last_7d_avg_bid"]
    merged["estimated_spend"] = merged["avg_daily_spend"] * bid_ratio

    for campaign_id, group in merged.groupby("campaign_id"):
        budget = group["campaign_daily_budget"].iloc[0]
        estimated_total = group["estimated_spend"].sum()
        assert estimated_total <= budget * 1.01, (
            f"Campaign {campaign_id} exceeds budget: "
            f"estimated ${estimated_total:.2f} > budget ${budget:.2f}"
        )


if __name__ == "__main__":
    print("Running output validation checks...")
    try:
        validate()
        print("  All checks passed.")
    except AssertionError as e:
        print(f"  FAILED: {e}")
        raise SystemExit(1)
