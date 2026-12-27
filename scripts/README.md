# Refresh the profile images

From the repository root, run with Python 3.10+:

```sh
python3 scripts/refresh-images.py
```

The command snapshots the original image providers listed in `image-sources.json`.
It does not need a GitHub token. For an hourly job, commit changes under `assets/`
and push only when the command succeeds and that directory has changes. The
script itself does not commit, push or schedule anything.

- On normal runs, a meaningful label change or a numeric change of at least 10
  updates an image. Use `--threshold 5` to change the numeric threshold. Chart
  deltas are summed; the language card tracks changes to the displayed language
  list between full refreshes.
- Four UTC hourly slots after the last recorded refresh, the script bypasses the
  threshold and updates `assets/.last-refresh` even if the image bytes are
  unchanged. Commit that file too so the next run can use the same cadence.
  Use `--force` to do a full refresh immediately. Upstream caching can still
  delay new statistics.
- The tech and email badges and typing banner do not need periodic downloads.
  Profile Views is a snapshot, not a live counter: loading it from this
  repository does not register a view, and refreshing the counter URL hourly
  would count the refresh requests as views.
- If a provider returns an error, the script reports the failure and keeps the
  last good copy. A run fails if an image is missing or every requested source
  fails.
