"""
Bid Optimization Algorithm.

Produces one recommended bid per keyword, optimizing for ROAS while respecting
marketplace constraints and campaign budgets.

Algorithm steps:
  1. Compute effective ROAS (blend overall + recent)
  2. Compute ideal bid via ROAS scaling
  3. Cap at current bid (never raise -- proven that higher bids don't add volume)
  4. Handle zero-revenue keywords (set to MIN_BID)
  5. Dampen change using data_confidence
  6. Clip to [MIN_BID, MAX_BID]
  7. Enforce campaign budget constraints (proportional scaling)
  8. Re-clip to MIN_BID after budget scaling
  9. Generate reason column
"""

import numpy as np
import pandas as pd
from config import MIN_BID, MAX_BID, TARGET_ROAS, RECENCY_WEIGHT


def compute_recommended_bids(features: pd.DataFrame) -> pd.DataFrame:
    """
    Take the keyword-level feature DataFrame and return a DataFrame with
    recommended bids and reasons.
    """
    df = features.copy()

    # --- Step 1: Effective ROAS (blend overall and recent) ---
    # Bids were changing during the 30 days, so recent ROAS under the current bid
    # is more relevant. Blend with overall for stability.
    df["effective_ROAS"] = (
        (1 - RECENCY_WEIGHT) * df["ROAS"] + RECENCY_WEIGHT * df["recent_ROAS"]
    )

    # --- Step 2: Ideal bid via ROAS scaling ---
    # Since bid doesn't affect volume (proven), reducing bid reduces spend
    # proportionally while revenue stays the same. ROAS scales inversely with bid.
    # new_bid = current_bid * (current_ROAS / target_ROAS)
    current_bid = df["last_7d_avg_bid"]

    df["ideal_bid"] = np.where(
        df["effective_ROAS"] > 0,
        current_bid * (df["effective_ROAS"] / TARGET_ROAS),
        0.0,
    )

    # --- Step 3: Cap at current bid (never raise) ---
    # Higher bids don't increase volume (correlation ~0 across all match types).
    # Raising a bid only increases CPC and reduces ROAS. No reason to raise.
    df["ideal_bid"] = np.minimum(df["ideal_bid"], current_bid)

    # --- Step 4: Zero-revenue keywords go straight to MIN_BID ---
    # 3 keywords have ROAS = 0 over 30 days. This is a reliable signal (not noise),
    # so confidence dampening doesn't apply. Keep them alive at minimum cost.
    zero_revenue = df["ROAS"] == 0
    df.loc[zero_revenue, "ideal_bid"] = MIN_BID

    # --- Step 5: Dampen change using data_confidence ---
    # Move partway from current bid toward ideal, proportional to confidence.
    # High confidence = trust the data, move fully. Low confidence = be cautious.
    # Zero-revenue keywords are already at MIN_BID and skip dampening.
    change = df["ideal_bid"] - current_bid
    dampened_bid = current_bid + change * df["data_confidence"]
    df["recommended_bid"] = np.where(zero_revenue, MIN_BID, dampened_bid)

    # --- Step 6: Clip to marketplace constraints ---
    df["recommended_bid"] = df["recommended_bid"].clip(MIN_BID, MAX_BID)

    # --- Step 7: Campaign budget enforcement ---
    df = _enforce_budget_constraints(df)

    # --- Step 8: Re-clip after budget scaling (floor only) ---
    df["recommended_bid"] = df["recommended_bid"].clip(lower=MIN_BID)

    # --- Step 9: Generate reason ---
    df["reason"] = _generate_reasons(df, current_bid, zero_revenue)

    # Round final bid to 2 decimal places (cents)
    df["recommended_bid"] = df["recommended_bid"].round(2)

    return df


def _enforce_budget_constraints(df: pd.DataFrame) -> pd.DataFrame:
    """
    If a campaign's estimated daily spend exceeds its budget, scale down all
    bids in that campaign proportionally. Proportional scaling preserves the
    ROAS-based ordering (low-ROAS keywords already have lower bids from Step 2).
    """
    # Estimate new daily spend per keyword: assumes spend scales proportionally with bid.
    # Justified because bid doesn't affect volume -- spend change comes from CPC change only.
    original_bid = df["last_7d_avg_bid"]
    bid_ratio = np.where(
        original_bid > 0,
        df["recommended_bid"] / original_bid,
        0.0,
    )
    df["estimated_new_spend"] = df["avg_daily_spend"] * bid_ratio

    df["budget_scaled"] = False

    for campaign_id, group in df.groupby("campaign_id"):
        budget = group["campaign_daily_budget"].iloc[0]
        estimated_total = group["estimated_new_spend"].sum()

        if estimated_total > budget:
            scale_factor = budget / estimated_total
            idx = group.index
            df.loc[idx, "recommended_bid"] = df.loc[idx, "recommended_bid"] * scale_factor
            df.loc[idx, "budget_scaled"] = True

    return df


def _generate_reasons(
    df: pd.DataFrame, current_bid: pd.Series, zero_revenue: pd.Series
) -> pd.Series:
    """Build a brief reason string for each keyword."""
    reasons = []
    for i, row in df.iterrows():
        if zero_revenue.loc[i]:
            reasons.append("zero revenue over 30 days, set to minimum bid")
            continue

        parts = []

        roas_str = f"ROAS {row['effective_ROAS']:.2f}"
        if row["effective_ROAS"] >= TARGET_ROAS:
            parts.append(f"{roas_str} (profitable)")
        elif row["effective_ROAS"] >= 1.0:
            parts.append(f"{roas_str} (above break-even, mild reduction)")
        else:
            parts.append(f"{roas_str} (below break-even, bid reduced)")

        parts.append(f"confidence {row['data_confidence']:.2f}")

        if row["budget_scaled"]:
            pct_cut = (1 - row["recommended_bid"] / current_bid.loc[i]) * 100
            parts.append(f"budget-scaled (-{pct_cut:.0f}% total)")

        reasons.append("; ".join(parts))

    return pd.Series(reasons, index=df.index)


def format_output(df: pd.DataFrame) -> pd.DataFrame:
    """Select and rename columns for the required output format."""
    output = pd.DataFrame({
        "keyword_id": df.index,
        "keyword_text": df["keyword_text"],
        "current_avg_bid": df["last_7d_avg_bid"].round(2),
        "recommended_bid": df["recommended_bid"],
        "reason": df["reason"],
    })
    return output
