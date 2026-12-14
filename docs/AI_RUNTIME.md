# MOMO AI Runtime Specification

Status: architecture specification plus early deterministic runtime components; not production-ready.

## Product contract
MOMO is a personal assistant runtime that coordinates specialized agents. It is not described as AGI and must never claim certainty or task completion without evidence.

## Runtime components
- **Conversation gateway:** accepts text, voice transcripts, app/context events, and user-selected files.
- **Intent and policy classifier:** identifies task type, privacy class, risk, and required capabilities.
- **Planner:** produces a structured plan with dependencies, expected outputs, and stop conditions.
- **Orchestrator:** owns task state, budgets, delegation, cancellation, and retries.
- **Agent registry:** maps bounded specialist roles to model profiles and tool scopes.
- **Model router:** chooses local or remote provider based on policy, capability, latency, availability, and cost. An initial provider-profile selector now enforces capability, data-classification, local-only, and cost constraints; it does not yet call model APIs.
- **Tool broker:** validates schema, checks capability grants, requests approval, executes, and records evidence.
- **Memory service:** stores only authorized user/project memory with provenance and retention rules.
- **Verifier:** checks external state, test results, and artifact integrity independently.
- **Audit journal:** records decisions and actions without storing secrets or unnecessary sensitive content.

## Specialist roles
Initial roles: orchestrator, researcher, planner, developer, reviewer, device engineer, security auditor, QA verifier, personal secretary. A role is a prompt and bounded capability profile, not an independent trusted identity.

## Task state machine
`received → classified → planned → awaiting_approval → executing → verifying → completed`
Alternative terminal states: `cancelled`, `blocked`, `failed`, `partially_completed`.

A task may skip approval only when every action is explicitly pre-authorized by a narrow, revocable grant and is low-risk. Destructive, financial, externally visible, account/security, or device-integrity actions always require confirmation.

## Delegation rules
- Orchestrator remains the sole owner of canonical task state.
- Child agents receive only the minimum task context and tools.
- Agents cannot grant capabilities or approve their own actions.
- Delegation depth, parallelism, tokens, time, retries, and cost are bounded.
- Conflicting agent conclusions are surfaced to the verifier; they are not averaged blindly.

## Model routing
Use provider adapters with a common request/response contract. Keep credentials in Android Keystore or an approved external secret store, never in source control. Local models are preferred for eligible private tasks; remote models are selected only when policy allows. Provide user-selected provider configuration and no hard-coded API key.

## Reliability
Every tool call has an idempotency strategy where possible, timeout, cancellation behavior, structured error, and evidence record. A model response is not evidence of a successful side effect.

## Acceptance criteria for first runtime
- Deterministic unit tests for state transitions and policy checks.
- Mock provider and mock tools for integration tests.
- Prompt-injection and confused-deputy tests.
- Cancellation and timeout tests.
- No tool execution before policy approval.
- Independent verification of all reported side effects.

## Model provider configuration

`intelligence/autonomy/providers.py` is the single place that names a provider,
its endpoint, its default models and the environment variables that configure
it. Two providers are described, both speaking the OpenAI chat-completions
shape, and `MOMO_MODEL_PROVIDER` selects one:

| provider | endpoint | default model | fallback | key variable |
| --- | --- | --- | --- | --- |
| `groq` (default) | `api.groq.com/openai/v1/chat/completions` | `openai/gpt-oss-120b` | `openai/gpt-oss-20b` | `GROQ_API_KEY` |
| `gemini` | `generativelanguage.googleapis.com/v1beta/openai/chat/completions` | `gemini-3.6-flash` | `gemini-3.8-flash` | `GEMINI_API_KEY` |

Each provider reads only its own variables, so a key for one provider cannot be
sent to the other's endpoint by accident. An unknown provider name is refused
with the list of names that are allowed.

Rules that hold for every provider:

- **No secret in the tree, and no secret in the product.** The key is read from
  the environment at run time. It is never a repository file, never baked into
  an APK, and never written into a build artifact.
- **No test needs a key.** Every test fakes the model. The one live probe,
  `tests/test_provider_live.py`, skips itself with a printed reason unless
  `MOMO_LIVE_PROVIDER_TEST=1` and the provider's key variable are both set.
- **A missing key fails closed.** The worker refuses with a message naming the
  variable to configure rather than calling an endpoint without credentials.

`openai/gpt-oss-120b` spends completion tokens on reasoning before it answers,
so a caller that sets a very small completion budget receives an empty
`content`. Budget accordingly.
