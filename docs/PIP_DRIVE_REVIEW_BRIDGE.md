# Pip Drive Review Bridge

The bridge is an isolated, read-only review-preparation companion for the Pip 2D explainer workflow. It does not replace or alter `Explainer_Shorts_Studio_6.ipynb`.

## Workflow

1. Generate the planned scenes manually in Google Flow.
2. Export the scene clips to the active project folder in Google Drive:
   `GTA6_AutoClipper/projects/<PROJECT_ID>/explainer_2d/flow_clips/`.
   Keep stable numbered names such as `scene_01.mp4` through `scene_12.mp4`.
3. Open `notebooks/Pip_Drive_Review_Bridge.ipynb` in Colab. Enter the exact Project ID printed by the Pip studio and run its single code cell.
4. The notebook mounts Drive, copies only numbered scene clips to temporary Colab storage, and includes available episode plan and narration/visual manifests as review references.
5. The bridge probes each clip, makes a contact sheet, creates compressed review copies, joins them into a review reel, and writes JSON/CSV inventory plus a ZIP.
6. The derived review folder is saved to:
   `projects/<PROJECT_ID>/explainer_2d/pip_drive_review/<timestamped-review-folder>/`.
   The notebook also downloads the review reel, contact sheet and ZIP for attachment in the ChatGPT conversation.
7. ChatGPT cross-checks the supplied review media against the planned scene sequence and references. Only mismatched or missing scenes receive replacement prompts.
8. Once scenes are approved, return to the unchanged Pip Studio and use its existing assembly workflow.

## Safety boundaries

- Source clips are read, hashed, probed and copied; the bridge never edits, renames, moves, or deletes them.
- Derived output uses a unique timestamped folder and does not overwrite previous review bundles.
- The bridge makes no Gemini API calls, does not require a Gemini key, and installs no Python packages.
- It does not generate narration, generate Flow scenes, regenerate clips, alter the episode plan, or assemble the final episode.
- Invalid/corrupt clips, missing scenes, duplicate scene numbers and unexpected scene numbers are reported; the bridge does not silently treat them as complete.
- Preview clips are 480x854 at 15 fps to keep review uploads relatively small. Embedded Flow audio is retained; a silent clip receives a silent audio stream in the preview reel. The full-resolution original remains the assembly input.

## Validation performed

The bridge has regression tests for filename parsing, missing/duplicate scene detection, corrupt-media reporting, and a real FFmpeg review-bundle run using test clips with and without audio. The FFmpeg test checks SHA256 before and after bundling to confirm the source clips are unchanged. The Colab notebook JSON and Python code cell are also syntax-validated.

## Important limitation

Google Drive is mounted in the user's Colab runtime, not directly inside ChatGPT. This bridge therefore prepares and downloads a compact review package for the user to attach to the conversation. It does not provide ChatGPT with continuous or background access to the mounted Drive.
