# Pip Studio: Reassemble an Existing Episode

The Pip Educational Shorts Studio includes a separate `reassemble_existing` mode for rebuilding a completed or archived project's existing Flow scenes into a fresh, caption-free vertical video.

## Run it

1. Open `Explainer_Shorts_Studio_6.ipynb` in Colab.
2. Set `WORKFLOW_MODE = reassemble_existing`.
3. Enter the exact existing folder ID in `REASSEMBLY_PROJECT_ID`.
4. Run the notebook cell.

The normal topic planner, scene prompt generation, Gemini, Whisper, Edge-TTS and Flow generation stages are skipped. No API key is needed for reassembly.

## What it checks

- Reads `projects/<PROJECT_ID>/explainer_2d/episode.json` for the expected number of scenes when available.
- Finds numbered video files under `flow_clips/`, orders them numerically, and rejects missing or duplicate scene numbers.
- Probes every source file with `ffprobe`; missing, empty or corrupt video is rejected before rendering.
- Uses embedded audio for projects whose narration manifest identifies Google Flow native audio.
- For older non-native narration manifests, prefers saved scene narration files when present; otherwise it uses embedded Flow audio.
- Stops rather than silently outputting an episode with missing scene audio.

## Output and safety

A new run folder is created at:

`projects/<PROJECT_ID>/explainer_2d/assembled/reassembly_runs/reassembly_<timestamp>/`

It contains `final_reassembled_no_captions.mp4` and `reassembly_report.json`. The video is normalized to 1080×1920 at 30 fps. Captions are disabled.

Before and after rendering, the helper hashes every source scene clip and records the results. It never renames, moves, deletes, regenerates or overwrites original Flow clips. Earlier final exports and prior reassembly runs remain untouched.

The workflow reads the project from Drive into the notebook's local Colab workspace, then the existing notebook sync step copies only new/updated outputs back into that same project folder.

## Current limitation

Vertical conversion uses a centered cover crop. This is appropriate for the series' vertical Flow clips; landscape footage may lose content at the sides. Review the result before publishing.
