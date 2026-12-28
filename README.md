# Photo Deduplicator

Double-click **Photo Deduplicator.command** on this Mac. Drag local photos
or folders into the window, or use **Add photos** and **Add folder**.
Choose the destination with **Change…**, then **Deduplicate and resize**.

## Unattended batch queue

1. Set the destination, cache, matching mode and face filter in the main window.
2. Open **Batch queue**. Drop several folders there to queue one batch per
   folder. Alternatively, select folders in the main window first, then
   choose **Add selection as one** to compare photos across those folders,
   or **Add separately** for independent exports.
3. Choose **Run queue**. The app processes waiting batches in order. Each
   batch uses the current settings and automatically accepts recommendations.
   Exact mode keeps all visually distinct photos. The normal main-window
   export still offers manual review.
4. Reopen **Batch queue** after the run to see results and open each output.
   Removing a row or clearing finished entries leaves exported photos intact.

Each batch gets its own dated folder, report and activity log. Separate
batches do not compare photos against previous batches. Avoid queuing a
folder and its subfolders separately. Successful batches release temporary
resized copies before the next batch. Outputs, previews and the index still
accumulate. A single large folder is processed as one batch.

**Stop queue** preserves completed entries and leaves unfinished work waiting.
After reopening the app, check your settings and choose **Run queue** again.
Use the same settings, cache and destination to resume a partial export.
Missing or empty sources stay waiting while other batches run. Individual
photo errors appear in the report. A storage failure stops the queue.
On macOS the app requests that the system stay awake while the queue runs.
Keep the laptop plugged in with its lid open and external drives connected.

## Working with large libraries

Choose **Cache location…** before starting to use an existing local folder
or an external SSD. The app remembers your choice, shows free disk space,
and creates a hidden `.photo-deduplicator-v1` directory there. The Mac
default is `~/Library/Caches/Photo Deduplicator`. Use a local drive with
file locking. If a selected drive is disconnected, reconnect it or pick
another folder.

1. Up to four workers analyze and resize photos. Each worker saves its
   resized copy to disk and commits a SQLite checkpoint with file identity,
   size, timestamps, fingerprints, quality measurements, and a small preview.
2. The app compares compact descriptors in memory. Review uses the saved
   previews. You can stop or cancel without losing completed analysis.
3. Start again with the same cache and source folders. Unchanged files reuse
   the index. Changed or new files are analyzed. Grouping and review run
   again, so check the recommendations before confirming.
4. Approved copies move into a dated export folder. On another volume,
   the app copies the bytes instead. After a successful export, it removes
   temporary resized copies from this selection but retains the index and
   previews. Later runs can reuse a verified prior export. If a previously
   skipped file is now selected, or a previous export is missing or changed,
   the app may regenerate that copy from the original.
5. For a stopped export, repeat the same sources, destination, matching
   settings and review choices to resume the partial output folder. Verified
   completed images are skipped. A changed selection starts a new export.

Budget disk space for resized copies of every input before review, including
duplicates. An external destination needs room for the export too. The app
stops on low disk space. Free space and retry with the same cache. **Clear
cache** discards all checkpoints and previews in the chosen cache after
confirmation. It does not delete source photos or exports. Changing cache
location leaves older caches in place. The cache contains private image data
and can be purged by macOS, so keep your originals.

Memory still scales with file paths, compact descriptors and report entries.
Representative matching can still take quadratic time on large collections.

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
Choose **Export with recommendations** on the first group to export all
recommendations immediately. You can also use it partway through review.
It preserves your selections and uses the recommended photo for each
unreviewed or empty later group.

For manual review, check the versions you want, or select **Keep all in group**. Use **Back**
to revise a choice, then **Export selection** on the last group. **Cancel export**
leaves the destination untouched. If there are no similar groups the export
starts automatically. Exact copies are always collapsed into one.

## Face detection

Leave **Face detection** off for the original workflow. Try **Count faces only**
to see counts in the activity log and report.json while keeping all photos
eligible for deduplication. Choose **At least one face**, **No faces detected**
or **Two or more faces** to filter before similarity review. Filtered originals
stay untouched and appear as `filtered` in the report.

The bundled [OpenCV YuNet model](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)
runs locally on previews. See [the model license](models/LICENSE-YuNet).
It detects visible faces and does not identify individuals. Small, obscured
or turned faces may be missed, and objects can sometimes trigger detections.

The detector checks previews at 320 and 640 pixels on the long side.
A candidate needs overlapping boxes in both views (scores of at least 0.50,
intersection over union of at least 0.30) or a single score of at least 0.90.
The higher score is compared with **Confidence** (default 0.75). Raising it
rejects more uncertain detections. Scores are model outputs, not probabilities.
The local cache stores scores by image fingerprint and detector version so
changes to the threshold or filter reuse results. **Clear cache** removes them.
Reports include the candidate scores and the count meeting your threshold.

For command-line use, add `--faces with --confidence 0.75`. Modes are
`off`, `report`, `with`, `without` and `group` (two or more faces).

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

A new export creates a dated folder. **Show output folder** opens it in Finder.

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
- Up to four photos are analyzed and resized concurrently.
  The app merges matches and writes files in source order so the result
  stays consistent. **Stop** stops scheduling work and waits for active
  tasks. Saved copies stay available.
  The output report.json lists original paths, copies, duplicates and errors.
  Leave the report on your Mac when transferring photos to a tablet.

## Python

Tested on macOS. For a fresh install in this directory:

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

Use `--cache /Volumes/YourSSD/Work` to choose an existing cache folder.
The command-line exporter accepts `--workers 1` through `--workers 4`.
Use one worker for serial processing on memory-constrained machines.
