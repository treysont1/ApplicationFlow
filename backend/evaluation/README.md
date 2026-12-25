# Classification Evaluation Set

`classification_cases.jsonl` is the original development/baseline corpus. `classification_cases_holdout_v1_exposed.jsonl` and `classification_cases_holdout_v2_exposed.jsonl` have both been benchmarked and inspected, so they are exposed development/evaluation data, not independent holdouts. All cases are synthetic and contain no real email, account data, or personal identifiers.

Each JSONL record contains:

- `message`: synthetic sender, subject, and body to present to a classifier.
- `expected`: gold values for the six classification fields. Confidence is intentionally omitted; a model's self-reported confidence is not a ground-truth label.
- `expected_decision`:
  - `eligible_for_auto_accept`: all required recruiting fields are present and valid. A real result still needs confidence at or above `0.80`.
  - `review`: the message is recruiting-related, but the listed missing-field reasons require review.
  - `non_recruiting`: the message is not about this user's recruiting activity.
- `expected_review_reasons`: the deterministic field-validation reasons for review examples.
- `prefilter_expectation`:
  - `must_include`: recruiting-related; a keyword pre-filter must not drop it.
  - `may_include`: non-recruiting but contains likely keyword collisions. Passing these to the classifier is an acceptable recall/precision trade-off.
  - `exclude`: clearly unrelated and has no intended recruiting signal.

## Evaluating a model or pre-filter

Format the sender, subject, and body as the classifier input. Compare parsed model output with `expected` after applying the same normalization rules as ApplicationFlow. Report field-level accuracy, event accuracy, review/auto-accept eligibility, and results by `category`; do not score confidence as a direct prediction of correctness.

For a pre-filter, report recall over all `must_include` cases and how many `may_include`/`exclude` examples it passes through. Favor recall: a false positive costs another local inference, while a false negative can hide an application entirely.

The initial local keyword prefilter is implemented in `app/domain/message_prefilter.py`. It is intentionally recall-oriented and currently evaluated only against these synthetic corpora; it is not yet connected to Gmail synchronization. Do not treat a non-match as proof that an email is unrelated.

On the current 86 synthetic cases, it passed all 65 `must_include` cases, all 15 `may_include` cases, and none of the 6 `exclude` cases (80 candidates total). This smoke-test result does not guarantee production recall.

These are small smoke-test corpora, not statistically representative benchmarks. Before a future prompt/model iteration, create a new holdout that has not been inspected; after its results are reviewed, it is exposed and must not be reused as an independent test. Do not use these corpora alone to change the approved confidence threshold. Keep real email out of them.

## Benchmarking with MLX-LM

The optional runner uses [`mlx-community/Qwen3-4B-4bit`](https://huggingface.co/mlx-community/Qwen3-4B-4bit) at a pinned Hugging Face revision. The model is Apache-2.0 licensed. Its weights are downloaded from Hugging Face on the first run and cached locally; inference runs on the Mac and sends no evaluation messages to an external service.

## Application runtime

Manual Gmail synchronization uses the pinned [`mlx-community/Qwen3-8B-4bit`](https://huggingface.co/mlx-community/Qwen3-8B-4bit) revision `545dc4251c05440727734bcd94334791f6ab0192`. Install the optional runtime dependency in the backend environment on Apple Silicon:

```bash
.venv/bin/python -m pip install -r requirements-mlx.txt
```

The first sync with candidate messages downloads the model weights if they are not cached. Email content is fetched only for Gmail keyword-search candidates, parsed and classified in memory, and never sent to an external model or persisted. All valid model results require human review; automatic acceptance is disabled.

From `backend/`, create an isolated environment and install the tested MLX-LM version:

```bash
python3 -m venv .venv-mlx
.venv-mlx/bin/python -m pip install -r requirements.txt mlx-lm==0.32.2
HF_HUB_DISABLE_TELEMETRY=1 .venv-mlx/bin/python -m evaluation.benchmark_mlx
```

The report includes structured-output validity, field and event-type accuracy, field-based decision accuracy, false auto-accept counts, review-reason matches, latency, generation throughput, peak memory, and category breakdowns. Decision accuracy uses field completeness and ignores model-reported confidence because the corpus has no confidence labels. A false auto-accept is an output that passes the configured confidence threshold and field-completeness checks but has any field different from the gold result. Invalid output is counted as incorrect for all fields and decisions.

After the initial model download, inference can be run without Hub access:

```bash
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1 \
  .venv-mlx/bin/python -m evaluation.benchmark_mlx
```

The runner defaults to the original development corpus. The exposed set can be used for prompt iteration:

```bash
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1 \
  .venv-mlx/bin/python -m evaluation.benchmark_mlx \
  --dataset evaluation/classification_cases_holdout_v1_exposed.jsonl
```

This benchmark uses synthetic messages only. Passing a finite holdout is an initial gate, not statistical proof of production safety or a reason by itself to recalibrate the confidence threshold.
