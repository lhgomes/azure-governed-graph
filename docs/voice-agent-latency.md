# Voice agent versus the old Voice mode: where the time goes

ILLUSTRATIVE - synthetic data. Measured on 2026-12-17 on gg-dev with one fixed 8.7 s customer recording (the first line of the
annelies persona), replayed into both deployments.

![Where the time goes](img/voice-agent-latency.svg)

The charts are drawn by [draw_latency_chart.py](../scripts/draw_latency_chart.py) from the numbers below.

## The three flows

```mermaid
flowchart LR
    subgraph OLD["Old Voice mode (rg-gg-dev-160114fab7fb)"]
        direction LR
        o1[Presenter releases button] --> o2[Page sends the whole recording]
        o2 --> o3["Demo server: speech to text<br/>1.5 s"]
        o3 --> o4["Orchestrator: governed turn<br/>about 8.8 s"]
        o4 --> o5["Speech per sentence<br/>first sentence at 11.3 s"]
        o5 --> o6[Page plays sentence 1, the rest stream]
    end
```

```mermaid
flowchart LR
    subgraph NEW["New: the voice agent itself (rg-gg-dev-0dc310630c39)"]
        direction LR
        n1[Customer speaks, audio streams in] --> n2["Voice Live waits for silence<br/>1.3 s"]
        n2 --> n3["Speech to text<br/>0.2 s"]
        n3 --> n4["Hosted engine, then the SAME orchestrator turn<br/>about 7.0 s"]
        n4 --> n5["Speech out<br/>first audio 1.2 s later"]
    end
```

```mermaid
flowchart LR
    subgraph BUILT["New: as the demo 'Voice agent' button is built"]
        direction LR
        b1[Page sends recording] --> b2["Demo server feeds the agent,<br/>adds 1.2 s of silence"]
        b2 --> b3["Agent steps<br/>about 9.6 s"]
        b3 --> b4["Demo server WAITS for the whole answer audio<br/>23.5 s answer, then +1.5 s settle"]
        b4 --> b5["One piece of audio sent to the page<br/>first audio at 33.7 s"]
    end
```

## Measurements

| Measure | Old Voice mode | New voice agent | New demo button |
|---|---|---|---|
| Opening disclosure heard after connecting | 7.9 s | 14.4 s (raw agent: 12.7 s) | 14.4 s |
| First guide audio after the customer stops | 10.5, 11.3, 12.2 s (one run 18.7 s) | 8.3, 8.6, 8.6, 9.4 s from the last audio sent; 9.3 to 10.3 s from the true end of speech | 33.7 s (one run) |
| Governed turn, as seen from outside | 8.1 to 9.6 s after speech to text | 6.7 to 7.3 s engine plus turn | same as the agent |
| Speech to text | 1.5 s | 0.2 s | 0.2 s |
| Waiting for the end of speech | none, the button says so | 1.3 s at 1000 ms silence (measured); about 0.8 s at 500 ms (expected, not measured) | about 0.8 s (expected) |
| Runs that completed | 3 of 3 | 4 of 4 | 1 of 3 |

Inside the orchestrator, one turn on the new deployment logged: topic and route decisions (fast), the member-values call, the
writer model call (about 3.2 s), then concepts, verdict and answer-quality checks (about 0.5 s), then delivery. These steps run in
the same orchestrator in both versions.

## The governed turn, step by step

![One governed turn](img/governed-turn-breakdown.svg)

Warm medians over 20 turns of the demo's benchmark mode (3 cold turns behave the same), plus one traced turn:

| Step | New deployment | Old deployment | Notes |
|---|---|---|---|
| Load journey and conversation context (Blob) | 1.7 s | 3.1 s | before the workflow starts; storage leases and many small reads |
| Screening (Content Safety) | 1.1 s | 1.4 s | one call, before anything else |
| Intent routing (decision model) | 0.15 s | 0.13 s | two decision calls |
| Search, member values, ranking | 0.4 / 0.03 / 0.05 s | 0.4 / 0.05 / 0.06 s | run in parallel |
| Writer model call | 1.5 s | 1.5 s | the Foundry agent `gg-counsellor` |
| Review: second model call plus decision checks | 1.5 s | 0.1 s median (3.1 s at p95) | the old deployment often skipped it |
| Audit write | 14 ms | 13 ms | the Service Bus audit events go out after the reply |
| Commit of journey state | 0.2 s | 0.2 s | |
| **Whole turn in the orchestrator** | **7.5 s** | **8.0 s** | model calls per turn: new 4 to 7, old 3 to 6 |

Stage timers overlap (the model-request timer sits inside the draft and review timers), so the rows do not add up
to the total; the traced turn is the additive view.

**What this says about your three expectations**

- **The decision model is fast.** Intent routing takes 0.15 s for two decision calls, and the three review checks together take
  about 0.3 s. They are not the problem.
- **The audit is not the problem either.** It is a 14 ms write inside the commit, and the Service Bus events are published after the
  reply. Making it more asynchronous would save almost nothing.
- **The 7 to 8 s comes from four things in sequence:** about 2 s loading state from Blob storage before any work starts, about 1.1 s
  of content screening, about 3 s of two sequential `gg-counsellor` model calls (writer, then review), and about 0.4 s of search and
  commit. Only the last is small.

**Where the time could be taken out, and the limits**

- Load and screening are independent of each other and could overlap, which would save up to about 1.1 s without weakening any gate
  as long as no model sees the text before screening finishes. Reading less from Blob storage per turn would cut the 1.7 s further.
- The writer and review calls are the guardrail itself (B2 and the answer review). Skipping or merging the review would change a
  control, so I would not do that without your decision.
- The two deployments do not do identical work: the old one made fewer model calls and often skipped the review. I did not find out
  why, so the old deployment's 8.0 s is not a like-for-like baseline.

## What this says

1. **The voice agent did not remove the slow part, and cannot.** About 7 to 9 s is the governed turn: screening, the intent
   agent, the writer model, the answer review and the audit commit. It is the same code in both versions, and the guardrails require the
   full checked text before anything is spoken. The agent only replaces the speech in and speech out around it.
2. **The agent itself is about as fast as the old path.** From the end of speech to first audio it measured 9.3 to 10.3 s,
   against 10.5 to 12.2 s before. It is not the cause of the slowness you are seeing.
3. **The slowness comes from how I built the demo relay for the Voice agent button.** It collects the whole answer, plus a
   1.5 s settle, before it plays anything, and the answer audio was 23.5 s long, so the first sound arrived at 33.7 s. The old path
   played the first sentence as soon as it existed.
4. **Three smaller costs are real.** The opening took about 6 s longer in the one comparison (the hosted engine appears to start on demand). The agent waits for
   silence to decide you stopped, where a button is exact. And no spoken "I'm checking your figures" placeholder exists on either path
   in the demo.
5. **The Voice agent button is unreliable with natural speech.** With the default 500 ms silence, the same recording failed 2 of 3 times:
   the agent never produced a complete answer within 120 s. The persona path avoids this by asking for 1000 ms silence, and the
   button does not.

## Caveats

- The old runs used three samples and the new demo button one successful sample, so treat these as indicative, not a benchmark.
- The deployments are in different regions: old in Sweden Central, new in Germany West Central with Search in Sweden Central. I did
  not isolate a region effect. The governed turn was not slower on the new deployment.
- Old time zero is when the recording is handed over (a button release). New time zero for the agent timeline is the real end of
  speech, after removing 0.92 s of silence that the recording carries at its end. That favours the old path slightly.
- The answer text differs between runs, so answer lengths differ and affect the "speech generated" end points.
- Orchestrator step timestamps are log times; where the first 2.6 s of the turn goes (screening, intent agent and the engine
  hop) cannot be separated from these logs.
