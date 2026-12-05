# KilnBridge 0.1.2

Standalone Python 3 post-processing for OrcaSlicer, FlashForge AD5X / KilnOS RC4. Based on [djvalic/kiln-orca](https://github.com/djvalic/kiln-orca/tree/6874f5467df4f7822720bdfdc0cc23bacf2f19cc) and the earlier local extensions. GPL-3.0. No embedded Orca API or third-party Python dependencies.

## Install (Debian / Zsh)

```sh
mkdir -p ~/.local/bin ~/.config/kilnbridge
install -m 755 kilnbridge.py ~/.local/bin/kilnbridge.py
cp -n kilnbridge_config.json ~/.config/kilnbridge/config.json
nano ~/.config/kilnbridge/config.json
```

Replace AD5X-IP with the current Moonraker-accessible printer host (including port if needed). In Orca Process > Others > Post-processing scripts, use `/usr/bin/python3 /home/YOUR_USERNAME/.local/bin/kilnbridge.py`. Disable the old Kiln IFS Tool Map slicing pipeline plugin in all relevant process presets; export fresh G-code. The script receives the temporary G-code path from Orca and modifies it atomically after successful processing. It rejects reprocessing of an already transformed file. It does not upload, move, or configure the printer. Keep the original plugin as fallback.

## Settings

* `printer_url`: required for normal processing; read-only Moonraker queries.
* `automatic_tool_mapping`: true by default; false disables transformation (and rejects unsupported tools).
* `extended_tool_mapping`: true; compact logical tools when more than four project entries but at most four used on the plate.
* `strict_colour_matching`: true; requires exact material names and RGB values and distinct selected lanes. Set false for earlier nearest-colour matching behavior on ordinary plates (extended mappings still require exact colours). Check the intended spools before printing.
* `optimize_post_purge_travel`: false by default; opt in after validating a small supervised print. Only recognized mode-2 adaptive purge patterns qualify. Supports linear XYZ, vertical/partial-axis lifts, linearized spiral lifts, and Orca-style single-turn XY-plane G2/G3 helical lifts with omitted XY. Arc commands are preserved. Skips unknown endpoints and unverified destination moves; the processing report includes skip reasons and counts. Assumes standard position-restoring timelapse behavior.
* `allow_manual_spool_swaps`: false by default. Experimental only: requires existing `manual_swap_beta.cfg`, identity tool mapping, four exact initial PLA spool matches, no ambiguous colours, and fixed mapping mode. Auto-refill must be off or set to exact. Spoolman updates are manual. Travel optimization is deliberately skipped for compiled manual-swap jobs.
* `on_mismatch`: error by default; keep permits upstream fallback in non-strict ordinary mode.
* `if_offline`: error by default; skip leaves ordinary untransformed files unchanged on connection failure (can select wrong spools; not recommended).
* `timeout`: 5 seconds.

## CLI

```sh
python3 ~/.local/bin/kilnbridge.py --dry-run /path/to/fresh.gcode
python3 ~/.local/bin/kilnbridge.py --output /path/to/new.gcode /path/to/fresh.gcode
python3 ~/.local/bin/kilnbridge.py --plan /path/to/five-colour.gcode
```

The last command works offline and never writes. Optional `--initial 0,1,2,3` specifies initial logical IDs for slots 1–4, in planning mode only. Ordinary command without flags modifies input; `--output` will not overwrite existing files.

## Experimental manual swap workflow

Install the included macro config only while idle, if not already installed, by including it once in local.cfg and restarting Klipper. Test the checks and paused inactive-lane exchange on a small supervised job before enabling the beta option. At a scheduled pause exchange only the indicated inactive slot, update material/color and Spoolman assignment, run MANUAL_SWAP_CONFIRM and then RESUME. The macros check registered metadata, not physical filament identity. Do not resume without successful confirmation. Existing pause/park behavior, AFC synchronization, and physical movement remain unverified on hardware. The script preserves the original logical filament metadata on compiled manual jobs, so UI per-tool usage may not reflect physical slot reuse.

## Offline validation

`python3 test_kilnbridge.py` (requires the three original G-code fixtures listed in test_kilnbridge.py alongside; private fixtures are not distributed in this repository). 12 tests passed with mocked Moonraker snapshots, including T2/T4 mapping, all 18 eligible post-purge returns in the compacted Santa fixture (old map header removed for that test), the cube's one planned swap and compiled pause, and failure paths. Actual printer communication, Orca execution, and hardware movement remain to be validated. Stale original MD5 header removed from transformed files.

## 0.1.1 validation

Run `python3 -m unittest test_travel -v` for 20 self-contained tests. The 12 original fixture-based tests also pass locally; they are skipped if the private fixtures are absent. Offline checks on the Leone file (1/1) and Lego Santa file (18/18) preserve every original arc and extrusion command. Physical validation of the new lift patterns remains required. Re-export fresh G-code; do not reprocess a v0.1.0 or v0.1.1 output.

## 0.1.2 changes

- Preserve OrcaSlicer's legacy ten-value `wiping_volumes_extruders` default when its size does not match the logical filament count. Correctly sized vectors are still compacted; other unexpected sizes are rejected with actual and expected lengths. The flush matrix and executable purge moves are unchanged.
- Eight-filament project compatibility confirmed by successful prints on an AD5X running KilnOS.
- Run `python3 -m unittest discover -v` for self-contained compaction and travel tests; private integration fixtures remain optional.


## Interactive mapping (development branch)

Install the optional desktop dependency on Debian with `sudo apt install python3-tk`. Install both `kilnbridge.py` and `kilnbridge_gui.py` in the same directory (e.g. ~/.local/bin). Existing installations default to automatic mode. Add `"mapping_mode": "interactive"` to config.json or use `--mapping-mode interactive` before the G-code path in the Orca post-processing command.

- auto / headless: existing noninteractive behavior.
- interactive: prompts if normal automatic mapping fails, or for an enabled experimental manual-swap job.
- always: prompts for every mapped job.
- Ordinary T0–T3 jobs may explicitly select a different colour of the same registered material. Extended mappings still require exact colours; all selected lanes must be loaded and distinct.
- Manual swap jobs still require allow_manual_spool_swaps, all existing beta safety checks and printer macros. Initial selections must match the four actual registered spools exactly. The complete schedule is displayed for confirmation before output is written.
- Cancellation or GUI startup failure exits nonzero and leaves the input unchanged. Interactive modes fail if printer verification fails.

Orca calls post-processing during G-code preparation for export/upload, not necessarily on Slice Plate. Dialog visibility and whether Orca aborts upload on a nonzero script result must be verified on the installed AppImage. Test with export to local disk before Upload and Print. The GUI does not change the printer or install macros. Five-colour hardware operation remains experimental; supervise exchanges and update Spoolman manually.
