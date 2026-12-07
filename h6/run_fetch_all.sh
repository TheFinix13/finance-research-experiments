#!/bin/zsh
cd /Users/the1finix/Documents/GitHub/finance-research-experiments-wt-h6
PY=/Users/the1finix/Documents/GitHub/finance-research-experiments/.venv/bin/python
NT=2 GAP=4 exec $PY h6/fetch_m1.py h6/cache 2015-01-01 2023-06-27 USA500IDXUSD > h6/fetch_a.log 2>&1
