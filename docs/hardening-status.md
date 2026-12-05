# Rolling 0.x hardening status

This is the repository-local disposition for the completed hardening tracker (#702).

## Completed safety work

| Work | Merged evidence |
| --- | --- |
| Native RUN authorization (#687) | #722 |
| Durable JSON result boundary (#688) | #727 |
| Table property sizing / release failures (#689) | #728 |
| Pre-execution cleanup (#690) | #723 |
| Owner-fenced Table release retries (#691) | #725 |
| Streaming terminal observer/cancellation (#692) | #732 |
| Atomic duplicate in-process release (#693) | #724 |
| Bounded Service Bus contention (#694) | #726 |
| Structured SSE events (#695) | #731 |
| Invoke serialization before completion (#696) | #730 |
| Blob renewal safety evaluation (#697) | #733; renewal retained, not replaced with an unsafe fixed deadline |
| Opt-in session-aware Service Bus routing (#698) | #754, #757, #795; live broker proof on Standard tier; retains distributed lock by default |
| Core versus distributed guidance (#699) | #734 |
| Concise multilingual onboarding / Beta positioning (#700) | #745 |
| Deferred runtime edge triage (#701) | #748, #751, #753, #755, #756; triaged with focused fixes |
| Native configuration admission (#738) | #740; breaking migration documented |
| Blob task-path replay ordering (#737) | #741 |
| Scale-out thread-store guard (#739) | #742; breaking migration documented |

## Follow-up tracking

- Runtime edge triage (#701): focused fixes merged in #748 (decoder recursion), #751 (Durable host cancellation), #753 (stream construction), #755 (Cosmos emulator client cleanup), and #756 (transport ownership handoff). Unresolved cloud edge hypotheses are tracked in `docs/deferred-edge-triage.md`.
- Session-aware Service Bus routing (#698): shipped in #754 and #757 with opt-in `session=True`. Distributed locking (`ThreadLock`) remains required for multi-host and mixed-surface topologies.
- External outreach (#371) and credential scope (#382).
- The inexpensive Blob backend remains the first named distributed option. No new backend or feature family is approved merely by this status document.
