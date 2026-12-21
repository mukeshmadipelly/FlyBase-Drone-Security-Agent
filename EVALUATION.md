# Run the frozen comparison

Use Python 3.12 with the packages in `requirements.txt`. From this repository directory run the following in PowerShell. The first command uses the virtual environment already installed in the parent workspace.

```powershell
..\.venv\Scripts\python.exe evaluate.py dummy.json
..\.venv\Scripts\python.exe evaluate.py "..\my-cases.json"
```

In a separate checkout with an activated environment use `python evaluate.py <path>`. Both commands above make real requests. Each reads `EXPLABS_API_KEY` locally or prompts with hidden input. The deployed secret stays on Streamlit. Use synthetic data. Profile and structured frame fields go to Experiential Labs. Keep private inputs outside the repository or in the ignored `private/` directory. Keep the dummy separate from scored results.

## File format

Copy [the template](case-template.json) into a new file. The top level is a JSON array. Duplicate the case object inside the array for each case. [The dummy](dummy.json) shows one filled entry. Freeze the answers before running.

- Give cases neutral unique IDs. Use neutral frame IDs unique within each case. Use letters, digits, underscores and hyphens, starting with a letter or digit. Avoid encoding answers in any observable field.
- Set occupancy to `home`, `away` or `unknown`. List restricted zone names. For one scheduled visit fill all six fields `visitor`, `activity`, `zone`, `from`, `until` and `visitor_entrance`. Otherwise leave all six null. Start is inclusive and end exclusive.
- Supply one or more ordered frames through the decision point only. Each represents one observation. Include a display caption in `text`, the action, zone, position, altitude in metres, battery percentage and a timestamp. All times use property-local ISO 8601 with an offset. Each visible object needs a local track ID. Use null for object and track in an empty view. Optional fields are `direction` (in or out), `type`, `color` and `continuous_from`.
- Use exact structured values. For a person use `person` and one of `enter`, `climb_fence`, `climb_wall`, `climb_gate`, `force_entry`, `force_door`, `force_window`, `break_lock` or `break_window` where applicable. Other actions can describe observable activity. Match a scheduled activity with the same string. Captions are never parsed. Names and values are case-sensitive.
- In `expected` choose one label from `expected`, `unexpected` and `suspicious`, a JSON boolean for `alert` and one confidence from `low`, `medium` and `high`. The whole file is validated before requests begin. Unknown fields are rejected. Case IDs, captions, answers and rule results stay out of model input.

## Rule coverage

Smoke and fire objects trigger high severity. Restricted zones trigger for people, cars, trucks and vehicles (`person`, `car`, `truck`, `vehicle`). Climbing and forced access trigger independently of a visit match. Person entry by action or inward crossing triggers for an unexpected route during a visit or unscheduled entry while away or during quiet hours. These access concerns trigger medium severity.

At `Main gate` from 22:00 through 05:59, link continuous person observations using the immediately previous frame ID in `continuous_from`. The track must match and elapsed time must be at most 30 seconds per link. A gap resets the timer. The optional profile field `loiter_seconds` defaults to 120 and accepts 30 through 300 in steps of 30.

A trigger anywhere in the supplied history remains active. Without a trigger, a current person matching the scheduled zone, activity and window is expected. Other observations are unexpected without a rule alert. The live garden comparison therefore has a rule alert on the fence history alone. The model can raise a new alert or increase severity. At equal or lower severity the rule verdict remains in force.

## Read the results

One rules assessment and five independent model requests per case use the same observations. Requests bypass the app cache, recordings and retries. Starts are spaced at least 6.1 seconds apart for the [free plan](https://www.experientiallabs.ai/pricing). Other clients can still consume quota. Failed attempts are counted once and receive no hybrid verdict. Exit code 1 means the batch finished with failures. Exit code 2 means setup or input validation failed.

Each run creates a new directory under `evaluation-runs/`. Use `--out NEW_DIRECTORY` to choose another location.

- `responses.jsonl` is flushed after each attempt. Run 0 holds the baseline. Runs 1–5 include the SDK completion before validation, raw model assessment when valid, merged verdict, input fingerprint, timing, cost and any failure. HTTP errors include status and a redacted body. Timeouts have no response.
- `review.csv` has one row per attempt. Compare claims in the log with the supplied evidence. Fill in `unsupported_claims` yourself. An empty cell means unreviewed. Valid citations alone cannot establish support.
- `summary.json` reports totals, each repetition across cases, and variation within each case. It includes hashes of the case file and model prompt. A disagreement is a difference in label or alert versus rules. Raw disagreements compare the model before mandatory rules apply. AI-only false alerts require a silent baseline. Confidence is scored separately. Count misses against expected alerts and false alerts against expected non-alerts among valid decisions. Report failures alongside those denominators. Five repetitions of one case remain one case.
- Latency includes failed attempts and excludes pacing. Model timing includes validation and merging. The one-time baseline is timed separately. The CLI prefers [provider-reported cost](https://docs.experientiallabs.ai/reference/create-chat-completion). Optionally pass `--usd-per-million INPUT OUTPUT` for a two-rate estimate when cost is missing and token counts exist. Estimates ignore discounts. Check your plan for actual billing. An unknown cost leaves the total null and the known subtotal visible.
