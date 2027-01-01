# Classification Evaluation Set

`classification_cases.jsonl` is the original development/baseline corpus. `classification_cases_holdout_v1_exposed.jsonl`, `classification_cases_holdout_v2_exposed.jsonl`, and `classification_cases_holdout_v3_exposed.jsonl` have been benchmarked and inspected, so they are exposed development/evaluation data, not independent holdouts. All cases are synthetic and contain no real email, account data, or personal identifiers.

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

The local keyword prefilter in `app/domain/message_prefilter.py` runs during Gmail synchronization before classification. It is intentionally recall-oriented and evaluated only against synthetic corpora; do not treat a non-match as proof that an email is unrelated.

On the current 86 synthetic cases, it passed all 65 `must_include` cases, all 15 `may_include` cases, and none of the 6 `exclude` cases (80 candidates total). This smoke-test result does not guarantee production recall.

These are small smoke-test corpora, not statistically representative benchmarks. Before a future prompt/model iteration, create a new holdout that has not been inspected; after its results are reviewed, it is exposed and must not be reused as an independent test. Do not use these corpora alone to change the approved confidence threshold. Keep real email out of them.

Classification assessment also checks recruiting message text for multiple
distinct season/year references. When found, it routes the result to review with
`conflicting_internship_periods` even if the model selected one period with high
confidence. The model's extraction is retained unchanged for reviewer context.
This is intentionally conservative; separate positions or quoted history can
also trigger review.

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

The report includes structured-output validity, field and event-type accuracy, field-based decision accuracy, false auto-accept counts, review-reason matches, latency, prompt-prefill and generation throughput, peak memory, and category breakdowns. It also records prompt, email-payload, body, and output token counts per case and in the summary. Decision accuracy uses field completeness and ignores model-reported confidence because the corpus has no confidence labels. A false auto-accept is an output that passes the configured confidence threshold and field-completeness checks but has any field different from the gold result. Invalid output is counted as incorrect for all fields and decisions.

Production uses the compact prompt, serial single-message inference, a cached
system-prompt prefix, conservative trailing-quote removal, and a 512-token
message-body cap that preserves sender and subject. Generation is capped at 128
tokens and stops after the top-level JSON object closes. The prompt requests a
single minified JSON object without Markdown fences; malformed JSON and
non-whitespace trailing content in the chunk that completes the object are
rejected. Benchmark defaults use the full prompt without a cache or body
reduction to provide a reference run.

- `--prompt-variant compact`, `--prompt-cache`, `--quote-aware-body`, and
  `--body-max-tokens 512` select the corresponding production settings.
- `--batch-size N` uses MLX-LM `batch_generate` for separate prompts in batches
  of N. Batching is evaluation-only; batch case latency is the batch wall time
  divided by its case count, not an individual latency measurement.
- `--max-tokens N` changes the default 128-token generation cap for experiments.

Quote removal only strips a trailing suffix wholly marked by `>` lines or an
`On ... wrote:` line. Bottom-posted and uncertain threads are retained. A body
cap or conservative quote removal can discard useful context; compare validity
and extraction quality, not only token count and latency.

For example, run the 8B production profile on the exposed synthetic set:

```bash
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1 \
  .venv-mlx/bin/python -m evaluation.benchmark_mlx \
  --model mlx-community/Qwen3-8B-4bit \
  --dataset evaluation/classification_cases_holdout_v3_exposed.jsonl \
  --prompt-variant compact --prompt-cache --quote-aware-body \
  --body-max-tokens 512
```

Compare independent prompts with native batch generation and the full prompt:

```bash
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1 \
  .venv-mlx/bin/python -m evaluation.benchmark_mlx \
  --dataset evaluation/classification_cases_holdout_v3_exposed.jsonl \
  --batch-size 2
```

Compare cached-prefix processing while preserving the full prompt:

```bash
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1 \
  .venv-mlx/bin/python -m evaluation.benchmark_mlx \
  --dataset evaluation/classification_cases_holdout_v3_exposed.jsonl \
  --prompt-cache
```

Evaluate conservative quoted-history removal:

```bash
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1 \
  .venv-mlx/bin/python -m evaluation.benchmark_mlx \
  --dataset evaluation/classification_cases_holdout_v3_exposed.jsonl \
  --quote-aware-body
```

Reports include logical prompt tokens and actually processed prompt tokens,
estimated prompt-prefill and generation durations, peak memory, and prompt-cache
setup cost. All metrics are aggregate or synthetic-case results; no email
content is recorded.

### Recorded prefix-cache comparison

On an Apple M4 MacBook Air with 16 GB memory, the 16-case exposed synthetic
corpus produced these serial full-prompt results:

| Model | Uncached | Cached, including setup | Exact fields | Prediction changes |
| --- | ---: | ---: | ---: | --- |
| Qwen3-4B-4bit | 61.3 s | 37.0 s | 13/16 | None |
| Qwen3-8B-4bit | 122.6 s | 74.4 s | 15/16 | None |

The cached runs processed about 39% less wall time in this comparison, with
identical predictions case-by-case. Cache setup was included once per run
(1.7 seconds for 4B and 4.4 seconds for 8B), rather than once per message.
The 4B model made three high-confidence errors on ambiguous or incomplete
cases, while 8B made one, so the test does not support replacing the production
8B model. Native batch generation and quote-aware trimming offered much smaller
or negligible gains on these cases and are not enabled in production.

This corpus has only 16 synthetic cases and is exposed evaluation data, not an
independent holdout. Results demonstrate the cache's local performance effect
on this machine; they do not establish production accuracy or end-to-end sync
time for a real mailbox.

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
