# Photo Deduplicator

Double-click **Photo Deduplicator.command** on this Mac. Drag local photos
or folders into the window, or use **Add photos** and **Add folder**.
Choose the destination with **Change…**, then **Deduplicate and resize**.
## Choosing a matching mode

| Mode | Sensitivity | Use for |
| --- | --- | --- |
| Exact | Off | Identical decoded pixels and color profile only |
| Conservative | 4 | Close copies such as resized or recompressed images |
| Balanced (default) | 10 | Minor changes in detail or lighting |
| Aggressive | 16 | Broader comparisons such as bursts of shots |

Move **Sensitivity** from 1 to 20 to adjust a visual preset. Higher values
allow more differences. The numbers are thresholds, not confidence percentages.
The app compares a 63-bit perceptual hash of the full image and checks an
8 × 8 grid of colors. Above sensitivity 4, borderline pairs up to four bits
over the threshold also get a second comparison. If the central 60% of each
dimension has enough contrast, the mean of the full and central distances
can qualify a pair for review. The full-image color check still applies. The app can miss matches after heavy cropping or rotation and
can suggest unrelated pictures with similar layouts.

The desktop app shows possible matches side by side before exporting.
It preselects one version per group based on pixel count and edge sharpness.
Check all the versions you want, or select **Keep all in group**. Use **Back**
to revise a choice, then **Export selection** on the last group. **Cancel export**
leaves the destination untouched. If there are no similar groups the export
starts automatically. Exact copies are always collapsed into one.

## Activity log

The desktop app shows the latest 500 timestamped messages during each run.
Scroll through the activity log to see scanning, analysis, grouping progress,
review selections, output sizes, skipped copies and errors. Exact mode skips
visual grouping and review. Command-line exports print activity to the terminal.

The live CPU meter refreshes every half second. It divides the app's CPU
time by elapsed time, so 2.5 cores means the equivalent of two and a half
busy logical CPUs. The log shows the configured photo workers and average
CPU use for each processing stage. Time spent waiting for review is excluded
from stage averages.

Choose **Show output folder** to find the full **activity.log** beside
**report.json**. Both files may contain private filenames and paths.
Cancelling before export leaves no folder. Stopping during export keeps a
log and a summary of the work completed.

## Output

Each run creates a new dated folder. **Show output folder** opens it in Finder.

- Runs locally. The source files are never edited or deleted.
- Scans subfolders, skipping hidden paths, linked files found during traversal
  and previous export folders. Selecting the same path twice counts it once.
- Compares decoded pixels after orientation correction, before resizing.
  Matching images with different filenames or EXIF metadata are grouped.
  Only exact matches are grouped automatically without review.
- Produces about 1,000,000 pixels per large photo, keeping proportions.
  Smaller images retain their dimensions. Output is JPEG quality 92 or PNG
  for transparency. Smaller pictures can still be re-encoded.
- Retains original EXIF capture dates when available, including from a
  duplicate with matching pixels. Other EXIF fields, such as GPS, are omitted.
- Reads JPEG, PNG, HEIC/HEIF, WebP, BMP, AVIF and TIFF. Animated and
  multi-frame files are skipped and reported. RAW and video are unsupported.
- Up to four photos are processed concurrently during analysis and export.
  The app merges matches and writes files in source order so the result
  stays consistent. **Stop** stops scheduling work and waits for active
  tasks. Saved copies stay available.
  The output report.json lists original paths, copies, duplicates and errors.
  Leave the report on your Mac when transferring photos to a tablet.

## Python

Tested with Python 3.13 on macOS. For a fresh install in this directory:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

For unattended exact-only export, provide one or more files or directories and a destination:

```sh
.venv/bin/python photos.py ~/Pictures/Trip ~/Pictures/Other -o ~/Pictures/Exports
.venv/bin/python -m unittest -v
```

The command-line exporter accepts `--workers 1` through `--workers 4`.
Use one worker for serial processing on memory-constrained machines.
