"""Stage 1: ask Gemini for JSON and validate it locally as an EpisodePackage."""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any

from config import (
    ADDITIONAL_FALLBACK_PLANNER_MODELS, DEFAULT_SCENE_COUNT, FALLBACK_PLANNER_MODEL,
    GEMINI_API_KEY, PLANNER_MODEL, PLANNER_RETRY_ATTEMPTS,
    PLANNER_RETRY_INITIAL_DELAY_SECONDS, PLANNER_RETRY_MAX_DELAY_SECONDS,
)
from pipeline.models import EpisodePackage


REFERENCE_STICK_FLOW_V1 = """
REFERENCE_STICK_FLOW_V1 — VISUAL + STORY CONTRACT (apply to every episode and all 12 scenes)

FORMAT & ART:
- Vertical 9:16 composition, hand-drawn ink outlines, warm parchment/sepia and muted earth tones,
  subtle cross-hatching or textured shading; preserve a coherent illustrated world across all scenes.
- Pip remains the exact recurring lead: round white head, dot eyes, small smile or neutral expression,
  thin stick arms/legs, muted terracotta signature top/hoodie and dark slate trousers. Do not redesign Pip.
- Supporting figures use the same minimalist round-headed stick-figure language; vary brown/terracotta
  tunics or robes, muted green/slate accents, and occasional simple caps/headwear for readable variety.
- Keep silhouettes simple and expressive, but make the physical world richly specific and inhabited.

FRAMING, GROUNDING & MOVEMENT:
- Pip's feet must visibly meet a physical floor, dirt path, road, courtyard, deck, platform, or other ground plane.
  Never float, hover, or stand isolated against a blank/plain parchment sheet.
- Use clear mobile-first wide and mid shots to establish geography, then motivated close/mid shots for interaction;
  return to wider/mid environments so the journey and system change remain legible.
- Every scene gives Pip a purposeful action: walk mid-stride, cross a space, carry, build, read at a table,
  point while moving, exchange, assemble, open, climb, or interact with another person/object.
- Even during close-ups or pauses, keep the world alive through moving figures, hands at work, traffic,
  smoke, sails, animals, tools, flowing water, or another relevant secondary motion.

LIVING WORLD & DEPTH:
- Every scene describes foreground, midground, and background separately or unmistakably.
- Use grounded places that fit the subject: village huts and dirt paths, palisade settlements, campfires,
  libraries and study halls, streets, workshops, markets, trade routes, map rooms, harbors, docks, stations,
  offices, public squares, and other historically/technically appropriate environments.
- Keep at least two visible secondary figures or distinct background activities moving/interacting in the
  midground/background. Do not make the lead and one prop the entire world.
- Keep geography, light direction, screen direction, props, clothing, and background activity coherent
  across adjacent cuts; transitions should feel like a continuous journey through one changing world.

STORY, PACING & VISUAL BEATS:
- Show an evolution/system-shift arc, not a row of unrelated textbook slides: early form or place,
  pressure/limitation, practical middle transition, expansion or connection, and transformed present state.
- Narration is one continuous spoken passage. Bridge adjacent scenes with clauses and causal/temporal turns;
  do not restart the explanation or repeat the topic at every cut.
- Use a map, route, plan, cross-section, workshop/tabletop diagram, or simple environmental comparison when
  it clarifies a system change. Use occasional clean chapter/step cards only when a genuine stage boundary
  benefits from a pause; never force a listicle or insert cards that interrupt the story.
- Captions are added in post: bold, high-contrast, single words or short phrases, centered in the lower safe
  zone. Keep captions clear of faces, hands, and the main action. Do not generate text inside Flow imagery.
- No blank backgrounds, empty stages, isolated floating props, static centered posing, cluttered micro-detail,
  random costume changes, split panels, gibberish text, logos, or watermarks.
""".strip()


HISTORY_DOCUMENTARY_VISUAL_CONTRACT = """
PIP HISTORICAL DOCUMENTARY — VISUAL + STORY CONTRACT

CHANNEL IDENTITY:
- Pip remains the calm, recognisable documentary host and first-person narrator. Preserve Pip's established
  round white head, dot eyes, expressive eyebrows, muted terracotta hoodie and dark slate trousers.
- Pip is a contemporary guide, not a participant in past events. Show Pip only in intentional present-day
  host, archive-table, map-room, or transition shots explicitly assigned to Pip. Never insert Pip into a
  historical reenactment or make historical figures resemble Pip.
- The historical subject, people, artifacts and documented events—not a cartoon character—are the visual focus.

HISTORICAL RECONSTRUCTION:
- Use cinematic, naturalistic documentary reconstruction with period-accurate architecture, tools, clothing,
  materials, interfaces, geography and lighting. Avoid children's storybook illustration, cute expressions,
  exaggerated cartoon acting, fantasy styling or generic futuristic imagery.
- Reconstruct only details supported by the research dossier or clearly ordinary period context. Do not invent
  a recognisable artifact, document, quotation, location detail or historical action and present it as authentic.
- When the exact appearance of an object is uncertain, use a restrained close-up, silhouette, labeled-free
  technical diagram or neutral reconstruction rather than false precision.
- Never create fake archival photographs, newspaper pages, patent pages, museum labels, signatures, seals,
  logos or legible text. Do not imply an AI reconstruction is a real archival photograph.
- Prefer grounded visual evidence: surviving artifacts, patent drawings, dated photographs, demonstrable
  mechanisms, period-accurate workshops, maps and technical cutaways.

DOCUMENTARY CINEMATOGRAPHY:
- Vertical 9:16, composed for mobile viewing, with cinematic documentary lighting, purposeful camera movement,
  realistic scale and a clear subject. Vary macro details, medium action, wide establishing shots, diagrams
  and source-artifact views to serve the story.
- Every scene identifies its period, location when known, central object/person/action, camera framing and
  movement. Maintain continuity of artifact design, clothing, light, geography and screen direction.
- Do not put captions, labels, subtitles, logos, watermarks or generated lettering inside Flow imagery.
  Captions are added in post in the existing lower safe zone.
- Do not force step cards, listicle layouts, moral lessons, fictional dialogue or unrelated filler.

STORY:
- Build a continuous, evidence-led historical account: hook, origin and context, turning points, overlooked
  detail or correction, later adoption/evolution, and a grounded ending.
- Pip may introduce the question or return briefly to interpret evidence, but must not dominate reenactments.
- Each visual must directly represent the historical moment described in its own narration line.
""".strip()


_PIP_12_SCENE_WORD_TARGETS = (9, 10, 10, 10, 9, 9, 9, 9, 9, 9, 9, 9)  # 111 words total


def _make_prompt(topic: str, scene_count: int, topic_instructions: str = "") -> str:
    profile = os.getenv("MYSTERY_PLANNER_PROFILE", "mystery_scifi").strip().lower()
    is_pip_profile = profile in {"pip_pattern_explainer", "educational_explainer", "pip_pattern"}
    is_history_profile = profile in {"pip_history_documentary", "history_documentary"}

    if is_pip_profile:
        channel_brief = """
You are the Story & Topic Architect, scriptwriter, and visual director for Pip: a recurring stick-figure explainer
moving through a richly inhabited physical world. The series explores Evolution & System Shifts: how technologies,
everyday inventions, social systems, scientific ideas, and civilizations evolve from clumsy or narrow early forms
through a consequential middle shift into modern, wider, or unexpected forms. Tone is curious, observational,
concrete, and story-driven—not preachy, textbook-like, or motivational. Strictly exclude personal finance, money,
budgeting, wealth, lifestyle creep, hustle culture, and generic self-help. Do not invent statistics or present
uncertain claims as facts. Keep Pip's round white head, dot eyes, expressive eyebrows, muted terracotta hoodie,
dark slate trousers, and hand-drawn ink + soft-watercolor style consistent. Never imitate a named creator or copy
another video's script or structure.
""".strip()
        reference_contract = REFERENCE_STICK_FLOW_V1
        beat_duration = 4
        runtime_rule = "Target finished narration is 39–45 seconds (aim for 42 seconds), aiming for 110–116 spoken words; the hard acceptance gate remains 105–120 words at a natural, neutral pace."
        arc_rules = """
- Tell one continuous evolution story: a striking present-day consequence or question, the clumsy/limited early form,
  a concrete middle transition, an unexpected expansion or transformed modern state, and an earned observational payoff.
- The assigned topic is not a listicle. Do not force numbered steps, generic takeaways, moral lessons, or a sequel tease.
- Make narration flow across cuts as one spoken passage. Each scene line must bridge into the next with temporal,
  causal, contrast, or continuation language. Avoid 12 independent slide captions or repeated topic introductions.
- For exactly 12 Pip scenes, target 9–10 spoken words per scene and 110–116 words total. The hard acceptance
  gate is 7–11 words in every scene and 105–120 words total. Never add filler to reach a preferred target.
- Pip is the narrator and visible on-screen host in this illustrated explainer profile.
""".strip()
        scene_specific_rules = """
- Every scene must show Pip grounded in a specific physical environment, with foreground, midground and background
  depth, active secondary details, purposeful movement and continuity. Do not use blank backgrounds or isolated props.
""".strip()
        narration_budget_rules = """
- For the Pip explainer profile, every scene narration must contain 7–11 whitespace-separated spoken words and the
  complete 12-scene narration must contain 105–120 words. Use 110–116 as a preferred target, not a rejection rule.
  Count each scene by whitespace-separated spoken words and add all 12 counts before responding. Trim adjectives,
  repeated phrases and filler; never exceed 120 words. The hard acceptance gate is 7–11 words per scene and
  105–120 words total. These are preferred targets, not exact per-scene allocations; a valid plan that passes
  the hard acceptance gate must not be rejected or regenerated merely for missing the preferred target.
- Include I, we and you naturally across the complete first-person host narration.
""".strip()
    elif is_history_profile:
        channel_brief = """
You are the senior historical documentary writer, evidence editor and visual director for Pip, a recognisable
documentary host whose channel investigates the real evolution of inventions, technologies, systems and people.
The audience is general adult viewers. The tone is serious, intelligent, restrained, investigative and cinematic.
Pip remains the first-person narrator, but is not a children's character: no childish phrasing, cute jokes, forced
lessons, exaggerated wonder, generic motivation or simplified fairy-tale explanations. Tell documented stories,
including overlooked details and corrections to popular myths, without sensationalising them.
You MUST use only the facts supported by the supplied research dossier. Do not invent dates, quotations, statistics,
attributions, scenes, motives, dialogue, awards, "firsts" or causal links. Do not fill evidence gaps with guesses.
If reputable sources disagree, state the disagreement carefully or omit the disputed detail; never silently choose
the more dramatic version. Distinguish documented fact from interpretation and uncertainty. Do not imitate a
named creator or copy another video's script or structure.
""".strip()
        reference_contract = HISTORY_DOCUMENTARY_VISUAL_CONTRACT
        beat_duration = 4
        runtime_rule = "Target finished narration is 39–45 seconds (aim for 42 seconds), with 105–120 spoken words at a measured, natural documentary pace."
        arc_rules = """
- Build one continuous historical account, not a listicle: open with a consequential detail or corrected assumption;
  establish the historical problem and context; trace the documented origin; show key technical or social turning
  points; reveal an overlooked fact or carefully sourced correction; and end with the historical significance.
- Keep chronology accurate. Do not collapse separate prototypes, demonstrations, patents, commercial releases or
  later redesigns into one event. Name people only for contributions supported by the dossier.
- Do not write invented dialogue, fabricated first-person quotations, dramatic private thoughts or reconstructed
  conversations. Do not describe a scene as "the moment" unless the dossier documents it.
- Pip speaks as a composed documentary host. Use "I", "we" and "you" naturally, without making the voice chatty,
  childish or self-congratulatory. Most sentences should focus on the historical actors and evidence.
- A surprising fact is valuable only when the source supports it. No conspiracy framing, false mystery or
  unsupported "secret they hid" claims.
""".strip()
        scene_specific_rules = """
- Every scene must specify the historical date or period when known, location when known, the documented person,
  artifact or action being shown, and a visually clear camera treatment. Pip appears only when scene.character_ids
  explicitly includes "pip"; otherwise show the period reconstruction without Pip. Never place the modern host
  inside a historical event.
- Visual prompts must distinguish genuine archival/source material from cinematic reconstruction. Never generate
  fake readable documents, patent pages, newspaper clippings, museum labels or quotations.
""".strip()
        narration_budget_rules = """
- Use exactly 12 scenes. Each narration line must contain 7–11 whitespace-separated spoken words and the complete
  narration must contain 105–120 words. Aim for natural 39–45 second narration; never speed up TTS to force the fit.
- Include Pip's first-person host language ("I", "we" and "you") naturally across the complete narration, but keep
  the overall register serious and documentary-like.
- Do not place source citations in spoken narration. Preserve source titles, URLs, caveats and disputed-claim notes
  in the project research dossier and in content_notes where appropriate.
""".strip()
    else:
        channel_brief = """
You are the story editor and cinematographer for an original, monetization-minded
YouTube mystery/science-fiction Shorts channel. Create one self-contained, emotionally satisfying
micro-story using original characters, no copyrighted franchises, and no imitation of named creators.
Tone: suspenseful, grounded, cinematic, intelligent.
""".strip()
        reference_contract = ""
        beat_duration = 8
        runtime_rule = "Target runtime is approximately <<EXPECTED_SECONDS>> seconds; keep it suitable for a vertical YouTube Short."
        arc_rules = "Build one clear story arc: hook, escalation, discovery or reversal, and satisfying ending/payoff."
        scene_specific_rules = """
- Specify the physical setting, visible activity, camera framing, movement, and continuity needed to make each
  scene visually legible and internally consistent.
""".strip()
        narration_budget_rules = """
- Do not force the Pip explainer word budget onto mystery/science-fiction stories.
""".strip()

    prompt = """
<<CHANNEL_BRIEF>>

TOPIC / ONE-LINE PREMISE (this is the clean episode subject and metadata topic):
<<TOPIC>>

ADDITIONAL EPISODE INSTRUCTIONS (constraints only; never copy these into the episode title, topic, logline, or synopsis):
<<TOPIC_INSTRUCTIONS>>

OUTPUT REQUIREMENTS:
- Create exactly <<SCENE_COUNT>> scenes, each planned for an approximately <<BEAT_DURATION>>-second beat; final clip timing is separately aligned to measured audio.
- `duration_seconds` must be a whole-number integer from 4 through 10; never return a fractional duration.
- <<RUNTIME_RULE>>
- The opening scene must establish a clear visual hook and an unanswered question or surprising consequence in the first 1–2 seconds.
<<ARC_RULES>>

REFERENCE VISUAL + STORY CONTRACT:
<<REFERENCE_STICK_FLOW>>
<<SCENE_SPECIFIC_RULES>>
<<NARRATION_BUDGET_RULES>>
- narration_script must equal the scene narrations joined in order.
- Include the recurring Pip character sheet as a stable host reference. Scenes may omit Pip from character_ids when the scene is a historical reconstruction; include Pip only when he is visibly present as a contemporary host.
- Every scene must contain a vertical 9:16 starting-frame prompt and a separate concise motion prompt.
- Compose for 9:16 mobile viewing: clear focal subject, readable silhouettes, safe headroom, no critical
  story information at the extreme top/bottom, and enough depth for motivated motion.
- Describe shot size, composition, lighting, environment, camera movement and the specific historical/technical visual beat.
- Maintain continuity in character identity, artifacts, environment, geography, light direction and screen direction unless the documented story explicitly changes them.
- Avoid generated lettering, logos, subtitles, watermarks, split panels and gibberish text inside images.
- Provide 3 distinct 16:9 YouTube thumbnail alternatives A/B/C with readable short title_text.
- For the historical documentary profile, content_notes must include source/claim caveats and any material uncertainty or attribution disagreement in the dossier.
- narration_script must be the scene narration combined in order; it will be rebuilt from scenes before saving.
- Use simple, direct strings and arrays. Do not add commentary or Markdown fences outside the JSON object.

JSON OUTPUT SHAPE — return one JSON object with these keys:
{
  "title": "string",
  "logline": "string",
  "topic": "string",
  "target_audience": "adult general audience",
  "synopsis": "string",
  "visual_style": "string",
  "narration_script": "string",
  "characters": [
    {"character_id": "short stable id", "name": "string", "visual_description": "string",
     "continuity_anchors": ["string", "string"], "reference_image_prompt": "string"}
  ],
  "scenes": [
    {"scene_number": 1, "duration_seconds": <<BEAT_DURATION>>, "scene_title": "string", "narration": "string",
     "start_frame_prompt": "string", "motion_prompt": "string", "camera_motion": "string",
     "sound_effects": ["string"], "character_ids": ["character id"], "continuity_notes": "string"}
  ],
  "thumbnail_prompts": [
    {"variant": "A", "concept": "string", "image_prompt": "string", "title_text": "string"},
    {"variant": "B", "concept": "string", "image_prompt": "string", "title_text": "string"},
    {"variant": "C", "concept": "string", "image_prompt": "string", "title_text": "string"}
  ],
  "content_notes": ["string"]
}
Use the exact property names above. Return valid JSON only.
""".strip()
    expected_seconds = 42 if (is_pip_profile or is_history_profile) else int(scene_count) * 8
    return (prompt.replace("<<TOPIC>>", topic)
            .replace("<<SCENE_COUNT>>", str(scene_count))
            .replace("<<CHANNEL_BRIEF>>", channel_brief)
            .replace("<<BEAT_DURATION>>", str(beat_duration))
            .replace("<<RUNTIME_RULE>>", runtime_rule)
            .replace("<<ARC_RULES>>", arc_rules)
            .replace("<<EXPECTED_SECONDS>>", str(expected_seconds))
            .replace("<<REFERENCE_STICK_FLOW>>", reference_contract)
            .replace("<<SCENE_SPECIFIC_RULES>>", scene_specific_rules)
            .replace("<<NARRATION_BUDGET_RULES>>", narration_budget_rules)
            .replace("<<TOPIC_INSTRUCTIONS>>", (topic_instructions or "").strip() or "None."))


def _normalize_scene_duration_estimates(payload: Any) -> tuple[Any, bool]:
    """Round model-generated duration estimates into the schema's supported whole seconds."""
    if not isinstance(payload, dict) or not isinstance(payload.get("scenes"), list):
        return payload, False

    normalized_payload = dict(payload)
    normalized_scenes = []
    changed = False
    for scene in payload["scenes"]:
        if not isinstance(scene, dict):
            normalized_scenes.append(scene)
            continue
        normalized_scene = dict(scene)
        raw_duration = normalized_scene.get("duration_seconds")
        if raw_duration is not None and not isinstance(raw_duration, bool):
            try:
                numeric_duration = float(raw_duration)
            except (TypeError, ValueError):
                normalized_scenes.append(normalized_scene)
                continue
            if math.isfinite(numeric_duration):
                # ScenePlan and the Flow manifest require integer estimates in the 4–10s range.
                rounded_duration = int(math.floor(numeric_duration + 0.5))
                normalized_duration = max(4, min(10, rounded_duration))
                if not isinstance(raw_duration, int) or raw_duration != normalized_duration:
                    normalized_scene["duration_seconds"] = normalized_duration
                    changed = True
        normalized_scenes.append(normalized_scene)

    normalized_payload["scenes"] = normalized_scenes
    return normalized_payload, changed


def _episode_from_response(response: Any) -> EpisodePackage:
    parsed = getattr(response, "parsed", None)
    if isinstance(parsed, EpisodePackage):
        return parsed
    if parsed is not None:
        try:
            candidate, changed = _normalize_scene_duration_estimates(parsed)
            package = EpisodePackage.model_validate(candidate)
            if changed:
                print(
                    "Gemini planner: normalized fractional/out-of-range scene duration estimates "
                    "to whole seconds between 4 and 10.",
                    flush=True,
                )
            return package
        except Exception:
            pass

    text = getattr(response, "text", None)
    if not text:
        raise RuntimeError("Gemini returned no structured episode data.")
    raw_text = text.strip()
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError:
        start, end = raw_text.find("{"), raw_text.rfind("}")
        if start < 0 or end <= start:
            raise RuntimeError("Gemini did not return a JSON episode object.")
        payload = json.loads(raw_text[start:end + 1])

    payload, changed = _normalize_scene_duration_estimates(payload)
    package = EpisodePackage.model_validate(payload)
    if changed:
        print(
            "Gemini planner: normalized fractional/out-of-range scene duration estimates "
            "to whole seconds between 4 and 10.",
            flush=True,
        )
    return package


def _validate_history_dossier(topic_instructions: str) -> None:
    """Require a substantial, link-backed research dossier before historical planning."""
    dossier = str(topic_instructions or "").strip()
    urls = []
    for token in dossier.split():
        if token.startswith(("http://", "https://")):
            urls.append(token.rstrip(".,;)]"))
    urls = list(dict.fromkeys(urls))
    has_claim_heading = any(
        line.lstrip("# ").strip().lower().startswith(
            ("claim ledger", "key claims", "documented claims")
        )
        for line in dossier.splitlines()
    )
    if len(dossier) < 600:
        raise ValueError(
            "Historical documentary planning is blocked: the supplied research dossier is too short. "
            "Provide a researched claim ledger and source notes before planning."
        )
    if len(urls) < 3:
        raise ValueError(
            "Historical documentary planning is blocked: the dossier must contain at least three distinct "
            "source URLs. Include primary records or institutional/academic sources where available."
        )
    if not has_claim_heading:
        raise ValueError(
            "Historical documentary planning is blocked: the dossier needs a clearly headed Claim Ledger "
            "or Documented Claims section."
        )

def _validate_history_documentary_narration(
    package: EpisodePackage,
    expected_scene_count: int | None = None,
) -> None:
    """Keep Pip's documentary narration inside the same proven duration budget."""
    _validate_explainer_narration(package, expected_scene_count=expected_scene_count)


def _narration_word_counts(package: EpisodePackage) -> list[int]:
    """Return the exact whitespace-delimited spoken-word count for every scene."""
    return [len(scene.narration.strip().split()) for scene in package.scenes]


def _validate_explainer_narration(
    package: EpisodePackage,
    expected_scene_count: int | None = None,
) -> None:
    """Enforce Pip's narrator voice and Shorts word budget before generating audio."""
    scenes = list(package.scenes)
    if expected_scene_count is not None and len(scenes) != int(expected_scene_count):
        raise ValueError(
            f"Pip explainer requires exactly {int(expected_scene_count)} scenes; "
            f"the model returned {len(scenes)}."
        )

    scene_word_counts = _narration_word_counts(package)
    total_words = sum(scene_word_counts)
    count_summary = ", ".join(
        f"{index}:{count}" for index, count in enumerate(scene_word_counts, start=1)
    )

    narrations = [scene.narration.strip() for scene in scenes]
    narration_text = " ".join(narrations)
    present = set(re.findall(r"\b(i|we|you)\b", narration_text.lower()))
    missing = sorted({"i", "we", "you"} - present)

    issues = []
    if not 105 <= total_words <= 120:
        issues.append(
            f"total is {total_words} words; the absolute safety gate is 105–120"
        )
    # 110–116 is the preferred writing target, not a rejection rule.
    # The actual pass/fail boundary is the absolute 105–120 word safety gate above.
    invalid_scenes = [
        f"{index}:{count}"
        for index, count in enumerate(scene_word_counts, start=1)
        if not 7 <= count <= 11
    ]
    if invalid_scenes:
        issues.append(
            "scene counts outside the strict 7–11 word bounds: "
            + ", ".join(invalid_scenes)
        )
    if missing:
        issues.append("missing required Pip host language: " + ", ".join(missing))

    if issues:
        raise ValueError(
            "Pip narration validation failed: "
            + "; ".join(issues)
            + f". Exact scene word counts (scene:words): [{count_summary}]."
        )


def _build_explainer_repair_prompt(
    package: EpisodePackage,
    validation_error: Exception,
    repair_attempt: int,
    max_repair_attempts: int = 2,
) -> str:
    """Build a concise same-model narration-only repair from exact word-count deltas."""
    counts = _narration_word_counts(package)
    count_summary = ", ".join(
        f"scene {index}: {count}"
        for index, count in enumerate(counts, start=1)
    )
    current_total = sum(counts)
    if len(counts) == 12:
        target_counts = list(_PIP_12_SCENE_WORD_TARGETS)
    else:
        target_counts = [9] * len(counts)
        for index in range(min(max(0, 111 - sum(target_counts)), len(target_counts))):
            target_counts[index] += 1
    target_total = sum(target_counts)
    target_summary = ", ".join(
        f"scene {index}: exactly {target} words (current {current}, {target-current:+d} needed)"
        for index, (current, target) in enumerate(zip(counts, target_counts), start=1)
    )
    current_json = json.dumps(
        package.model_dump(mode="json"),
        ensure_ascii=False,
        indent=2,
    )
    exact_counts = ",".join(str(value) for value in target_counts)
    return (
        "PIP SHORTS — NARRATION-ONLY VALIDATION REPAIR. "
        + f"Attempt {repair_attempt} of {max_repair_attempts}.\n"
        + "The JSON below is an existing valid episode plan. Do not invent a new episode. "
        + "Keep every visual and production field unchanged.\n"
        + f"Episode: {package.title}. Topic: {package.topic}.\n"
        + f"Measured current total: {current_total} spoken words.\n"
        + f"Measured per-scene counts: {count_summary}.\n"
        + f"Validation failure: {validation_error}.\n"
        + f"Required target allocation (total {target_total}): {target_summary}.\n"
        + f"EXACT SCENE WORD COUNTS IN ORDER: [{exact_counts}].\n"
        + "Rewrite only scenes[].narration and narration_script. Preserve the title, topic, logline, synopsis, "
        + "characters, scene order, scene numbers, scene titles, duration estimates, start_frame_prompt, "
        + "motion_prompt, camera_motion, sound_effects, character_ids, continuity_notes, thumbnail_prompts, "
        + "visual_style, and content_notes exactly.\n"
        + "Each narration line must match its scene's existing visual action and the same story moment. "
        + "Maintain one continuous spoken passage. Include I, we, and you naturally across the complete narration.\n"
        + f"For 12 scenes, use exactly [{exact_counts}] words in scene order (111 words total). "
        + "Count each line by whitespace-separated words. Punctuation does not add words. "
        + "A hyphenated term counts as one word. Do not approximate, do not repeat the rejected version, "
        + "and do not add filler. Recount all 12 lines and their sum before returning.\n"
        + "Return the complete corrected JSON object in the same schema, with narration_script equal to "
        + "the 12 corrected scene narrations joined in order. Return JSON only, without Markdown fences.\n\n"
        + "EXISTING VALID JSON TO REPAIR:\n"
        + current_json
    )




def generate_episode(
    topic: str, output_dir: Path, scene_count: int = DEFAULT_SCENE_COUNT,
    api_key: str | None = None, primary_model: str | None = None,
    topic_instructions: str = "",
) -> dict:
    """Generate and save a validated Shorts-first episode package."""
    topic = (topic or "").strip()
    if len(topic) < 8:
        raise ValueError("Enter a usable topic or one-line premise (at least 8 characters).")
    if not 6 <= int(scene_count) <= 48:
        raise ValueError("scene_count must be between 6 and 48.")
    profile = os.getenv("MYSTERY_PLANNER_PROFILE", "").strip().lower()
    if profile in {"pip_history_documentary", "history_documentary"}:
        _validate_history_dossier(topic_instructions)
    key = (api_key or os.getenv("GEMINI_API_KEY") or GEMINI_API_KEY).strip()
    if len(key) < 10:
        raise ValueError("GEMINI_API_KEY is missing. Save it in Colab Secrets or the local .env file.")
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError("Install google-genai before running the planner stage.") from exc

    retry_options = types.HttpRetryOptions(
        attempts=PLANNER_RETRY_ATTEMPTS, initial_delay=PLANNER_RETRY_INITIAL_DELAY_SECONDS,
        max_delay=PLANNER_RETRY_MAX_DELAY_SECONDS, exp_base=2.0, jitter=1.0,
        # 429 often signals exhausted project/model quota (including daily limits).
        # Do not retry it automatically; test the next configured model instead.
        http_status_codes=[408, 500, 502, 503, 504],
    )
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=180000, retry_options=retry_options))
    candidates = []
    for model in (primary_model or PLANNER_MODEL, FALLBACK_PLANNER_MODEL, *ADDITIONAL_FALLBACK_PLANNER_MODELS):
        if model and model not in candidates:
            candidates.append(model)
    last_error: Exception | None = None
    package: EpisodePackage | None = None
    used_model = None
    for model in candidates:
        try:
            print(
                f"Gemini planner: requesting {scene_count} vertical Shorts scenes from {model} "
                f"(up to {PLANNER_RETRY_ATTEMPTS} retries for transient 408/5xx errors; "
                "quota 429 responses are not retried)…",
                flush=True,
            )
            response = client.models.generate_content(
                model=model, contents=_make_prompt(topic, int(scene_count), topic_instructions=topic_instructions),
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.8),
            )
            print(f"Gemini planner: response received from {model}; validating episode…", flush=True)
            candidate_package = _episode_from_response(response)
            active_profile = os.getenv("MYSTERY_PLANNER_PROFILE", "").strip().lower()
            is_pip_explainer = active_profile in {
                "pip_pattern_explainer", "educational_explainer", "pip_pattern"
            }
            is_history_documentary = active_profile in {
                "pip_history_documentary", "history_documentary"
            }
            if is_pip_explainer or is_history_documentary:
                validator = (
                    _validate_history_documentary_narration
                    if is_history_documentary else _validate_explainer_narration
                )
                try:
                    validator(
                        candidate_package, expected_scene_count=int(scene_count)
                    )
                except ValueError as initial_validation_error:
                    if not str(initial_validation_error).startswith("Pip narration validation failed:"):
                        raise
                    repair_error: Exception | None = initial_validation_error
                    for repair_attempt in range(1, 3):
                        repair_prompt = _build_explainer_repair_prompt(
                            candidate_package,
                            repair_error,
                            repair_attempt,
                            max_repair_attempts=2,
                        )
                        print(
                            f"Gemini planner: {model} narration is outside the word budget; "
                            f"requesting same-model repair {repair_attempt}/2. "
                            f"{repair_error}",
                            flush=True,
                        )
                        repair_response = client.models.generate_content(
                            model=model,
                            contents=repair_prompt,
                            config=types.GenerateContentConfig(
                                response_mime_type="application/json",
                                temperature=0.2,
                            ),
                        )
                        repaired_package = _episode_from_response(repair_response)
                        try:
                            validator(
                                repaired_package,
                                expected_scene_count=int(scene_count),
                            )
                        except ValueError as next_validation_error:
                            if not str(next_validation_error).startswith(
                                "Pip narration validation failed:"
                            ):
                                raise
                            repair_error = next_validation_error
                            candidate_package = repaired_package
                            print(
                                f"Gemini planner: {model} repair {repair_attempt}/2 "
                                f"still fails validation: {repair_error}",
                                flush=True,
                            )
                        else:
                            candidate_package = repaired_package
                            repair_error = None
                            print(
                                f"Gemini planner: {model} passed narration validation "
                                f"after repair {repair_attempt}/2.",
                                flush=True,
                            )
                            break
                    if repair_error is not None:
                        raise repair_error
            package = candidate_package
            used_model = model
            final_word_count = sum(_narration_word_counts(package))
            if not 110 <= final_word_count <= 116:
                print(
                    f"Gemini planner: accepted {final_word_count} words within the hard "
                    "105–120 gate; preferred target is 110–116. No filler or extra retry added.",
                    flush=True,
                )
            print(f"Gemini planner: validated {len(package.scenes)} scenes.", flush=True)
            break
        except Exception as exc:
            last_error = exc
            print(f"Gemini planner: {model} failed ({type(exc).__name__}): {exc}", flush=True)
            if getattr(exc, "code", None) in {400, 401, 403}:
                break
    if package is None:
        raise RuntimeError(
            "Gemini planning failed on the configured model and fallback. Check API-key model access/quota; "
            f"no episode.json was written. Last error: {type(last_error).__name__}: {last_error}"
        ) from last_error
    if len(package.scenes) != int(scene_count):
        raise ValueError(f"Gemini produced {len(package.scenes)} scenes; {scene_count} were requested. No episode.json was written.")
    package.narration_script = "\n\n".join(scene.narration.strip() for scene in package.scenes)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    episode_path = out / "episode.json"
    temp_path = out / "episode.json.partial"
    temp_path.write_text(json.dumps(package.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp_path.replace(episode_path)
    (out / "episode_brief.md").write_text(
        "# " + package.title + "\n\n" + "**Logline:** " + package.logline + "\n\n"
        + "**Topic:** " + package.topic + "\n\n" + "**Target audience:** " + package.target_audience + "\n\n"
        + "**Synopsis:** " + package.synopsis + "\n\n" + "**Scene count:** " + str(len(package.scenes)) + "\n\n"
        + "**Planner model:** " + str(used_model) + "\n\n## Narration\n\n" + package.narration_script + "\n",
        encoding="utf-8",
    )
    return {"episode_json": str(episode_path), "title": package.title, "scene_count": len(package.scenes),
            "narration_word_count": len(package.narration_script.split()), "planner_model": used_model}


def load_episode(path: Path) -> EpisodePackage:
    episode_path = Path(path)
    if episode_path.is_dir():
        episode_path = episode_path / "episode.json"
    if not episode_path.is_file():
        raise FileNotFoundError(f"Episode package not found: {episode_path}")
    return EpisodePackage.model_validate_json(episode_path.read_text(encoding="utf-8"))
