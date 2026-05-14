"""
Exploratory Data Analysis (EDA).

Its purpose is to understand the raw data structure, identify edge cases, and surface insights that guide
which features to build.

"""

import pandas as pd
import numpy as np

RAW_CSV = "campaign_data.csv"


def main():
    df = pd.read_csv(RAW_CSV, parse_dates=["date"])

    print("=" * 60)
    print("EXPLORATORY DATA ANALYSIS (Raw Data)")
    print("=" * 60)

    # --- Dataset shape ---
    print(f"\nTotal rows: {len(df)}")
    print(f"Columns: {', '.join(df.columns)}")
    print(f"Date range: {df['date'].min().date()} to {df['date'].max().date()}")
    print(f"Unique keyword_ids: {df['keyword_id'].nunique()}")
    print(f"Unique keyword_texts: {df['keyword_text'].nunique()}")
    print(f"Unique campaigns: {df['campaign_id'].nunique()}")
    print(f"Match types: {', '.join(sorted(df['match_type'].unique()))}")

    # --- Keyword ID vs keyword text uniqueness ---
    # Check if keyword_id maps 1:1 to keyword_text; if not, we must decide which column to aggregate by when building features, since the same text with different match types behaves as separate ad entries.
    print("\n--- Keyword texts with multiple IDs ---")
    text_groups = df.groupby("keyword_text")["keyword_id"].apply(
        lambda x: sorted(x.unique())
    )
    multi_id = text_groups[text_groups.apply(len) > 1]
    print(f"Count: {len(multi_id)} keyword texts appear under multiple IDs")
    for text, ids in multi_id.items():
        rows = df[df["keyword_text"] == text]
        match_types = sorted(rows["match_type"].unique())
        campaigns = sorted(rows["campaign_id"].unique())
        print(f"  '{text}' => IDs: {', '.join(ids)} | "
              f"match_types: {', '.join(match_types)} | "
              f"campaigns: {', '.join(campaigns)}")

    # --- Keywords per match type ---
    # Check how keywords distribute across match types; if one type dominates or behaves very differently,
    # we may need to build match-type-specific features or set different ROAS targets in the algorithm.
    print("\n--- Keywords per match type ---")
    mt_counts = df.groupby("match_type")["keyword_id"].nunique()
    for mt, count in mt_counts.items():
        print(f"  {mt}: {count} keywords")

    # --- Days per keyword (data completeness) ---
    # Check how many days of history each keyword has; keywords with few days have unreliable metrics,
    # so we need a data confidence feature to dampen bid changes for them in the algorithm.
    print("\n--- Days per keyword ---")
    days_per_kw = df.groupby("keyword_id")["date"].count()
    print(f"Min: {days_per_kw.min()}, Max: {days_per_kw.max()}, "
          f"Mean: {days_per_kw.mean():.1f}")
    for count, num_kw in sorted(days_per_kw.value_counts().items()):
        if count < 30:
            print(f"  {count} days: {num_kw} keywords")
    print(f"  30 days: {(days_per_kw == 30).sum()} keywords")

    # --- Edge cases: zero clicks, zero revenue ---
    # Identify keywords that never converted or never got clicks; these can't produce meaningful ROAS,
    # so the algorithm needs a separate strategy for them (e.g., reduce bid toward minimum).
    print("\n--- Edge cases ---")
    kw_totals = df.groupby("keyword_id").agg(
        text=("keyword_text", "first"),
        match=("match_type", "first"),
        campaign=("campaign_id", "first"),
        clicks=("clicks", "sum"),
        revenue=("revenue", "sum"),
    )
    print(f"Keywords with zero total clicks: {(kw_totals['clicks'] == 0).sum()}")
    zero_rev = kw_totals[(kw_totals["clicks"] > 0) & (kw_totals["revenue"] == 0)]
    print(f"Keywords with clicks but zero revenue: {len(zero_rev)}")
    for kid, row in zero_rev.iterrows():
        print(f"  {kid}: {row['text']} | clicks={row['clicks']}, "
              f"match={row['match']}, campaign={row['campaign']}")

    # --- Bid stability ---
    # Check if bids stayed constant or changed over the 30 days; if they changed, we need to decide whether
    # to use the latest bid, an average, or a recent window as the baseline for our bid recommendation feature.
    print("\n--- Bid stability ---")
    bid_changes = df.groupby("keyword_id")["current_bid"].nunique()
    print(f"Keywords with constant bid: {(bid_changes == 1).sum()}")
    print(f"Keywords with changing bids: {(bid_changes > 1).sum()}")
    print(f"Overall bid range: ${df['current_bid'].min():.2f} - "
          f"${df['current_bid'].max():.2f}")
    sample_kw = bid_changes[bid_changes > 1].index[:3]
    for kid in sample_kw:
        bids = df[df["keyword_id"] == kid]["current_bid"]
        print(f"  {kid}: ${bids.min():.2f} - ${bids.max():.2f} "
              f"({bids.nunique()} distinct values)")

    # --- Campaign overview ---
    print("\n--- Campaign overview ---")
    camp = df.groupby("campaign_id").agg(
        name=("campaign_name", "first"),
        budget=("campaign_daily_budget", "first"),
        keywords=("keyword_id", "nunique"),
    ).sort_values("budget", ascending=False)
    for cid, row in camp.iterrows():
        per_kw = row["budget"] / row["keywords"]
        print(f"  {cid} {row['name']:30s}: budget=${row['budget']:.0f}, "
              f"keywords={row['keywords']}, ~${per_kw:.1f}/keyword/day")

    # --- Basic performance snapshot ---
    print("\n--- Basic performance snapshot (raw daily averages) ---")
    print(f"  Avg daily impressions per keyword: "
          f"{df['impressions'].mean():.0f}")
    print(f"  Avg daily clicks per keyword: {df['clicks'].mean():.1f}")
    print(f"  Avg daily conversions per keyword: {df['conversions'].mean():.2f}")
    print(f"  Avg daily spend per keyword: ${df['spend'].mean():.2f}")
    print(f"  Avg daily revenue per keyword: ${df['revenue'].mean():.2f}")

    print("\n" + "=" * 60)
    print("EDA complete. Findings inform the feature set design.")
    print("=" * 60)


if __name__ == "__main__":
    main()
