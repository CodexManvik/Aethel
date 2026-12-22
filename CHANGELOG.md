# Changelog

## Unreleased

### Added
- **First-run screens:** a new install asks for a key and checks it, or finds LM Studio, Ollama or llama.cpp running on this PC, or uses a .gguf file. Every screen can be skipped.
- **Ctrl+K** finds any screen or action: a new conversation, a persona, a call, a learned skill (it asks for the values it needs), private mode, the web, or stopping every task.
- **Settings → Permissions:** the folders tasks may read and change, and the commands they may run, without editing a file. Changes apply at once, to a running task too. What's always refused is listed and can't be loosened there.
- **Undo file changes** is on the Tasks screen as well, so an older task can still be undone.
- "Try again" under a reply that failed, tables and headings in replies, a copy button on code, and formatting while a reply is still being written.
- Links to each section of Settings.

### Fixed
- A provider's rate limit no longer ends a task or a reply that could wait. Aethel tries your other models, then waits if the provider says it will be free again soon, and tells you it's waiting.
- A request too long for a model goes to the next one, or leaves out the oldest results.
- A tool call the provider rejects is asked for again instead of ending the reply.
- Errors say what happened and what to do, in plain words.
- An action you decline isn't asked for again, and Aethel is told not to reach the same result another way.
- Tasks notice when they're repeating themselves, and a plan uses your real home folder.
- Desktop clicks accept the positions models actually send, and a click that can't be placed touches nothing.
- Facts about you are remembered even when the small local model (Laya) isn't available.
- With a key for only one job's provider, conversation and tasks stand in for each other. A job set to run on this PC never does.
- A mistake in `permissions.yaml` can't stop Aethel starting. It asks before everything until the file is fixed.
- Settings: Enter saves, failed saves say so, an endpoint's address is completed ("localhost:1234"), and changing a provider clears the old one's model.
- The message box is ready to type in when a conversation opens.

## v2.0.0-beta.2 (2026-11-05), pre-release

### Security
- Office no longer runs macros in files a task opens.
- Network paths aren't contacted when a task's action is being checked, only after you approve it.
- Text from a task can't plant a fake macro in a learned skill.
- Shortcut checks no longer depend on how the keys are spelled.
- Private mode no longer lists Gemini's models or downloads the face models, and traffic to a model on this PC skips system proxies.

### Fixed
- Shell commands with quoted paths work on Windows.
- A bad port in an endpoint's address can't stop Aethel starting, and neither can odd settings from the old app.
- Deleting a conversation also stops its tasks and removes their screenshots and file copies.
- Macros keep your capitals and encode addresses properly, and a step that never ran no longer counts as done.
- Text checks read Excel and PowerPoint files, and checking that a file exists no longer reads it.
- A broken skill or persona file no longer hides the others.
- Links open in your browser.
- Plus smaller fixes to providers, undo, folder listings, the Office tools and conversation switching.

### Removed
- The original prototype backend, its install scripts and its requirements files. `backend/aethel` is the whole backend now.

## v2.0.0-beta.1 (2026-10-21), pre-release

The first release of Aethel v2, a rebuild of the original prototype. It's a beta: the evaluation work and first-run onboarding (Phase 6) are still to come.

### The app
- **A Windows installer** (`Aethel_2.0.0-beta.1_x64-setup.exe`). It installs to Program Files for every user and needs admin rights once.
  - The first launch sets up Aethel's own Python 3.11 and its packages in your `~/.aethel`. That takes about 3 minutes and 580 MB, needs the internet, and happens once.
  - Every package is checked against a pinned hash.
  - Later launches take a few seconds.
- **Your data lives in `C:\Users\<you>\.aethel`:** settings, conversations, memory, personas, the runtime and models. Uninstalling leaves it, so delete that folder to remove everything.

### What it does
- **Chat** with a warm built-in companion, or **personas** you create:
  - the model drafts a persona from a description, and you pick its face from four portraits;
  - a character sheet, a voice blend, its own accent colour, and a style learned from a chat export;
  - a tone engine;
  - photos it sends that keep its face, checked by an optional local face check.
- **Calls:** hands-free voice with barge-in. Azure Speech, or this PC's Whisper, hears you; Kokoro voices (on this PC) or Azure speak.
- **Tasks** on your computer:
  - plans, file and shell tools, desktop control of any app through accessibility, Office automation, and a background browser;
  - approvals for anything outside your allowed folders, and undo for file changes;
  - a replay timeline.
- **It learns:** finished tasks become reviewable Markdown skills, and repeated ones compile into macros that replay with a small local judge (Laya) and call the LLM only when something has changed.
- **Memory:** facts it remembers, earlier conversations, and per-persona facts, all visible and editable.
- **Web:** search and reading with citations, switchable per conversation.
- **Models anywhere:**
  - Groq, Gemini, OpenRouter, and any number of your own OpenAI-compatible endpoints (LM Studio, Ollama, vLLM, another PC);
  - a local `.gguf` with `llama-server` from any folder, or downloaded in the app;
  - images from Gemini, OpenRouter, any OpenAI-compatible images server, ComfyUI with your own workflow, or local Z-Image Turbo.
- **Private mode** keeps everything on this computer.

### Known limits
- **SmartScreen warning:** the installer isn't code-signed, so Windows shows one. Choose "More info", then "Run anyway".
- **Node.js** is needed for the background browser and Desktop Commander. Without it they say so, and the rest works.
- **Not measured yet:** several thresholds (end-of-turn, identity, style recall) are marked "not measured" in Settings. Phase 6's evaluation calibrates them.
- **Windows only.**
