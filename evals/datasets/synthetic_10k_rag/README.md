# Synthetic retrieval corpus

`evals/perf_bench.py` generates 10,000 evidence rows in a dedicated workspace, indexes them in PostgreSQL and Qdrant, and measures cold and cached retrieval at concurrency four. The corpus uses synthetic order descriptions and creates no user data.
