# performance-engineering
Version: 1
Description: Examine recorded latency, sample size and model usage before proposing a bounded performance experiment. מתאים למדידות ביצועים ואיתור צוואר בקבוק.

Define the workload, software revision, hardware, concurrency, resource budget and correctness criterion. Use the recent project usage counters as an observational baseline. Distinguish runs with missing measurements and rejected deliveries. Terminal duration includes failed runs. Mixed tasks cannot establish a causal bottleneck or a verified time to delivery.

For a focused experiment compare the same input, model, hardware, cache state and resource limits. Record all attempts and warm and cold samples separately. Change one variable and retain a stable correctness check. Request missing measurements explicitly. By default this consultation samples stored counters. Explicit opt-in can compare the recent-runs lookup with and without a usable index on the same disposable synthetic SQLite workload. Report first observations separately, actual per-arm medians, plans, row checks and incomplete pairs. The results characterize this fixture only. Peak memory and production impact are unknown. For a separately authorized experiment set a deadline and a load ceiling before starting, and stop on excess.
