# Photo Deduplicator

Double-click **Photo Deduplicator.command** on this Mac. Drag local photos
or folders into the window, or use **Add photos** and **Add folder**.
Choose the destination with **Change…**, then **Deduplicate and resize**.
Each run creates a new dated folder. **Show output folder** opens it in Finder.

- Runs locally. The source files are never edited or deleted.
- Scans subfolders, skipping hidden paths, linked files found during traversal
  and previous export folders. Selecting the same path twice counts it once.
- Compares decoded pixels after orientation correction, before resizing.
  Matching images with different filenames or EXIF metadata are grouped.
  Differing color profiles are treated separately. Similar shots, crops and
  lossy re-encodings with different pixels are kept.
- Produces about 1,000,000 pixels per large photo, keeping proportions.
  Smaller images retain their dimensions. Output is JPEG quality 92 or PNG
  for transparency. Smaller pictures can still be re-encoded.
- Retains original EXIF capture dates when available, including from a
  duplicate with matching pixels. Other EXIF fields, such as GPS, are omitted.
- Reads JPEG, PNG, HEIC/HEIF, WebP, BMP, AVIF and TIFF. Animated and
  multi-frame files are skipped and reported. RAW and video are unsupported.
- **Stop** finishes the current file. Saved copies stay available.
  The output report.json lists original paths, copies, duplicates and errors.
  Leave the report on your Mac when transferring photos to a tablet.

## Python

Tested with Python 3.13 on macOS. For a fresh install in this directory:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

For unattended export, provide one or more files or directories and a destination:

```sh
.venv/bin/python photos.py ~/Pictures/Trip ~/Pictures/Other -o ~/Pictures/Exports
.venv/bin/python -m unittest -v
```
