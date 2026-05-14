"""
Data loading and per-keyword feature extraction.

Reads the raw campaign CSV (one row per keyword per day) and produces
a single-row-per-keyword DataFrame with all aggregated features needed
for bid optimization.
"""

import pandas as pd
import numpy as np
from config import RECENT_DAYS, INPUT_CSV


def load_raw_data(path: str = INPUT_CSV) -> pd.DataFrame:
    """Load the raw CSV and parse dates."""
    df = pd.read_csv(path, parse_dates=["date"])
    return df


def compute_keyword_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Aggregate daily rows into one row per keyword_id with all features.
    """
    df = df.sort_values(["keyword_id", "date"])

    # Determine the cutoff date for "recent" metrics to split the data into recent and overall windows.
    max_date = df["date"].max()
    recent_cutoff = max_date - pd.Timedelta(days=RECENT_DAYS - 1)

    # --- Per-keyword aggregation ---
    grouped = df.groupby("keyword_id")

    # Carry over identifying columns so we can group by campaign and include match_type in output.
    # Stable per keyword_id -- same value across all daily rows.
    identity = grouped.agg(
        keyword_text=("keyword_text", "first"),
        campaign_id=("campaign_id", "first"),
        campaign_name=("campaign_name", "first"),
        match_type=("match_type", "first"),
        campaign_daily_budget=("campaign_daily_budget", "first"),
    )

    # Core volume and revenue totals over the full 30-day window.
    # These are the building blocks for ROAS (the optimization target) and diagnostic metrics (CTR, CVR, CPC).
    perf = grouped.agg(
        total_impressions=("impressions", "sum"),
        total_clicks=("clicks", "sum"),
        total_conversions=("conversions", "sum"),
        total_spend=("spend", "sum"),
        total_revenue=("revenue", "sum"),
    )

    # EDA found 2 keywords with only 3 days and 3 with zero revenue -- we need to know how much
    # data each keyword has so the algorithm can dampen bid changes for low-data keywords.
    coverage = grouped.agg(
        days_active=("date", "count"),
        days_with_conversions=("conversions", lambda x: (x > 0).sum()),
    )

    # EDA showed 193/200 keywords had changing bids -- we capture the full bid range and average
    # so the algorithm knows where the bid has been and how much room there is to adjust.
    bid_history = grouped.agg(
        first_bid=("current_bid", "first"),
        last_bid=("current_bid", "last"),
        min_bid=("current_bid", "min"),
        max_bid=("current_bid", "max"),
        avg_bid=("current_bid", "mean"),
    )

    # Last 7 days average bid -- the current bid baseline for recommendations.
    last_7d_bid = (
        df[df["date"] >= recent_cutoff]
        .groupby("keyword_id")["current_bid"]
        .mean()
        .rename("last_7d_avg_bid")
    )

    # Recent performance lets us detect if a keyword is improving or declining, so the algorithm
    # can weight recent trends rather than relying solely on the 30-day average.
    recent_df = df[df["date"] >= recent_cutoff]
    recent_perf = recent_df.groupby("keyword_id").agg(
        recent_clicks=("clicks", "sum"),
        recent_conversions=("conversions", "sum"),
        recent_spend=("spend", "sum"),
        recent_revenue=("revenue", "sum"),
    )

    # Revenue volatility is the strongest predictor of unreliable ROAS (correlation +0.265 with
    # ROAS instability). High-volatility keywords have 6x larger ROAS gaps than low-volatility ones.
    volatility = grouped.agg(
        revenue_std=("revenue", "std"),
    )

    # --- Assemble all features ---
    features = (
        identity
        .join(perf)
        .join(coverage)
        .join(bid_history)
        .join(last_7d_bid)
        .join(recent_perf)
        .join(volatility)
    )

    # EDA found 2 keywords with only 3 days whose data may not overlap with the 7-day recency window.
    # For bid baseline, fall back to overall avg_bid (all the data they have).
    features["last_7d_avg_bid"] = features["last_7d_avg_bid"].fillna(features["avg_bid"])
    # For recent performance, fill with overall totals scaled to 7 days rather than 0.
    # Zero would misrepresent "no data" as "zero performance" and unfairly penalize these keywords.
    days = features["days_active"]
    scale = np.where(days > 0, RECENT_DAYS / days, 0)
    features["recent_spend"] = features["recent_spend"].fillna(features["total_spend"] * scale)
    features["recent_revenue"] = features["recent_revenue"].fillna(features["total_revenue"] * scale)
    features["recent_clicks"] = features["recent_clicks"].fillna(features["total_clicks"] * scale)
    features["recent_conversions"] = features["recent_conversions"].fillna(features["total_conversions"] * scale)

    # ROAS is the primary optimization target. CVR and CPC feed into algorithm features (max_profitable_bid,
    # bid_to_CPC_ratio). CTR is diagnostic only -- useful for the output reason column.
    features["ROAS"] = np.where(
        features["total_spend"] > 0,
        features["total_revenue"] / features["total_spend"],
        0.0,
    )
    features["CTR"] = np.where(
        features["total_impressions"] > 0,
        features["total_clicks"] / features["total_impressions"],
        0.0,
    )
    features["CVR"] = np.where(
        features["total_clicks"] > 0,
        features["total_conversions"] / features["total_clicks"],
        0.0,
    )
    features["CPC"] = np.where(
        features["total_clicks"] > 0,
        features["total_spend"] / features["total_clicks"],
        0.0,
    )

    # Recent ROAS lets the algorithm compare current trajectory to overall performance
    # and favor keywords that are trending up.
    features["recent_ROAS"] = np.where(
        features["recent_spend"] > 0,
        features["recent_revenue"] / features["recent_spend"],
        0.0,
    )

    # avg_revenue_per_conversion tells us how valuable each sale is -- a $100 product can tolerate
    # higher bids than a $10 product. avg_daily_spend is needed for budget constraint calculations.
    features["avg_revenue_per_conversion"] = np.where(
        features["total_conversions"] > 0,
        features["total_revenue"] / features["total_conversions"],
        0.0,
    )
    features["avg_daily_spend"] = np.where(
        features["days_active"] > 0,
        features["total_spend"] / features["days_active"],
        0.0,
    )

    # Ratio > 1 means we're paying less than our bid (auction dynamics). Tells the algorithm
    # how much slack exists -- a high ratio means we can lower the bid without losing clicks.
    features["bid_to_CPC_ratio"] = np.where(
        features["CPC"] > 0,
        features["last_7d_avg_bid"] / features["CPC"],
        0.0,
    )

    # The theoretical maximum bid where revenue per click equals cost per click (ROAS = 1).
    # Any bid above this is mathematically losing money -- gives the algorithm a hard upper bound.
    features["max_profitable_bid"] = (
        features["avg_revenue_per_conversion"] * features["CVR"]
    )

    # Campaign-level spend and budget utilization are needed because the assignment requires
    # total recommended spend per campaign to not exceed its daily budget.
    campaign_spend = (
        features.groupby("campaign_id")["avg_daily_spend"]
        .sum()
        .rename("campaign_total_daily_spend")
    )
    features = features.join(campaign_spend, on="campaign_id")

    features["campaign_budget_utilization"] = np.where(
        features["campaign_daily_budget"] > 0,
        features["campaign_total_daily_spend"] / features["campaign_daily_budget"],
        0.0,
    )
    features["keyword_spend_share"] = np.where(
        features["campaign_total_daily_spend"] > 0,
        features["avg_daily_spend"] / features["campaign_total_daily_spend"],
        0.0,
    )

    # EDA found keywords with as few as 3 days and 4 clicks -- the algorithm must not make aggressive
    # changes on thin data. This composite score (0-1) controls how much the algorithm trusts each keyword.
    # Evidence-based weights: revenue_std has the strongest correlation (+0.265) with ROAS instability
    # (6x gap between low and high volatility). Total clicks has moderate effect (-0.112), with the
    # biggest jump between Q1 and Q2. Days active and conversion days show near-zero correlation.
    max_clicks = features["total_clicks"].max()
    max_rev_std = features["revenue_std"].max()

    norm_clicks = features["total_clicks"] / max_clicks if max_clicks > 0 else 0
    norm_volatility = features["revenue_std"] / max_rev_std if max_rev_std > 0 else 0

    # Clicks increase confidence; volatility decreases it.
    features["data_confidence"] = (
        0.6 * norm_clicks + 0.4 * (1 - norm_volatility)
    ).clip(0, 1)

    # Round floating point columns for readability
    float_cols = features.select_dtypes(include=[np.floating]).columns
    features[float_cols] = features[float_cols].round(4)

    return features


def load_and_extract_features(path: str = INPUT_CSV) -> pd.DataFrame:
    """Convenience function: load raw data and return keyword-level features."""
    raw = load_raw_data(path)
    features = compute_keyword_features(raw)
    return features
