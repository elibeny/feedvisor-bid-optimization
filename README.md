# Bid Optimization Engine

A Python-based system that analyzes historical advertising campaign data and recommends optimized keyword bids to maximize ROAS (Return on Ad Spend).

## Quick Start

```bash
git clone <your-repo>
pip install -r requirements.txt
python main.py
```

The program reads `campaign_data.csv`, analyzes 30 days of keyword performance, and outputs recommended bids to `output/recommended_bids.csv`.

## Project Structure

```
eda.py                 - Exploratory data analysis on raw data (Phase 1)
data_loader.py         - Data loading and per-keyword feature extraction (Phase 2)
feature_analysis.py    - Analysis of extracted features (Phase 3)
confidence_analysis.py - Evidence analysis for data_confidence weights (Phase 2)
bid_volume_analysis.py - Verify bid-volume relationship by match type (Phase 3)
bid_optimizer.py       - Core bid optimization algorithm and budget enforcement (Phases 4-5)
config.py              - Constants and configuration (bid limits, thresholds)
main.py                - Entry point that runs the full pipeline
requirements.txt       - Python dependencies
campaign_data.csv      - Input dataset (provided)
output/                - Generated output directory
  keyword_features.csv - Extracted feature set (200 keywords)
  recommended_bids.csv - Final bid recommendations
```

## Approach

### Phase 1: Exploratory Data Analysis (run `python eda.py` to reproduce)

Before building any features, we explored the raw dataset to understand its structure, edge cases, and what signals are available. The dataset contains 5,909 rows representing daily performance for 200 unique keyword IDs across 10 campaigns over 30 days (Feb 1 - Mar 2, 2025).

Key findings:

- **200 unique keyword_ids but only 182 unique keyword_texts.** 18 keyword texts appear under multiple IDs because they exist with different match types (exact/phrase/broad) or in different campaigns. Each keyword_id is treated as a separate optimization target to produce actionable and useable bid reccomendations.
- **Match types matter.** Based on domain research, the three match types (exact, phrase, broad) represent different audience targeting strategies:
  - *Exact:* Ad shows only when someone searches the exact keyword. Most precise, usually highest conversion rate, lowest volume.
  - *Phrase:* Ad shows when the search contains the keyword phrase. Medium reach.
  - *Broad:* Ad shows for related searches. Widest reach, but usually lowest conversion rate and most irrelevant traffic.
- **Not all keywords have equal data.** 186 keywords have the full 30 days of history, but 2 keywords have only 3 days. The algorithm must be conservative with low-data keywords.
- **Bids were actively changing.** 193 out of 200 keywords had their bids adjusted during the 30-day window, indicating prior optimization was happening. This means we cannot treat bids as static and must decide how to compute a current bid baseline (addressed in Phase 2).
- **3 keywords generated clicks but zero revenue** across the entire period -- zero performers that need special handling.
- **Campaign budgets vary significantly**, creating uneven budget pressure across campaigns:

  | Campaign | Budget | Keywords | $/keyword/day |
  |----------|--------|----------|---------------|
  | C009 Electronics Deals | $500 | 27 | ~$18.50 |
  | C003 Home & Kitchen | $400 | 26 | ~$15.40 |
  | C007 Beauty & Personal Care | $350 | 17 | ~$20.60 |
  | C001 Headphones & Audio | $300 | 20 | ~$15.00 |
  | C002 Phone Accessories | $250 | 24 | ~$10.40 |
  | C004 Fitness & Outdoors | $200 | 23 | ~$8.70 |
  | C006 Office Supplies | $180 | 15 | ~$12.00 |
  | C005 Kids & Toys | $150 | 14 | ~$10.70 |
  | C008 Pet Supplies | $120 | 23 | ~$5.20 |
  | C010 Garden & Tools | $80 | 11 | ~$7.30 |

  Campaigns with low budget per keyword (e.g., Pet Supplies at ~$5.20) leave very little room per keyword, because when the daily budget is spread thin across many keywords, each keyword can only afford a low bid before the total estimated spend exceeds the campaign limit. This means the budget constraint step will need to cut bids more aggressively there compared to campaigns with more headroom (e.g., Beauty & Personal Care at ~$20.60).

- **Current bids range from $0.43 to $6.82**, well within the marketplace constraints ($0.20 min, $15.00 max). No existing bids are near the edges, meaning constraints are not currently binding.

### Phase 2: Feature Extraction

The EDA findings directly informed which features to build. Before computing features, two time-window parameters had to be decided based on EDA insights:

**Recency window (7 days):** Both the bid baseline and recent performance metrics use the same 7-day window. The EDA showed that 193/200 keywords had changing bids, so we cannot use a single-day or full-period average as the current bid. We considered: (A) last day's bid -- most current but could be a one-day anomaly, (B) average of last 7 days -- stable and reflects recent intent, or (C) average of all 30 days -- stable but may not reflect current positioning. We chose **Option B**. Seven days covers ~25% of the 30-day period, giving enough data points for a reliable recent performance signal while staying close to the most recent bid positioning. It also aligns with a natural weekly cycle. The assignment output column `current_avg_bid` implies an average is expected.

For each of the 200 keywords, we compute a set of features from the raw daily data (exported to `output/keyword_features.csv` for inspection):

**Performance metrics:** total impressions, clicks, conversions, spend, revenue, ROAS, CTR (click-through rate, output context only), CVR (conversion rate), CPC (cost per click).

**Data coverage:** days active, days with conversions.

**Bid history:** first bid, last bid, min/max/average bid, last-7-day average bid (current bid baseline). First/last/min/max are output context only -- the algorithm uses `last_7d_avg_bid` as the baseline and `avg_bid` as a fallback for sparse keywords.

**Recency signals:** recent (last 7 days) clicks, conversions, spend, revenue, and ROAS -- to capture whether performance is improving or declining. For the 2 keywords with only 3 days of data whose history may not overlap with the 7-day window, we fall back to overall averages scaled to 7 days rather than filling with zero. Zero would misrepresent "no data" as "zero performance" and cause the algorithm to aggressively cut bids on keywords that may simply be new.

**Economics:** average revenue per conversion, average daily spend, bid-to-CPC ratio (how much of our max bid we're actually paying), max profitable bid (revenue per click -- the break-even CPC where ROAS = 1.0). Note: this is a CPC-level concept, not a bid-level one. Since actual CPC is ~68% of the bid on average, a keyword's bid can exceed its max profitable bid and still be profitable. We use it as a conservative upper bound -- if the bid is above this value, the keyword is in risky territory.

**Volatility:** standard deviation of daily revenue. Revenue volatility turned out to be the strongest predictor of ROAS instability (see below).

**Campaign context:** campaign daily budget, campaign total daily spend, budget utilization rate, keyword's share of campaign spend.

**Data confidence score:** a composite score (0 to 1) that controls how aggressively the algorithm adjusts bids. Low-confidence keywords get conservative, minimal changes. The initial candidate factors were: total clicks, days active, days with conversions, and revenue volatility. Rather than assigning arbitrary equal weights, we asked: **which of these factors actually predicts whether a keyword's ROAS is reliable?** We measured this by computing the gap between each keyword's recent ROAS and its overall ROAS -- a smaller gap means stable, trustworthy performance (run `python confidence_analysis.py` to reproduce):

- **Revenue volatility** had the strongest correlation (+0.265) with ROAS instability. High-volatility keywords showed a 6x larger ROAS gap (0.81) than low-volatility keywords (0.14). This is the dominant factor.
- **Total clicks** had a moderate correlation (-0.112). Keywords with very few clicks had notably less stable ROAS, but the effect plateaus after the lowest quartile.
- **Days active** and **days with conversions** showed near-zero correlation (-0.009 and -0.024) and were excluded.

The resulting formula: `data_confidence = 0.6 * norm_clicks + 0.4 * (1 - norm_volatility)`. Higher clicks increase confidence; higher revenue volatility decreases it.

### Phase 3: Feature Analysis (run `python feature_analysis.py` to reproduce)

After extracting features, we analyzed them to surface insights that guide the algorithm design:

**Most keywords are unprofitable.** 128 out of 200 keywords have ROAS below 1.0 (spending more than they earn). Only 31 keywords have ROAS above 2.0. The median ROAS is 0.72. This means the primary optimization opportunity is reducing waste, not scaling winners.

**152 out of 197 revenue-generating keywords have bids above their break-even CPC** (max profitable bid). This does not mean they are all losing money -- since actual CPC is ~68% of the bid, some are still profitable. But it means their bids are set higher than what each click earns on average, and they are relying on auction dynamics to stay profitable. These keywords have room to lower bids.

**Higher bids do not bring more volume.** Correlation between daily bid and impressions is +0.003 (essentially zero). Correlation between bid and clicks is -0.091 (slightly negative). Even within the same keyword, day-to-day bid increases show no meaningful impact on impressions or clicks (-0.009 and +0.001). Higher bids simply raise cost without increasing traffic. This was verified per match type -- exact, phrase, and broad all show the same pattern (run `python bid_volume_analysis.py` to reproduce).

**Higher bids strongly correlate with worse ROAS.** Bid quartile analysis shows this clearly:

| Bid Quartile | Avg ROAS | Avg CPC | Avg Conversions |
|---|---|---|---|
| Q1 (lowest bids) | 2.44 | $0.78 | 28.2 |
| Q2 | 1.23 | $1.50 | 24.6 |
| Q3 | 0.73 | $2.34 | 23.6 |
| Q4 (highest bids) | 0.57 | $3.49 | 19.5 |

Low-bid keywords are 4x more profitable than high-bid keywords while generating more conversions. This was verified per match type -- exact (4.3x), phrase (4.8x), and broad (4.8x) all show the same pattern (run `python bid_volume_analysis.py` to reproduce).

**Actual CPC is about 68% of the bid on average** (bid-to-CPC ratio of 1.46). The auction mechanism means you rarely pay your full bid, but reducing the bid still reduces CPC proportionally.

**All 10 campaigns are currently over budget**, ranging from 1.66x (Beauty & Personal Care) to 4.79x (Pet Supplies). Budget constraint enforcement will require significant bid reductions.

**Performance trends are mixed** -- 102 keywords show improving recent ROAS vs. overall, 84 show declining. No dominant trend in either direction.

**ROAS differences by match type are modest.** Exact match averages 1.40, phrase 1.10, broad 1.23. We considered two approaches: (A) let ROAS capture the match type effect implicitly, or (B) set different ROAS targets per match type to avoid penalizing broad keywords unfairly. We chose **Option A** -- a single ROAS-based optimization regardless of match type -- because the differences are small and the assignment objective is to optimize ROAS directly. Match type is included in the output for context.

**Spend is not dominated by a few keywords.** The top keyword in each campaign consumes 7-22% of campaign spend, and the top 3 account for 21-46%. No single keyword dominates any campaign, which means the budget enforcement step can adjust bids proportionally across keywords rather than needing special handling for dominant spenders.

**Conversion values vary 11x** -- from $6.08 to $67.97 per conversion (median $30.00). Keywords selling expensive products can afford higher bids because each sale returns more revenue. The algorithm uses this through `max_profitable_bid` (revenue per click), which naturally scales with conversion value.

### Phase 4: Bid Optimization Algorithm

The algorithm uses ROAS-based bid scaling, justified by the Phase 3 finding that higher bids don't increase volume. Since bid changes only affect cost (not traffic), ROAS scales inversely with bid, and the optimal bid can be computed directly.

**Step 1: Effective ROAS.** Blend overall ROAS (30-day, stable) with recent ROAS (7-day, current bid context): `effective_ROAS = 0.7 * ROAS + 0.3 * recent_ROAS`. The 30% recent weight acknowledges that bids were changing (193/200 keywords), so the ROAS under the current bid is more relevant than the ROAS under past bids. The 70% overall weight provides stability since 7 days is noisier than 30.

**Step 2: Ideal bid.** `ideal_bid = current_bid * (effective_ROAS / target_ROAS)`. Target ROAS is 1.5, meaning each dollar spent should return $1.50. This targets moderate profitability -- 1.0 (break-even) would not optimize, 2.0 would push most keywords to minimum bids. Example: a keyword with ROAS 0.5 gets its bid cut to 33% of current; a keyword with ROAS 1.5 keeps its bid.

**Step 3: Cap at current bid.** The ideal bid is capped at the current bid -- the algorithm never raises bids. This is the most strongly justified decision: three independent analyses proved higher bids don't increase volume, across all match types, at daily, keyword-level, and within-keyword levels. Raising a bid would only increase CPC.

**Step 4: Zero-revenue keywords.** 3 keywords generated clicks but zero revenue over the entire 30-day period. Their ROAS = 0 is a reliable signal (not a data quality issue), so they bypass confidence dampening and are set directly to the minimum bid ($0.20). This keeps them alive at minimum cost.

**Step 5: Confidence dampening.** `recommended_bid = current_bid + (ideal_bid - current_bid) * data_confidence`. Instead of jumping to the ideal bid, we move partway, proportional to how much we trust the data. A keyword with confidence 0.9 moves 90% of the way; one with 0.3 moves only 30%. This satisfies the requirement to handle low-data keywords carefully.

**Step 6: Clip to constraints.** Bids are clipped to [$0.20, $15.00]. Since the algorithm only lowers bids and current bids max out at $6.82, only the $0.20 floor is relevant.

### Phase 5: Budget Constraint Enforcement

After ROAS-based optimization, each campaign's estimated daily spend is checked against its budget. The estimation assumes spend scales proportionally with bid (justified by the finding that volume doesn't change with bid -- spend change comes purely from CPC).

If a campaign's estimated spend exceeds its budget, all bids in that campaign are scaled down by the same factor: `scale_factor = budget / estimated_spend`. This proportional approach was chosen because Phase 3 showed no single keyword dominates any campaign's spend (top keyword is 7-22%), so proportional scaling is fair and preserves the ROAS-based ordering.

**Result:** All 10 campaigns were over budget even after ROAS optimization (since they were 1.66-4.79x overspending). Budget enforcement brought all campaigns to ~1.0x utilization. Average bid dropped from $2.96 to $1.27. All 200 keywords had their bids lowered.

**Known limitation:** Proportional budget scaling treats profitable and unprofitable keywords equally within a campaign. In heavily over-budget campaigns (e.g., Pet Supplies at 4.79x), this means profitable keywords (ROAS > 1.5) also get significant cuts. 17 profitable keywords had their bids cut by more than 50% due to budget enforcement. An alternative approach (cutting from low-ROAS keywords first) would protect profitable keywords but creates harsher cliffs and adds complexity. We chose proportional scaling for simplicity and transparency.

## Key Assumptions

1. **Optimize per keyword_id, not keyword_text.** The same search term with different match types or in different campaigns is treated independently because performance characteristics differ.
2. **Last 7 days as bid baseline and recency window.** Since bids were actively changing (193/200 keywords), we use the average of the last 7 days for both the current bid baseline and recent performance metrics. One unified window avoids unjustified complexity.
3. **ROAS as the primary metric.** As specified in the assignment, the goal is to maximize return on ad spend. We do not optimize for volume (impressions/clicks) independently.
4. **Historical performance predicts near-future performance.** The 30-day window is assumed to be representative. Seasonal shifts, competitor changes, or market disruptions could invalidate this.
5. **Bid and spend are roughly proportional.** Reducing a bid reduces CPC and spend proportionally while volume stays the same. This is directly supported by our finding that bid changes don't affect impressions or clicks.
6. **Never raise bids.** Proven by three independent correlation analyses across all match types that higher bids don't increase volume. Raising a bid only increases cost.
7. **Target ROAS of 1.5.** Targets moderate profitability. Break-even (1.0) would not constitute optimization; 2.0 would push 169/200 keywords toward minimum bids.

## Trade-offs

- **Simplicity vs. sophistication:** We use a rule-based approach rather than ML. This is more interpretable, more robust to small datasets, and appropriate for 200 keywords with 30 days of history.
- **Conservative vs. aggressive:** The confidence-based dampening means we leave potential gains on the table for low-data keywords, but we avoid costly mistakes from acting on noise.
- **Uniform ROAS target vs. per-match-type targets:** We optimize all keywords against the same ROAS standard regardless of match type. This is correct for pure ROAS optimization, but in production broad match keywords serve a discovery purpose (finding new customers) that ROAS alone doesn't capture. A production system might use per-match-type targets to preserve this strategic value.
- **Proportional budget scaling vs. ROAS-prioritized:** Proportional scaling is simple and transparent but cuts profitable keywords equally with unprofitable ones in over-budget campaigns. A ROAS-prioritized approach would protect profitable keywords at the expense of unprofitable ones, but introduces complexity and harsh cliffs (some keywords at minimum, others untouched).
- **Recency blend (70/30):** A heuristic, not evidence-backed. We include recent ROAS because bids were changing and recent performance under the current bid is more relevant. However, we have no proof that 30% is the optimal weight. Setting it to 0% (ignore recency) would be simpler; setting it higher would be riskier given 7-day noise.

## Dependencies

- Python 3.8+
- pandas >= 2.0.0
- numpy >= 1.24.0

---

## Part B: Reasoning About Uncertainty

### 1. How does your algorithm handle keywords with very little data?

The algorithm handles low-data keywords through three mechanisms:

**Data confidence score.** Each keyword gets a confidence score between 0 and 1 based on two factors: total clicks (more clicks = more reliable ROAS) and revenue volatility (more volatile = less trustworthy averages). We tested four candidate factors for this score and found that clicks and revenue volatility are the only two that actually predict whether a keyword's ROAS is stable (run `python confidence_analysis.py` to see the evidence). Days active and days with conversions showed near-zero correlation and were excluded.

The confidence score controls how much the algorithm adjusts a keyword's bid. If confidence is 0.9, the bid moves 90% of the way from the current bid toward the ideal bid. If confidence is 0.3, it moves only 30%. This means a keyword with 6 clicks over 3 days (like K203 in our dataset) gets a much smaller bid change than a keyword with 800 clicks over 30 days, even if both have the same ROAS.

**NaN fallback for sparse keywords.** Two keywords in our dataset have only 3 days of history, and their data may not overlap with the 7-day recency window. Instead of treating missing recent data as zero (which would falsely signal "no performance"), we scale their overall averages to 7 days. This prevents the algorithm from aggressively cutting bids on keywords that are simply new.

**Zero-revenue bypass.** Three keywords have clicks but zero revenue over the full 30 days. For these, the algorithm skips the confidence dampening and sets them directly to the minimum bid ($0.20). Zero revenue over 30 days is a reliable signal, not a data quality issue, so conservative dampening is not appropriate -- instead we minimize cost while keeping the keyword alive in case it eventually converts.

### 2. What could go wrong in production?

**The market changes but the algorithm doesn't know.** Our algorithm assumes historical ROAS predicts future ROAS. If a competitor enters the market, a product goes out of stock, or seasonal demand shifts, the 30-day history becomes misleading. The algorithm would keep bidding based on stale data. *Mitigation:* Monitor ROAS daily and trigger alerts if actual ROAS deviates significantly from expected. Implement a "staleness" check that forces re-evaluation if performance shifts beyond a threshold.

**Feedback loops.** The algorithm lowers bids to improve ROAS. Lower bids lead to lower spend and potentially fewer data points. With less data, confidence drops, so the next run makes even smaller adjustments. Over time, the algorithm could get stuck -- unwilling to change bids because it has too little data, but having too little data because it won't change bids. *Mitigation:* Set a minimum exploration budget per keyword to ensure ongoing data collection. Periodically test small bid increases on a sample of keywords to check if the bid-volume relationship has changed.

**Budget scaling crushes profitable keywords.** Our algorithm scales all bids proportionally when a campaign is over budget. In heavily over-budget campaigns (like Pet Supplies at 4.79x), even profitable keywords with ROAS above 3.0 got their bids cut by more than 50%. If this runs daily, these profitable keywords would stay suppressed indefinitely. *Mitigation:* Implement ROAS-prioritized budget allocation that protects the top performers, or alert when profitable keywords are being cut due to budget constraints so a human can reallocate campaign budgets.

**Rounding and clipping accumulate.** Each daily run clips bids to the $0.20 minimum. Over many runs, keywords near the floor can only stay or go to minimum -- they can never recover because we never raise bids. A keyword that had a bad month but normally performs well would be permanently stuck at minimum. *Mitigation:* Periodically allow small upward bid tests for keywords stuck at minimum, using a separate exploration budget.

**The bid-CPC relationship changes.** We assume CPC is roughly 68% of the bid based on historical data. In a real auction, this ratio changes with competition. If more advertisers enter, CPC could rise to 90% of bid, making our spend estimates wrong and budgets overshoot. *Mitigation:* Recalculate the bid-to-CPC ratio regularly and use the most recent ratio for spend estimation.

### 3. How would you measure success?

**Primary metric: portfolio ROAS.** Total revenue divided by total spend across all keywords. This is the metric we optimized for. We would compare portfolio ROAS before the algorithm (the 30-day baseline period) to portfolio ROAS after. The baseline portfolio ROAS is 1.24 (mean) -- success means this number goes up.

**Secondary metrics:**
- **Total revenue.** ROAS can be improved trivially by cutting all bids to minimum (spend drops to near zero, surviving conversions give high ROAS). We need to ensure revenue doesn't collapse. A successful algorithm improves ROAS while maintaining or growing total revenue.
- **Budget utilization.** All 10 campaigns were over budget (1.66-4.79x). After the algorithm, they should be at or under budget. We'd track whether campaigns stay within limits daily.
- **Bid stability.** If bids change dramatically day-to-day, it signals the algorithm is reacting to noise. We'd track the standard deviation of bid changes per keyword over time -- lower is better.

**Evaluation period: 2-4 weeks.** One week is too short -- it could be dominated by day-of-week effects or a single outlier event. Four weeks gives enough data for reliable ROAS measurement and captures weekly patterns. We would run an A/B test: apply the algorithm to half the campaigns and keep the other half on their current bids, then compare ROAS and revenue between the two groups after 4 weeks.

## Part C: Extension -- Cold-Start for New Keywords

**Problem:** A brand launches a new campaign with 50 keywords that have zero historical data. We need to set initial bids that balance learning (gathering data) with efficiency (not wasting money).

**Why this is hard:** Our optimizer relies on ROAS, data confidence, and bid-performance history -- none of which exist for new keywords. We cannot compute an ideal bid without knowing revenue per click, and we cannot know revenue per click without running the keyword. This is a classic exploration-exploitation trade-off.

### Approach: Three-Phase Graduated Learning

**Phase 1: Set informed initial bids (Day 0)**

We don't start blind. Even with zero keyword-level data, we can use campaign-level and category-level priors from our existing dataset:

```
for each new keyword:
    # Use the campaign's existing keywords (if any) as a baseline
    if campaign has existing keywords with data:
        initial_bid = median CPC of profitable keywords in same campaign
    else:
        # Fall back to portfolio-wide median CPC (~$1.81)
        initial_bid = portfolio_median_CPC

    # No match-type adjustment: our analysis showed ROAS differences
    # by match type are modest (exact 1.40, phrase 1.10, broad 1.23),
    # and we chose a single ROAS target regardless of match type.
    # Starting bids follow the same principle.

    # Clip to constraints
    initial_bid = clip(initial_bid, MIN_BID, MAX_BID)
```

Why median CPC of profitable keywords, not average? Median is robust to outliers. Why profitable keywords only? Starting at the CPC of unprofitable keywords would repeat their mistakes.

Why not start at MIN_BID? Starting too low risks getting zero impressions and learning nothing. The marketplace is an auction -- bids that are too low may never win, and we need data. Starting near the median CPC of known-good keywords gives us a reasonable chance of winning auctions and collecting data without overpaying.

Why not start high? Our finding that higher bids don't increase volume means there's no benefit to starting high. A bid at median CPC should generate similar traffic to a bid at 2x median CPC, but at half the cost.

**Phase 2: Rapid learning with low confidence (Days 1-14)**

During the first two weeks, we run keywords normally but with very low data confidence. The algorithm from our main optimizer applies, but with modifications:

```
for each new keyword after each day:
    if total_clicks < 20:
        # Not enough data to compute meaningful ROAS
        # Keep the initial bid, don't adjust
        confidence = 0.0
    else:
        # Start building confidence, but cap it low
        # (our evidence showed clicks are the strongest positive predictor)
        confidence = min(0.3, normal_confidence_score)

    # Apply the standard ROAS-scaling formula with dampening
    recommended_bid = current_bid + (ideal_bid - current_bid) * confidence
```

Why 20 clicks as a threshold? Below ~20 observations, conversion rate estimates are unreliable (a single conversion can swing ROAS from 0 to 5+). We observed in our dataset that keywords with very few clicks had 2x larger ROAS gaps than those with moderate clicks. Until we have enough clicks, we hold the bid steady and just collect data.

Why cap confidence at 0.3? In our main optimizer, the lowest-confidence keywords (those with few clicks and high volatility) scored around 0.28-0.40. New keywords with only 2 weeks of data should not be trusted more than the least-trusted existing keywords.

**Phase 3: Transition to standard optimization (Day 15+)**

After two weeks, keywords with enough data (20+ clicks) join the standard optimization pipeline. Their confidence score is computed normally using the same formula as existing keywords (clicks + volatility). Keywords that still have insufficient data after two weeks stay in Phase 2 with held bids.

```
for each new keyword:
    if total_clicks >= 20 and days_active >= 14:
        # Graduate to standard optimizer
        use normal confidence_score (uncapped)
        apply standard ROAS-scaling and budget enforcement
    else:
        # Stay in learning phase
        keep Phase 2 logic
```

**Budget control during learning:**

New keywords share the campaign budget with existing ones. To prevent 50 new keywords from consuming the entire budget:

- Reserve a fixed "exploration budget" (e.g., 20% of campaign daily budget) for new keywords
- Split it equally across new keywords: each gets `exploration_budget / 50` per day
- If a new keyword's estimated daily spend exceeds its share, lower its bid

This limits the cost of learning while ensuring every keyword gets some exposure.

**What this approach does NOT do:**

- It does not guarantee every keyword will get enough data. Low-volume keywords in niche categories may take months to reach 20 clicks. This is an inherent limitation.
- It does not use sophisticated bandit algorithms (Thompson Sampling, UCB). These would be theoretically better for balancing exploration and exploitation, and Thompson Sampling with uninformative priors can handle zero data. We chose the graduated approach instead because it is simpler, more transparent, and easier to debug in production. If the cold-start problem is frequent (e.g., brands launch new campaigns weekly), investing in a bandit-based approach would be worthwhile.
- The thresholds (20 clicks, 14 days, 20% exploration budget) are reasonable starting heuristics, not data-driven. In production, these would need to be tuned based on observed learning curves -- how quickly new keywords reach reliable ROAS estimates.
- It does not adjust for seasonality or market trends during the learning period. If the brand launches during a holiday season, the learned ROAS may not represent steady-state performance.
