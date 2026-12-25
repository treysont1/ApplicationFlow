# Classification Evaluation Set

`classification_cases.jsonl` is a starter evaluation corpus made entirely of synthetic email examples. It contains no real email, account data, or personal identifiers.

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

This is a smoke-test starter, not a statistically representative or held-out benchmark. Add varied, manually labeled synthetic cases before using results to tune a model or change the approved confidence threshold. Keep real email out of this corpus.

## Benchmarking with MLX-LM

The optional runner uses [`mlx-community/Qwen3-4B-4bit`](https://huggingface.co/mlx-community/Qwen3-4B-4bit) at a pinned Hugging Face revision. The model is Apache-2.0 licensed. Its weights are downloaded from Hugging Face on the first run and cached locally; inference runs on the Mac and sends no evaluation messages to an external service.

From `backend/`, create an isolated environment and install the tested MLX-LM version:

```bash
python3 -m venv .venv-mlx
.venv-mlx/bin/python -m pip install -r requirements.txt mlx-lm==0.32.2
HF_HUB_DISABLE_TELEMETRY=1 .venv-mlx/bin/python -m evaluation.benchmark_mlx
```

The report includes structured-output validity, field and event-type accuracy, field-based decision accuracy, review-reason matches, latency, generation throughput, peak memory, and category breakdowns. Decision accuracy uses field completeness and ignores model-reported confidence; the corpus has no confidence labels, so that value is reported only as a count above the configured threshold. Invalid output is counted as incorrect for all fields and decisions.

After the initial model download, inference can be run without Hub access:

```bash
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1 \
  .venv-mlx/bin/python -m evaluation.benchmark_mlx
```

This benchmark uses synthetic messages only. It is a smoke test rather than a statistically representative evaluation, and its results must not be used alone to recalibrate the confidence threshold.
