"""
Bid Optimization Engine - Entry Point

Loads campaign data, extracts per-keyword features, optimizes bids for ROAS,
enforces campaign budget constraints, and outputs recommended bids.
"""

import os
from data_loader import load_and_extract_features
from bid_optimizer import compute_recommended_bids, format_output
from validate_output import validate
from config import OUTPUT_CSV, FEATURES_CSV, OUTPUT_DIR, TARGET_ROAS


def main():
    print("=" * 60)
    print("Bid Optimization Engine")
    print("=" * 60)

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # Step 1: Load data and extract features
    print("\n[Step 1] Loading data and extracting keyword features...")
    features = load_and_extract_features()
    print(f"  Loaded {len(features)} keywords across "
          f"{features['campaign_id'].nunique()} campaigns.")
    features.to_csv(FEATURES_CSV)
    print(f"  Feature set exported to {FEATURES_CSV}")

    # Step 2: Compute recommended bids
    print(f"\n[Step 2] Optimizing bids (target ROAS = {TARGET_ROAS})...")
    results = compute_recommended_bids(features)

    bid_changes = results["recommended_bid"] - results["last_7d_avg_bid"]
    lowered = (bid_changes < -0.01).sum()
    raised = (bid_changes > 0.01).sum()
    maintained = (bid_changes.abs() <= 0.01).sum()
    print(f"  Bids lowered: {lowered}")
    print(f"  Bids raised: {raised}")
    print(f"  Bids maintained: {maintained}")
    print(f"  Avg bid change: ${bid_changes.mean():.2f}")

    # Step 3: Export output
    print(f"\n[Step 3] Exporting recommendations to {OUTPUT_CSV}...")
    output = format_output(results)
    output.to_csv(OUTPUT_CSV, index=False)
    print(f"  Wrote {len(output)} recommendations.")

    # Summary
    print("\n" + "-" * 60)
    print("Summary:")
    print(f"  Avg current bid:     ${results['last_7d_avg_bid'].mean():.2f}")
    print(f"  Avg recommended bid: ${results['recommended_bid'].mean():.2f}")
    print(f"  Budget-scaled keywords: {results['budget_scaled'].sum()}")
    print(f"  Keywords at minimum (${results['recommended_bid'].min():.2f}): "
          f"{(results['recommended_bid'] <= 0.21).sum()}")

    # Step 4: Validate output invariants
    print("\n[Step 4] Validating output...")
    validate()
    print("  All checks passed (bid bounds, one row per keyword, "
          "no nulls, budget compliance).")

    print("\n" + "=" * 60)
    print("Done.")
    print("=" * 60)


if __name__ == "__main__":
    main()
