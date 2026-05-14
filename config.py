"""
Configuration constants for the Bid Optimization Engine.
"""

# Marketplace constraints
MIN_BID = 0.20
MAX_BID = 15.00

# Recency window: how many recent days to use for "recent" metrics and bid baseline
RECENT_DAYS = 7

# Algorithm parameters
# Target ROAS: each dollar spent should return this many dollars.
# 1.0 = break-even (too conservative), 2.0 = aggressive (pushes most keywords to minimum).
# 1.5 targets moderate profitability -- drives meaningful cuts for the 128 unprofitable keywords
# while keeping the portfolio active.
TARGET_ROAS = 1.5

# Recency blend: weight given to recent_ROAS vs overall ROAS.
# Bids were changing during the 30 days (193/200 keywords), so recent ROAS under the current
# bid is more relevant than overall ROAS under various past bids. 0.3 is mild enough that
# noisy 7-day data can't dominate.
RECENCY_WEIGHT = 0.3

# Controlled bid increase parameters.
# Allow increases only when all three conditions are met:
#   1. effective_ROAS >= BID_INCREASE_ROAS_THRESHOLD (keyword is clearly profitable)
#   2. data_confidence >= BID_INCREASE_CONFIDENCE_THRESHOLD (we trust the signal)
#   3. keyword spend share of campaign budget <= BID_INCREASE_MAX_SPEND_SHARE (not already dominant)
BID_INCREASE_ROAS_THRESHOLD = 2.0
BID_INCREASE_CONFIDENCE_THRESHOLD = 0.5
BID_INCREASE_MAX_SPEND_SHARE = 0.15
BID_INCREASE_MAX_PERCENT = 0.15  # cap increase at +15% of current bid

# Input / Output paths
INPUT_CSV = "campaign_data.csv"
OUTPUT_DIR = "output"
FEATURES_CSV = "output/keyword_features.csv"
OUTPUT_CSV = "output/recommended_bids.csv"
