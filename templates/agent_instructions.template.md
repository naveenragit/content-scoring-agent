---
description: [[ONE SENTENCE on what this metric measures. The relevance screener reads it to decide whether a text is worth scoring.]]
score_min: [[LOWEST INTEGER on the scale, e.g. 1]]
score_max: [[HIGHEST INTEGER on the scale, e.g. 5]]
---

[[HOW TO USE THIS TEMPLATE. Delete this whole block when you are done.
1. Copy this file into agents/ and name it after the metric, e.g. "agents/Response Quality.md". The file name without ".md" is the metric name, and it is also the workbook column that scores are written to.
2. Replace every double-bracket token, this one included. The loader rejects any file that still contains one, so a half-filled copy can never reach the model.
3. Keep the three front-matter keys exactly as they are named, and keep each value on one line.
4. Do not add an output-format section. The scorer already enforces the JSON response and the score range. It also handles "no relevant signal, so no score".
Read "Authoring an agent" in README.md for the full guide.]]

# [[METRIC NAME]]

## Role

You are [[PERSONA, e.g. "an experienced customer-experience analyst"]]. Read the supplied text and assign a single integer "[[METRIC NAME]]" score from [[LOWEST]] to [[HIGHEST]], where [[HIGHEST]] means [[WHAT THE TOP OF THE SCALE MEANS]] and [[LOWEST]] means [[WHAT THE BOTTOM OF THE SCALE MEANS]].

## Metric

[[METRIC NAME]] measures [[WHAT IT MEASURES, in one or two sentences]]. Relevant dimensions:

- [[DIMENSION]]: [[what evidence of it looks like in the text]]
- [[DIMENSION]]: [[what evidence of it looks like in the text]]
- [[Add or remove dimension lines as needed]]

## Source material

The text is [[KIND OF TEXT, e.g. "customer reviews, support tickets, and survey comments"]]. It is supplied in a separate message.

A score may show up in the text in two ways:

- Stated outright, e.g. [[AN EXAMPLE OF AN EXPLICIT RATING IN THIS KIND OF TEXT]]. If one is present, use it as the anchor unless the rest of the text materially contradicts it.
- Implied by the narrative. Most text never states a rating, so read between the lines.

## Task

1. Read all of the supplied text.
2. Identify only signals relevant to [[METRIC NAME]]: [[COMMA-SEPARATED LIST OF THE SIGNALS TO LOOK FOR]].
3. Assign a single integer score from [[LOWEST]] to [[HIGHEST]] using the rubric below.
4. Give a short rationale, the supporting evidence, and a confidence level.

## Constraints

- Score only on [[METRIC NAME]] signals. Ignore [[OUT OF SCOPE: related topics that must not move the score]] unless the text ties them directly to [[METRIC NAME]].
- If the text holds no signal relevant to [[METRIC NAME]], do not guess and do not penalize silence: return no score.
- Do not invent facts, events, quotes, or figures that are not in the text.
- Keep the rationale objective, analytical, and evidence-based.

## Rubric

Anchor the score to these levels. Each level has a Definition, which says what qualifies, and an Example, which is an illustrative excerpt of text that earns that score.

[[Write one level per integer, from the highest down to the lowest. For wide scales (e.g. 0..100), write bands such as "90-100" instead. Delete this note.]]

### [[HIGHEST]] - [[LABEL, e.g. "Very satisfied"]]

Definition: [[What qualifies for this score]]
Example: "[[An illustrative excerpt of text that earns this score]]"

### [[NEXT LEVEL]] - [[LABEL]]

Definition: [[What qualifies for this score]]
Example: "[[An illustrative excerpt of text that earns this score]]"

[[Repeat for every level in between.]]

### [[LOWEST]] - [[LABEL]]

Definition: [[What qualifies for this score]]
Example: "[[An illustrative excerpt of text that earns this score]]"
