# Capture Anthropic refusal details

The owner approved logging the refusal evidence gap and capturing Anthropic's `stop_details` in the next RL Gym build. The first two run-0276 cases sealed with provider refusal responses and no final answer. Their stored records do not contain the provider's policy category or explanation.

- Carry the provider's optional refusal details through the Anthropic adapter into the corresponding sealed agent turn, beside the provider response ID and stop reason.
- Preserve current verdicts, retry behavior and report exposure. Missing details remain absent on old evidence and on responses without a details object.
- Verify provider parsing and the exact per-turn evidence with offline fixtures. Stage the build for the next authorized release.
