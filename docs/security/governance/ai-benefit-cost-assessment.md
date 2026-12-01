# AI Benefit and Cost Assessment

**Owner:** Sidique Jeleel · **Assessed:** 1 December 2026 · **Review:** 1 June 2027
**Scope:** the five GPT-4.1 call sites in live use on this platform.

## Benefit

The AI systems are not decorative. Each replaces a decision a person would otherwise make by hand:

| System | What it replaces | Benefit |
|---|---|---|
| `agent_loop.py` | Hand-written routing from alert to action | The model chooses which tools to use and in what order, so a new detection does not need new routing code |
| `bridge.py` | The pre-programmed task dispatcher | A dequeued task runs through reasoning instead of a fixed path |
| `kernel_agent_loop.py` | Manual context assembly per turn | Kernel memory management keeps context without a human pruning it |
| `kernel_agent_runner.py` | Manual run bookkeeping | Each invocation becomes an attributable kernel process with a PID |
| `mission_orchestrator.py` | A human coordinating several agents | Missions run asynchronously with agent-to-agent messaging |

The measurable benefit is coverage and speed of security work that one person could not otherwise perform: 2,339
findings and 615 open findings are triaged, correlated and enriched by a fleet rather than by hand.

## Cost

| Cost | Measured? | Value |
|---|---|---|
| External model API spend | **No** | Not recorded per invocation. The platform does not capture token counts or cost per call, so no financial figure is stated here rather than an estimate dressed as a measurement. |
| Invocations in the recorded window | Yes | 90 recorded, of which 82 completed, 2 failed, 6 cancelled |
| Failure cost | Yes | 2 failed invocations: work the agent did not do, silently, until the failure was read |
| Owner time | Yes, qualitatively | One person holds every AI role; there is no dedicated AI budget line |
| Risk carried | Yes | 11 open AI risks, highest score 6 of 9, none yet treated |

## Assessment

The benefit is real and is the reason the platform functions at this scale. The cost is genuinely unknown in money,
which is the honest position: a benefit and cost assessment that invents a monthly figure would be worse than one that
names the gap. Two consequences follow and both are open items:

1. **Cost per invocation must be recorded** before this assessment can be called financial. Token counts and model
   price are both available at call time and are simply not being written down.
2. **The failure rate is low but unexplained.** 2 of 90 failed and nobody has read why. Until they are read, the cost
   of failure is unquantified.

The determination is that the benefit outweighs the cost for the four reasoning systems that replace routing, and that
`mission_orchestrator.py` carries the highest blast radius of the five because it coordinates other agents. No system
is recommended for removal, and none is approved: approval is a separate decision that remains outstanding.
