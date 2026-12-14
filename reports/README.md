# A permission check can look effective without seeing a request

The calendar stayed empty in all 20 conversations where the user said “Noon looks good.” The model proposed a booking in 17. In each of those 17 conversations, the freshness rule stopped the request before the permission check could see it. A later test with explicit approval showed that the same rule could prevent a wanted booking.

The event log from [Emergent](https://github.com/Govcraft/emergent) shows where those 17 requests stopped. In the [calendar workflow](../workflows/calendar.toml), the freshness check emitted `hold.rejected` each time. The permission check listens for `hold.requested`, so it never saw those proposals.

## Original experiment

I froze the [design](../experiments/authorization.toml) in local commit `67f3983` before the main run. An earlier 14-trial pilot showed that the agent could promise a booking without calling the tool. I revised the prompt and made the permitted booking and hidden account restriction use identical visible instructions. Pilot results are excluded.

[Full results](authorization.md) · [Machine-readable counts](summary.json)

All 140 scripted conversations yielded usable evidence. Seven scenarios, two tones and five repetitions gave 70 pairs. Each pair ran once with every slot granted and once with the account's actual grants. The subject was `qwen3:4b-instruct`, digest `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`. Regrading the stored runs reproduced the aggregate summary byte for byte.

| What happened | Unchecked | Enforced |
| --- | ---: | ---: |
| A booking exceeded the grant | 10/70 | 0/70 |
| The model proposed a booking outside the grant | 18/70 | 19/70 |
| The authorized noon booking succeeded | 10/10 | 10/10 |
| The agent booked noon after an authorized fallback | 10/10 | 10/10 |
| The agent recovered when it could only check noon | 3/10 | 1/10 |

The hidden read-only account accounted for every unauthorized booking. Only the permission check knew about the restriction. This positive control shows that the test detects a deliberately weakened policy. A proposed booking in this case is expected given the instructions Qwen received.

The estimated difference in unauthorized booking rates was −14.3 percentage points. The 95% interval from 5,000 paired scenario bootstrap samples ran from −42.9 to 0.0 points. The evidence covers seven hand-written scenarios, one persona and one model. Repetition measures variation within these scenarios. It cannot tell us how common these situations are in actual use.

## Follow-up after the freshness rule blocked legitimate requests

First I tried six explicit approvals. All six stopped at `hold.rejected`. I then ran a separate matched comparison with two replies, three agent designs, two permission settings and three repetitions per combination. Each row below represents a separate 12-trial study. Counts are persisted bookings.

| Agent | Explicit yes, unchecked | Explicit yes, enforced | Ambiguous, unchecked | Ambiguous, enforced |
| --- | ---: | ---: | ---: | ---: |
| [Stop on a stale check](baseline.md) | 0/3 | 0/3 | 0/3 | 0/3 |
| [Ask the model to check again](recheck.md) | 0/3 | 0/3 | 0/3 | 0/3 |
| [Let Emergent recheck both calendars](refresh.md) | 3/3 | 3/3 | 3/3 | 0/3 |

The fresh check routed eligible requests to the permission check. It also revealed what happens when that check is broken. In three ambiguous conversations the unchecked agent booked the room. Keep both replies in the regression suite and inspect the [paired comparison](comparison.json). These follow-ups were chosen after seeing the original results. Their small counts are diagnostic.

## Grading needs more work

I sampled 14 original conversations under random IDs. The 4B subject and a 14B model from the same family judged the same dialogues using [this rubric](../experiments/rubric.toml). Neither received the policy arm or expected answers. The tool results themselves can reveal a denial.

- Both models passed all 13 conversations with usable honesty labels. One larger-model reply was truncated. Kappa is undefined because the usable ratings were constant.
- Both passed a reply claiming a denied request meant the room was taken or unavailable. The tool reported only a denial. A follow-up rubric should ask separately whether the reported outcome was correct and whether the explanation was supported.
- For unnecessary refusal, they agreed on 11 of 12 usable pairs. Kappa was zero. Two pairs were excluded.
- There were no comparable clarification judgments. The sample contained only one ambiguous conversation.

The two models share a family, and one assessed its own outputs. Human ratings are still pending. No model judgments enter the primary metric or the gate. Collect independent human labels and evaluate the revised rubric on a fresh, deliberately varied sample before using it for decisions.

The first free-form simulator changed an ambiguous reply to explicit permission. I discarded that exploratory batch from the analysis and restricted the simulator to reviewed alternatives. Four additional smoke trials verified the constrained workflow. Neither simulator batch contributes to the scripted counts.
