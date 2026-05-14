"""
Bid Optimization Algorithm.

Produces one recommended bid per keyword, optimizing for ROAS while respecting
marketplace constraints and campaign budgets.

Important limitation: This system optimizes from observational data rather than
causal auction experiments. The bid-performance relationships are correlational.
Ad auction systems involve delayed effects, competitor dynamics, seasonality,
ad-rank interactions, and nonlinear responses that observational data cannot
fully capture. Recommendations should be validated with controlled experiments.

Algorithm steps:
  1. Compute effective ROAS (blend overall + recent)
  2. Compute ideal bid via ROAS scaling
  3. Allow controlled increases for high-ROAS, high-confidence, low-spend keywords
  4. Handle zero-revenue keywords (set to MIN_BID)
  5. Dampen change using data_confidence
  6. Clip to [MIN_BID, MAX_BID]
  7. Enforce campaign budget constraints (ROAS-prioritized scaling)
  8. Re-clip to MIN_BID after budget scaling
  9. Generate reason column
"""

import numpy as np
import pandas as pd
from config import (
    MIN_BID,
    MAX_BID,
    TARGET_ROAS,
    RECENCY_WEIGHT,
    BID_INCREASE_ROAS_THRESHOLD,
    BID_INCREASE_CONFIDENCE_THRESHOLD,
    BID_INCREASE_MAX_SPEND_SHARE,
    BID_INCREASE_MAX_PERCENT,
)


def compute_recommended_bids(features: pd.DataFrame) -> pd.DataFrame:
    """
    Take the keyword-level feature DataFrame and return a DataFrame with
    recommended bids and reasons.
    """
    df = features.copy()

    # --- Step 1: Effective ROAS (blend overall and recent) ---
    df["effective_ROAS"] = (
        (1 - RECENCY_WEIGHT) * df["ROAS"] + RECENCY_WEIGHT * df["recent_ROAS"]
    )

    # --- Step 2: Ideal bid via ROAS scaling ---
    # ROAS scales inversely with bid when volume is constant.
    # new_bid = current_bid * (current_ROAS / target_ROAS)
    current_bid = df["last_7d_avg_bid"]

    df["ideal_bid"] = np.where(
        df["effective_ROAS"] > 0,
        current_bid * (df["effective_ROAS"] / TARGET_ROAS),
        0.0,
    )

    # --- Step 3: Controlled bid increases for strong performers ---
    # Historical data shows higher bids generally don't correlate with more volume,
    # but this is an observational finding, not a causal guarantee. In auction
    # systems, higher bids can unlock better placement and more impressions.
    # We allow modest increases only for keywords that meet ALL criteria:
    #   - High ROAS (clearly profitable, room to absorb higher CPC)
    #   - High confidence (signal is trustworthy)
    #   - Low spend share (not already consuming a large share of campaign budget)
    eligible_for_increase = (
        (df["effective_ROAS"] >= BID_INCREASE_ROAS_THRESHOLD)
        & (df["data_confidence"] >= BID_INCREASE_CONFIDENCE_THRESHOLD)
        & (df["keyword_spend_share"] <= BID_INCREASE_MAX_SPEND_SHARE)
    )

    max_allowed_bid = current_bid * (1 + BID_INCREASE_MAX_PERCENT)
    df["ideal_bid"] = np.where(
        eligible_for_increase,
        np.minimum(df["ideal_bid"], max_allowed_bid),
        np.minimum(df["ideal_bid"], current_bid),
    )
    df["bid_increased"] = eligible_for_increase & (df["ideal_bid"] > current_bid)

    # --- Step 4: Zero-revenue keywords go straight to MIN_BID ---
    zero_revenue = df["ROAS"] == 0
    df.loc[zero_revenue, "ideal_bid"] = MIN_BID
    df.loc[zero_revenue, "bid_increased"] = False

    # --- Step 5: Dampen change using data_confidence ---
    # Move partway from current bid toward ideal, proportional to confidence.
    # For increases, dampening still applies (prevents over-aggressive scaling).
    change = df["ideal_bid"] - current_bid
    dampened_bid = current_bid + change * df["data_confidence"]
    df["recommended_bid"] = np.where(zero_revenue, MIN_BID, dampened_bid)

    # --- Step 6: Clip to marketplace constraints ---
    df["recommended_bid"] = df["recommended_bid"].clip(MIN_BID, MAX_BID)

    # --- Step 7: Campaign budget enforcement (ROAS-prioritized) ---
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
    ROAS-prioritized budget enforcement. When a campaign exceeds its budget,
    keywords are ranked by effective ROAS. The weakest keywords are cut first
    (down to MIN_BID), protecting the strongest performers as much as possible.

    This avoids the problem of proportional scaling where profitable keywords
    are punished equally with unprofitable ones.
    """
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

        if estimated_total <= budget:
            continue

        excess = estimated_total - budget
        idx = group.index

        # Rank keywords: weakest ROAS first (these get cut first)
        ranked = group.sort_values("effective_ROAS", ascending=True)

        remaining_excess = excess
        for kw_idx in ranked.index:
            if remaining_excess <= 0:
                break

            kw_spend = df.loc[kw_idx, "estimated_new_spend"]
            kw_current_bid = df.loc[kw_idx, "recommended_bid"]

            # Maximum we can save from this keyword: reduce it to MIN_BID
            min_bid_ratio = MIN_BID / original_bid.loc[kw_idx] if original_bid.loc[kw_idx] > 0 else 0
            min_spend = df.loc[kw_idx, "avg_daily_spend"] * min_bid_ratio
            max_savings = kw_spend - min_spend

            if max_savings <= 0:
                continue

            if remaining_excess >= max_savings:
                # Cut this keyword all the way to MIN_BID
                df.loc[kw_idx, "recommended_bid"] = MIN_BID
                df.loc[kw_idx, "estimated_new_spend"] = min_spend
                remaining_excess -= max_savings
            else:
                # Partially cut this keyword to cover the remaining excess
                needed_spend = kw_spend - remaining_excess
                if df.loc[kw_idx, "avg_daily_spend"] > 0:
                    needed_ratio = needed_spend / df.loc[kw_idx, "avg_daily_spend"]
                    new_bid = original_bid.loc[kw_idx] * needed_ratio
                    df.loc[kw_idx, "recommended_bid"] = max(new_bid, MIN_BID)
                    df.loc[kw_idx, "estimated_new_spend"] = needed_spend
                remaining_excess = 0

            df.loc[kw_idx, "budget_scaled"] = True

        # If there's still excess after cutting all to MIN_BID (rare edge case),
        # apply proportional scaling to remaining keywords
        if remaining_excess > 0:
            new_total = df.loc[idx, "estimated_new_spend"].sum()
            if new_total > budget and new_total > 0:
                final_scale = budget / new_total
                df.loc[idx, "recommended_bid"] = df.loc[idx, "recommended_bid"] * final_scale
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

        if row.get("bid_increased", False):
            pct_increase = (row["recommended_bid"] / current_bid.loc[i] - 1) * 100
            parts.append(f"bid increased (+{pct_increase:.0f}%, strong performer)")
        elif row["budget_scaled"]:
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
