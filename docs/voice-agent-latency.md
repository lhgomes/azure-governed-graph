# Old model against new model: latency

ILLUSTRATIVE - synthetic data. Everything here was measured on 2026-12-17 on gg-dev.

- **Old model**: `rg-gg-dev-160114fab7fb` (Sweden Central). The push-to-talk Voice mode: speech to text, the governed turn,
  then speech out, sentence by sentence, with the orchestrator as it was before the performance changes.
- **New model**: `rg-gg-dev-0dc310630c39` (Germany West Central, Search in Sweden Central). The Foundry voice agent `gg-voice`
  in front of the hosted conversation engine, with all the improvements: one direct audit read, screening overlapped with the
  context load, and audio streamed to the page.

Both run the same governed turn code path and the same guardrails; the new model has the three changes below.

## Result

| What the presenter sees | Old model | New model | Change |
|---|---|---|---|
| First guide audio, after the 8.7 s recording is handed over (median of 5) | 13.4 s (13.0 to 14.5) | 10.0 s (9.1 to 11.7) | 3.4 s faster (25%) |
| Whole answer finished playing (median of 5) | 38.3 s | 32.6 s | 5.7 s faster; answers differ in length (26.9 s and 22.7 s of audio) |
| Opening disclosure heard after connecting (median of 5) | 5.1 s (4.9 to 6.3) | 6.9 s (6.5 to 9.5) | 1.8 s slower |
| Governed turn in the orchestrator, warm median / p95 (20 turns) | 8.0 / 10.8 s | 4.9 / 6.5 s | 3.1 s faster (39%) |
| Speech ready in the benchmark, warm median / p95 | 9.4 / 11.6 s | 6.7 / 8.9 s | 2.7 s faster |
| Answers passing the quality check (20 turns) | 17 of 20 | 17 of 20 | same |
| Turns that fell back to a human advisor (20 turns) | 0 | 0 (see the caveat on a first run) | same |

![From the end of the recording to the guide's voice](img/voice-agent-latency.svg)

The new model is faster to the first guide audio and to the end of the answer, and slower to open. The voice agent was already
faster to the first guide audio before the three changes (see [What the voice agent alone changed](#what-the-voice-agent-alone-changed));
the three changes then made the governed turn itself shorter, which the voice agent does not change.

## What each model does

```mermaid
flowchart LR
    subgraph OLD["Old model"]
        direction LR
        o1[Presenter releases button] --> o2[Page sends the recording]
        o2 --> o3["Demo server: speech to text<br/>1.5 s"]
        o3 --> o4["Orchestrator: governed turn<br/>about 10.7 s with the 4 s load"]
        o4 --> o5["Speech per sentence<br/>first sentence at 13.4 s"]
        o5 --> o6[Page plays sentence 1, the rest stream]
    end
```

```mermaid
flowchart LR
    subgraph NEW["New model"]
        direction LR
        n1[Page sends the recording] --> n2["Demo server feeds it to the voice agent<br/>paced, plus end-of-speech wait"]
        n2 --> n3["Voice agent: speech to text<br/>then hosted engine"]
        n3 --> n4["Same orchestrator turn<br/>4.9 s, load and screening overlapped"]
        n4 --> n5["Speech out<br/>first audio at 10.0 s"]
        n5 --> n6[Relay streams 1 s pieces to the page as generated]
    end
```

## Where the governed turn spends its time

![One governed turn, call by call](img/governed-turn-breakdown.svg)

The median turn of each deployment, traced in Application Insights (request 8.1 s old, 4.9 s new):

| Step | Old model | New model |
|---|---|---|
| Load journey, conversation and audit history, before the workflow starts | 4.3 s | 0.3 s |
| Content screening (Content Safety) | 1.3 s | 0.25 s remaining wait |
| Intent routing (decision model) | 0.14 s | 0.13 s |
| Search, member values, ranking (parallel) | 0.2 s | 0.35 s |
| Writer model call (`gg-counsellor`) | 1.4 s | 1.5 s |
| Review model call (`gg-counsellor`) | not run in this turn | 1.3 s |
| Audit write and commit | 0.5 s | 0.5 s |

![Stage medians](img/governed-turn-stages.svg)

Warm medians over 20 benchmark turns per deployment, in the same units as the chart. Stage timers overlap, so rows do not add up
to the whole turn.

**The decision model and the audit are not where the time goes.** Intent routing takes about 0.14 s for two decision calls,
the review's decision checks about 0.3 s together, and the audit write is 14 ms inside the commit; the Service Bus audit events go
out after the reply. The remaining time is storage plumbing (removed by the changes below) and two model calls, which are the
guardrail itself.

## The three changes that make the new model faster

1. **One audit record is read, not the member's whole history.** To check that the previous answer was delivered with a checked
   audit record, `_explanation` in [service.py](../src/governedgraph/orchestrator/service.py) used `read_member`, which lists and
   downloads every audit record the member has ever had (one blob per response) and then scans ten legacy partitions. It now calls
   `read_response` in [store.py](../src/governedgraph/explainability/store.py), which reads the one blob whose name is derived from the answer
   reference. This removed 3 to 4 s of load (4.3 s to 0.3 s in the traced median turn, 3.1 s to 0.07 s in the benchmark median), and the growth with use: in the old benchmark the load
   rose about 32 ms per turn as audit records for the same member accumulated; in the new one it is flat (-2 ms per turn, 0.07 s
   median). It is a scan, not a storage-speed problem: each blob call took about 9 ms, and a Cosmos DB point read is documented
   at under 10 ms at p99, so another data store would not have removed it.
2. **Screening starts while the context loads.** [prescreen.py](../src/governedgraph/orchestrator/prescreen.py) starts the Prompt
   Shields check of the current message as soon as the member is authorized and screens all history batches in parallel once the
   history is loaded. The workflow's first step still takes these results before the intent agent or any model sees the message; a
   blocked or failed check fails closed as before, and a message or history that differs from what was screened early is screened
   again directly. Screening dropped from 1.4 s to 0.15 s at the median.
3. **The demo relay streams.** [agent_stream.py](../src/governedgraph/voice/agent_stream.py) sends the guide's audio to the page in
   pieces as the agent generates it (the first after 0.4 s of speech, then 1 s pieces), with transcript text and the turn
   evidence as they arrive. Before it, the relay collected the whole answer plus a 1.5 s settle before playing anything: first audio
   came at 33.7 s in the one run that completed (of three), and the 500 ms end-of-speech setting made natural speech unreliable.

## What the voice agent alone changed

Earlier on 2026-12-17, before the three changes, I compared the voice agent itself with the old Voice mode on the same two
deployments, with the same 8.7 s recording:

| Measure | Old Voice mode | Voice agent itself | Demo "Voice agent" button, before change 3 |
|---|---|---|---|
| First guide audio after the customer stops speaking | 10.5 to 12.2 s (one run 18.7 s) | 9.3 to 10.3 s | 33.7 s (one run) |
| Opening disclosure heard after connecting | 7.9 s | 14.4 s | 14.4 s |
| Runs that completed | 3 of 3 | 4 of 4 | 1 of 3 |

So the voice agent alone was already faster to the first guide audio, by about 1.2 to 1.9 s across the two ranges, before any
of the three changes. The old path's time zero was the button release and the agent's the true end of speech, which favours the
old path slightly. In that run the audio streamed straight into the agent; the Result table goes through the demo page, which adds
about 2.5 s to feed the recording, so the two tables are not directly comparable. The demo button's 33.7 s came from its relay waiting
for the whole answer before playing anything (see change 3).

What the voice agent cannot do is remove the governed turn: the hosted engine forwards each final transcript to the same
orchestrator, which has to produce the whole checked text before anything is spoken. The turn itself got shorter (8.0 s to 4.9 s)
because of the three changes. Around the turn, the voice agent changed:

- Speech to text is faster (0.2 s against 1.5 s), but the agent waits for silence to decide the customer has stopped, where the
  button is exact (about 1.3 s at the 1000 ms setting that persona sessions use).
- The opening is slower, because the hosted engine starts on demand. I did not confirm this; it is the measured difference
  (6.9 s against 5.1 s).
- The demo feeds the recording to the agent at four times real speed, about 2.5 s for 8.7 s of audio, which the old path does not
  pay.

## How this was measured

- **Push-to-talk path**: a script drives the demo page's websocket through APIM as the page does, on each deployment, with the same
  8.7 s recording (the first line of the annelies persona), acknowledging playback as the page does. Time zero is the moment the
  recording is handed over. 5 runs each, in parallel.
- **Governed turn**: the demo's benchmark mode, 3 cold and 20 warm turns of fixed questions per deployment, through the old
  bridge on both (so it measures the orchestrator, not the voice agent). The old deployment's run was taken on the same afternoon,
  before the changes; the new one is the warm run after the deployment settled.
- **Call-by-call turn**: the median benchmark turn of each deployment, with its workflow and tool spans from Application Insights.

## Caveats

- **Small samples.** 5 push-to-talk runs per deployment and 20 benchmark turns, and 3 old and 4 voice agent runs in the earlier
  comparison. The ranges in the tables show the spread; they are not a benchmark.
- **Different regions.** Old is in Sweden Central, new in Germany West Central. I did not isolate a region effect, here or in the
  earlier voice agent comparison; the writer-call and search times are within about 10% of each other.
- **The two models do not do identical work.** In the benchmark the new deployment ran the full review model call in 12 of 20
  turns, the old in 8 of 20 (14 of 20 on the new one before the changes). The old model's median traced turn made one model call, the new one's
  made two, so the improvement above is not at the expense of less checking. I did not find why the old deployment skipped the
  review more often.
- **Answers differ in length** between the two models (26.9 s and 22.7 s of audio), which moves the "finished playing" row. The old model
  also appends a feedback prompt after the answer; the agent mode does not.
- **The split of the first 8.7 s in the new model is inferred.** The measured points are the end of the recording, the turn
  evidence arriving at the demo server (8.7 s) and the first audio (10.0 s); the forwarding, end-of-speech wait and speech to text are
  grouped, and the 4.9 s turn is from the benchmark.
- **A first benchmark right after the latest deployment had 7 of 20 turns fall back to a human advisor after about 16 s**, with
  the member-values call timing out and no model call made. A rerun about ten minutes later had none. I did not establish the
  cause; it looked like a post-deployment transient, but I cannot rule out a link to the changes. The numbers above are from the rerun.
- **The audit scan could not be counted directly**: the storage firewall blocks this machine, so how many storage calls came
  from the scan is inferred from the trace and the per-turn growth.

## What is still slow

- The two sequential model calls, about 3 s, are the guardrail (writer, then answer review). Skipping or merging the review would
  change a control, so it is not proposed here without a decision.
- The customer's conversation memory still lives in the Foundry Conversations API: a retrieve and an item list at the start of
  the turn (about 0.17 to 0.19 s each from this machine), the same list again at the end, and a write before commit. Keeping a
  bounded conversation in the already-loaded journey record would remove them, but changes where the customer's context lives.
- Feeding the recording to the voice agent at four times real speed costs about 2.5 s in the demo.

The charts are drawn by [draw_latency_chart.py](../scripts/draw_latency_chart.py) from the numbers in this document.
