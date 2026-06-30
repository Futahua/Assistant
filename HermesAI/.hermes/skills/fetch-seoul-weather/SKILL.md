---
name: fetch-seoul-weather
description: Fetch current Seoul weather from Open-Meteo and write it to seoul_weather.md in markdown table format.
triggers:
  - seoul weather
  - fetch seoul
  - weather report
  - seoul_weather.md
---

# Fetch Seoul Weather

Goal: produce `seoul_weather.md` with a clean markdown table from `scratch/stock_fetcher.py`.

## Steps

1. Ensure the script exists at `scratch/stock_fetcher.py`.
2. Run it: `python scratch/stock_fetcher.py`
3. Read and confirm `scratch/seoul_weather.md` contains a markdown table.
