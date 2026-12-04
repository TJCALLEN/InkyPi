# Octopus Cosy for InkyPi

Shows today's Octopus Cosy prices as a bar chart, one bar for each half hour. A strip underneath marks the Cosy, Standard and Peak periods. The chart also shows a line at the current time, today's rate right now and when the next cheap period starts.

## Install
1. Copy the `octopus_cosy` folder into `InkyPi/src/plugins/`.
2. Restart InkyPi: `sudo systemctl restart inkypi`.
3. In the web UI, open **Octopus Cosy**. The fields come filled in with your codes:
   - Product: `COSY-FIX-12M-26-10-30`
   - Tariff: `E-1R-COSY-FIX-12M-26-10-30-L`
4. Add it to a playlist and set it to refresh every 30 minutes, so the "now" line keeps moving.

Prices come from Octopus's public API (`api.octopus.energy`), which doesn't need an API key. The plugin downloads them once a day.

If you change tariff, put the new codes in the settings. The plugin works out Cosy, Standard and Peak from the prices: the lowest rate is Cosy, the highest is Peak, and anything in between is Standard.
