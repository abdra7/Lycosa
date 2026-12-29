# Which models work with Lycosa

Lycosa hosts no models. It uses the ones you have: a key for a cloud provider, a
subscription where the provider allows it, or a program on your own computer.

## Chat, tasks and workflows

Any chat model of the providers below. You pick it from the list the provider gives.

## How much a model thinks

A session's settings offer *Effort* where the provider says which levels its models
have: the Claude plan, a ChatGPT plan, OpenCode Go and Zen, and Z.ai. The other providers
use their own default.

## Agents with tools

An agent has to ask for tools in a form Lycosa can check. There are three ways, and
Lycosa finds the right one by itself:

1. **Own tool calls:** the model was made for it. The most reliable way.
2. **A fixed answer form:** the provider holds every answer to a form with one tool
   call or one answer. This is how small local models without tool calls can work.
3. **Through text:** the model is asked to write one exact JSON object. A model that
   gets it wrong is corrected twice; if that happens in two turns, the session goes
   back to Chat and nothing is run.

The rules about what asks you first are the same for all three: see
[What a Lycosa agent may do](AGENT_PERMISSIONS.md).

"Tried first" means that the provider's own page doesn't promise tool calls for every
model, so Lycosa tries them and changes to the other way when the model refuses. It
also changes when a local model never saw the tools: the chat template of some models
leaves them out without a word, and the size of the prompt shows it.

**What was tried for real:** OpenRouter's free models in Chat, in workflows and as an
agent, on Windows; DeepSeek R1 14B (distilled) and Llama 3.2 1B in Ollama for chat, on a second
computer. All other providers are checked against their documented answers, not with a
real key.

## Providers

This table is made from the app's own list (`backend/config/llm_providers.yml`).

<!-- provider table: start -->

### Cloud

| Provider | How an agent uses tools |
|---|---|
| Anthropic (Claude) | own tool calls |
| Arcee AI | tried first, else through text |
| Cerebras | tried first, else through text |
| DeepInfra | tried first, else through text |
| DeepSeek | own tool calls |
| Fireworks AI | tried first, else through text |
| GMI Cloud | tried first, else through text |
| Google Gemini | own tool calls |
| Groq | tried first, else through text |
| Hugging Face Inference Providers | tried first, else through text |
| Kilo Code Gateway | tried first, else through text |
| Kimi (Moonshot AI) | tried first, else through text |
| Meta Model API | tried first, else through text |
| MiniMax (API or M Plan) | tried first, else through text |
| MiniMax (China) | tried first, else through text |
| Mistral AI | own tool calls |
| Nebius Token Factory | tried first, else through text |
| NovitaAI | tried first, else through text |
| NVIDIA Build (NIM) | tried first, else through text |
| Ollama Cloud | tried first, else through text |
| OpenAI | own tool calls |
| OpenCode Zen | tried first, else through text |
| OpenRouter | tried first, else through text |
| Qwen (Alibaba Cloud Model Studio) | own tool calls |
| StepFun | tried first, else through text |
| Tencent TokenHub | tried first, else through text |
| Together AI | tried first, else through text |
| Vercel AI Gateway | tried first, else through text |
| xAI (Grok) | own tool calls |
| Xiaomi MiMo | tried first, else through text |
| Z.ai (GLM) | tried first, else through text |

### Subscription plans

| Provider | How an agent uses tools |
|---|---|
| Alibaba Cloud Coding Plan | tried first, else through text |
| Alibaba Cloud Token Plan | tried first, else through text |
| ChatGPT plan (Sign in with ChatGPT) | tried first, else through text |
| Claude subscription | through text |
| Command Code Provider | tried first, else through text |
| OpenCode Go (subscription) | tried first, else through text |
| Z.ai GLM Coding Plan | tried first, else through text |

### On your computer or network

| Provider | How an agent uses tools |
|---|---|
| ClawRouter | tried first, else through text |
| Jan | tried first, else through text |
| LiteLLM proxy | tried first, else through text |
| llama.cpp (llama-server) | tried first, else through text |
| LM Studio | own tool calls |
| LocalAI | tried first, else through text |
| Ollama | tried first, else a fixed answer form |
| OpenAI-compatible endpoint | tried first, else through text |
| SGLang | tried first, else through text |
| vLLM | tried first, else a fixed answer form |

<!-- provider table: end -->

## Good first choices

- **Nothing to pay:** *Free Models Router* (`openrouter/free`) on OpenRouter. Free models
  often say "too many requests"; a workflow then waits and tries again. Their providers may
  keep what you send, so don't use them with private documents.
- **Private:** a model in Ollama, LM Studio or another local program. *Nodes → the
  computer → Best models for this computer* shows what fits it, with the official link.
- **In every workflow, two models are better than one:** set a second model in
  *Settings → Providers → Routing & fallback*. It is used when the first one can't answer.
