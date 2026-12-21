# Running the server by hand, Pi and the CLI

(Moved from the README on 2026-10-31.)

## Run the server by hand

```powershell
.\bin\serverz.exe -m C:\path\to\model.gguf --port 8090 --ctx auto --mtp --alias qwen3.8-27b
.\bin\serverz.exe --help all       # every option with its default (--help alone: the common ones)
.\bin\serverz.exe --list-models    # the models it can load (Hugging Face cache, %USERPROFILE%\.inferzero\models, model-dirs.txt), as JSON
                                   # (--speech-reserve BYTES: each context as a running server with speech to text would size it,
                                   #  its /props speech_reserve_bytes; zero-server passes it for Pi's model list)
.\bin\serverz.exe -m C:\path\to\model.gguf --plan-for 8,12,16,24 --kind b70
                                   # what --ctx auto would load on cards of those sizes, nothing loaded (docs/plan-for.md)
```

- **`--fit auto|speed|context|weights`** (with `--ctx auto`): what comes first when the GPU's memory is short.
  `auto` (the default): the faster form (decoded weights resident, every weight on the GPU) when it leaves at least
  75 % of the most context any form gives. `speed`: the faster form whenever it fits. `context`: the most context,
  the faster form only where it gives as much, so a larger share never gives a smaller context. On an integrated GPU,
  `auto` and `context` may keep part of the weights in host memory (the same RAM); `weights` is `context` with weights
  in host memory on a discrete card too (read over PCIe). The launchers' switch "Speed (on) or context (off)" sets
  `speed` or `context`, `auto` when left at the default. `--budget` decides the resident weights itself and takes no
  part.
- **When the model does not fit** (`--ctx auto`): the start stops before it takes any GPU memory and says, part by
  part, what the smallest context needs against what the GPU has: the model (for a MoE model whose experts stream
  from the SSD, the expert cache at its least among it: one layer's experts with its margin), that context, the image
  / audio encoders' and speech to text's reserves, the driver's margin and the snapshots. The encoders' reserve is
  kept so images and audio always work; `--mmproj -` (no images or audio) frees it, and the line says whether that
  alone covers what is short. `--ctx N` loads the context asked for instead, smaller than auto's least (4,096 tokens;
  1,024 for a model that nearly fills the GPU) if need be, and warns "does not fit ... expect paging" when even that
  is past the card. `--plan-for` gives the same line for cards of other sizes ([plan-for.md](plan-for.md)).
- **Speech to text only**: `serverz -m none` (`zero-server start -Model none`, the launcher's More >
  **Start speech to text only**) loads Qwen3-ASR alone (~3.2 GB of GPU memory; `--whisper auto` adds Whisper) for the Transcripts tab and
  `POST /v1/audio/transcriptions`. A chat model loads later, when a chat asks for one.
- Web UI: http://127.0.0.1:8090/: chats with images, audio and files (one folder per chat, kept by the server),
  voice messages and **Talk**, web search, documents the model reads and writes, a terminal, and with `--whisper` the
  **Transcripts** menu (files, recordings and meetings in one list): [USAGE.md, section 4](../USAGE.md#4-web-ui-and-other-apps).
- OpenAI API: `POST /v1/chat/completions` (streaming, `reasoning_content`, tool calls streamed while they are
  generated, string arguments and array / object arguments alike (Pi's `edit` puts its whole change in an array),
  `usage`; the last streamed chunk carries `usage` and llama-server's `timings` together),
  `GET /v1/models` (every model of `--list-models`, the loaded one first; the served context as `context_length`,
  llama-server's `meta.n_ctx` and `max_model_len`), plus `GET /health`, `GET /props`, `POST /tokenize`, `GET` /
  `DELETE /sessions` (session cache size / clear; from this computer only).
- Web tools (the web UI's, usable by any client): `POST /v1/tools/web_search` `{"query": ..., "max_results": 8,
  "engine": "auto"}` (Brave Search, Bing, DuckDuckGo and Wikipedia asked at once, their results merged and ranked as
  SearXNG does: a page several engines put high comes first; `engine` one of them or several joined by `,`; the
  answer's `engine` names those that gave results) and `POST /v1/tools/web_fetch` `{"url": ..., "offset": 0, "links": false, "chat_id": ...}`
  (in windows of 12K characters, at most what the model's context takes in one read); public http(s) addresses only
  (every host and redirect is resolved first: nothing on this machine or the local network). `--no-web-tools` turns
  them off, web_download too. What a URL gives:
  - a page: plain text with headings and lists; links to files and to GitHub issues / pull requests / commits (or
    written as a URL or `#123`) keep their URLs as `[text](url)`, the other links their text only, with a note of how
    many; `"links": true` gives every link's URL, to explore a site;
  - a text file (`.txt`, `.log`, `.csv`, JSON...): as it is, its name as the title;
  - a GitHub issue or pull request (`github.com/<owner>/<repo>/issues/<n>` or `/pull/<n>`): read from GitHub's API
    (no token: 60 requests an hour, 2-4 a thread) as Markdown, the description and every comment with its author and
    time, the files attached in the thread listed at the top, a pull request's review comments; the page when the API
    fails;
  - a PDF, Word, Excel or PowerPoint file (up to 20 MB): saved into the chat's files (`chat_id`; none: the uploads
    folder) and its text returned, as `read_file` reads it; `file_id`, `filename`, `kind` in the reply;
  - an image (PNG, JPEG, GIF, WebP, BMP, up to 20 MB): saved the same way; the web UI shows it to a model that sees
    images after that round of tools;
  - an audio file (MP3, M4A, AAC, WAV, FLAC, Ogg Opus, WMA, WebM, up to 60 MB): saved, and its first 30 minutes of
    speech as text by the speech service (Qwen3-ASR, else Whisper; the chat clips' cache); without the service, saved
    only. Ogg Vorbis is not decoded;
  - anything else (archives, programs, video): refused (415), without reading its body. A file's first bytes must be
    of its kind.

  The size each kind may have is decided from the headers before the body is read (a page or text 4 MB, a document or
  image 20 MB, audio 60 MB). A file is whole or nothing: one that announces more than its size (Content-Length) is not
  read, and one larger or cut is refused (413), one that stopped early (a stall, a dropped connection, the 2-minute
  deadline) too (504). A page or text is read up to its 4 MB, and the text says when it was cut. Any port of a public host, except those browsers refuse because other services listen
  there (SSH 22, SMTP 25, DNS 53, SMB 139 / 445, LDAP, IRC...: Chrome's restricted ports), on every redirect too. At
  most 4 fetches or views run at once; the others wait up to 2 minutes, then 429.
- `POST /v1/tools/web_download` `{"url": ..., "chat_id": ...}` (`tools/server_download.h`): a file of any type, saved as
  it is into the chat's folder; with `"project_id"`, into the project's folder (from this computer only). Two calls:
  - the first reads the link's headers and saves nothing: `filename`, `bytes` (-1: the site does not say), `type`, the
    final `url`, `program` (an installer or a script). The web UI shows them with Download / Don't download;
  - the second, with `"save": true` and that `filename` and `bytes`, saves the file and answers in lines of JSON:
    `{"got", "bytes"}` about once a second, then `{"done": {...}}` with its `file_id`, or `{"error"}`. A link that now
    gives another name or size is refused (409).

  `read_file` and `search_file` then take that `file_id` (a document, a text or source file; of an archive, a program
  or a video they only say what it is). Limits: 4 GB a file, at least 5 GB left free on the disk (checked during the
  download too), two downloads at once, 2 hours, 30 s without a byte. The file is written to disk as it arrives; a
  download that fails or is stopped leaves nothing. Addresses as for web_fetch. Nothing is opened or run, and on
  Windows the file carries the mark of a file from the internet. Shortcut files (`.lnk`, `.url`...) are refused, and a
  project's `AGENTS.md` / `CLAUDE.md` is never replaced (the download gets another name).
- `POST /v1/tools/web_view` `{"url": ..., "screen": 0, "links": false, "chat_id": ...}`: the page as a browser shows it
  (tools/web_view.h). Microsoft Edge runs headless (on every Windows 11; not found: 502): a screenshot of one screen
  (1280 x 900; `screen` 1-5: further down), saved in the chat's files like an image from web_fetch, and the page's text
  after its scripts ran (pages built by scripts read too), in the same windows and with the same links as web_fetch.
  5-15 s a page, one at a time. Edge's own requests go through a proxy inside the server (127.0.0.1, a free port) that
  connects to public addresses on web ports only (as web_fetch), checked on the address it connects to: a page cannot
  make Edge load anything on this machine or the local network, also through a redirect or a frame. The proxy serves
  only Edge's processes of a render running now (the process at the other end of each connection must be in that
  run's job), so no other program can use it. Each run has a new empty profile in %TEMP% (no cookies, logins or
  history; removed after, and ones left behind swept at every render once 30 minutes old), no extensions or sync,
  WebRTC's direct UDP off. Edge's processes are in a job: ended after 45 s at most, 3 GB of memory and 32 processes
  together, inheriting no handle of the server's but their output pipe; the server refuses to run Edge outside such a
  job. The URL reaches Edge's command line percent-encoded (no quote, space or control byte can leave its argument);
  the page's HTML is read from its first 4 MB.
- The web UI's memory and projects (`tools/server_memory.h`, `tools/server_projects.h`). They are served while a
  model loads, and only on this computer (not over the network), to the server's own page or a client that sends no
  Origin:
  - `GET` / `PUT /v1/memory[?project=<id>]` reads or sets the notes as one text (a project in the list);
  - `POST /v1/tools/remember` `{"fact", "project"?}` and `POST /v1/tools/forget` `{"match", "project"?}` add or
    remove a note; forget removes at most 3 notes a call, and in a project it falls back to the global notes;
  - `GET` / `POST /v1/projects` `{"folder", "name"?}` lists projects or adds one;
  - `GET` / `DELETE /v1/projects/<id>` reads a project with its AGENTS.md and memory, or removes it from the list;
  - `GET /v1/projects/browse?path=` returns the folder picker's listing;
  - the file tools take `project:<id>/<path>` together with `"project_id": "<id>"` (the chat's project: another
    project's files are refused), and `list_files` takes `{"scope": "project", "project_id"}`;
  - `run_command` takes `project_id`, so a project chat's terminal starts in its folder.
- Every reply carries `X-Content-Type-Options: nosniff` (a JSON or text reply is never run as a script or page).
  The web UI page also sends `X-Frame-Options: DENY` and `Content-Security-Policy: frame-ancestors 'none';
  object-src 'none'; base-uri 'none'`: no other site can show it in a frame and trick a click on it (delete chats,
  approve a command). OCR saves (`ocr_save`, into the chat's folder too) are refused with 403 from a page another
  local program serves; a client that sends no Origin, the server's own page and a remote session's page may save.
- Llama.cpp clients such as Unsloth Studio connect as to a llama-server: they read the context size and the token
  statistics from the fields above.
- Sampling and output (chat): `temperature`, `top_p`, `top_k`, `min_p`, `presence_penalty`, `frequency_penalty`,
  `repeat_penalty` / `repeat_last_n`, `logit_bias`, `seed` (0 is a seed too), `stop`, `max_tokens`; `logprobs` /
  `top_logprobs`; `top_k` 0 or less: no top-k (not sent: the model's own default);
  `presence_penalty` not sent: 1.5 during the reasoning (against endless reasoning; not on Gemma 4), 0 for the answer;
  `n` > 1 (without streaming; `/v1/completions` takes `n` too); `response_format` `json_object` / `json_schema` (sampling is constrained, so the answer
  always parses and fits the schema: types, properties / required / additionalProperties, items, prefixItems
  (`items: false`: none past them), minItems / maxItems, enum, const, anyOf / oneOf, allOf (object parts merged into
  one object, as llama.cpp does; other parts must all fit), `$ref` into `$defs` / `definitions` (keywords beside a
  `$ref` or an anyOf / oneOf are enforced too, as one more allOf part); on integers
  minimum / maximum / exclusiveMinimum / exclusiveMaximum; on strings minLength / maxLength, counted in characters
  (code points) of the decoded string, so `\n` or `é` is one, `format` `date` / `time` / `date-time` / `uuid` (with
  llama.cpp's grammars, so the same strings pass: `time` needs seconds and a zone, `14:30:00Z`), and `pattern`,
  matched while the string is written, so a string that could no longer match is never begun; strings are valid
  UTF-8). `pattern` takes literals and escapes, `.`, classes `[a-z]` / `[^...]`, `\d \w \s` and `\D \W \S`, groups
  `(...)` / `(?:...)` up to 64 deep, `|`, `? * + {m} {m,n} {m,}` (one an atom) and `^ $` at a top-level branch's
  start and end (`^a|b$`: starts with `a` or ends with `b`); as JSON Schema defines it, a branch without `^` / `$`
  may match anywhere in the string; at most 4,096 bytes. A keyword the answer could not be held to gets a 400 naming it
  and where it is in the schema, instead of being ignored: other formats, minimum / maximum on `number` (llama.cpp
  passes them over without a word), multipleOf, uniqueItems, patternProperties, not, if / then / else, dependent*
  and the rest; a pattern with lookarounds, backreferences, `\b` or `^` / `$` inside it; `pattern` or `format`
  together with `minLength` (put the length in the pattern), `pattern` with `format`. Annotations (`title`,
  `description`, `default`, `examples`, `$schema`, `$id`, `$comment`, `deprecated`, `readOnly`, `writeOnly`) are
  accepted. A tool's `parameters` schema is not refused, since harnesses send `format: uri` and the like: the
  keywords above are enforced in its arguments too, the others are named in one warning a request in the log);
  a JSON format together with `tools` gets a 400, unless `tool_choice` is `none` (until 2026-12-16 the tools were
  dropped without a word); `tool_choice` `none` / `auto` / `required` / a named function (the answer starts with a
  call).
- `POST /v1/chat/completions/input_tokens` accepts the same JSON body as Chat Completions. It returns
  `{"input_tokens": N}` for the loaded model's rendered prompt, including message history, tool declarations,
  template options and native image or audio positions. Clients can count prompts longer than the context window.
  Counting does not generate a reply, claim a conversation slot or update the prompt cache. A template error,
  a prompt that needs a speech transcript, or an OCR workflow without a single page that fits returns HTTP 400.
  Both this endpoint and POST /v1/messages/count_tokens look up the requested model in the current catalog
  without rescanning or switching models. With a custom `--alias`, the catalog ID for the same file and variant
  also works. A different model or a different variant of the same file (encoders, drafting or a catalog option)
  returns HTTP 409. An unknown name uses the loaded model. This includes a model downloaded after the catalog
  was built, until the server refreshes the catalog.
- Other API formats, on the same models and features (`tools/api_compat.h`):
  - OpenAI `POST /v1/completions` (a raw prompt, no chat template: code completion) and `POST /v1/responses`
    (Responses API: input items, function calls and their outputs, reasoning, streamed events).
  - Anthropic `POST /v1/messages` (system, image and tool_use / tool_result blocks, thinking, streamed events) and
    `POST /v1/messages/count_tokens`. `output_config.format` with a `json_schema` holds the answer to the schema as
    `response_format` does; together with tools it is refused.
  - Ollama `POST /api/chat`, `POST /api/generate` (NDJSON streams, `images`, `tools`, `think`, `format`, `options`),
    `GET /api/tags`, `POST /api/show`, `GET /api/ps`, `GET /api/version`: apps with an Ollama setting connect to
    `http://127.0.0.1:8090`.
  - OpenAI audio: `POST /v1/audio/transcriptions` and `/v1/audio/translations` (multipart upload) with
    `--whisper auto`: Qwen3-ASR 1.7B by default, `model=gemma4-e4b` or `model=whisper` (Whisper large-v3, words
    with times, translations; its encoder on the NPU with `--whisper-device npu`); Gemma 4 12B is refused; json,
    text, srt, vtt, verbose_json, streaming, and subtitle / Remotion formats. Without `--whisper`: a model with an
    audio encoder (Gemma 4 E4B). Saved transcripts: `/v1/transcripts`; live recording: `/v1/live`. Which model
    answers what: [docs/qwen3-asr.md](qwen3-asr.md#using-it); the endpoints in full:
    [docs/whisper-native.md](whisper-native.md#server-api).
- Model switching: a request whose `model` is another model of `--list-models` (its id, `org/repo` name or file)
  makes the server unload the current model and load that one (context auto, same options); `--no-swap` keeps the
  loaded model. While the new model loads (minutes the first time after an update, when its GPU kernels compile),
  requests that need a model wait, and the state answers at once: `GET /health` 503 with llama-server's `error`
  (`"Loading model"`, `unavailable_error`) and the state: `status` (`"loading"`; `"compiling"` while GPU kernels
  really compile, with `kernels_compiled` so far and the error's message `"Compiling kernels"`), the `model`, the
  `step`, its `percent` (-1 where a step has no measure) and `elapsed_s`. `GET /v1/models`, `/props` and
  `/v1/server/memory` answer 200 with the same state as `loading`; the list's entry being loaded has `"loading": true`
  and none is `loaded`. The web UI's page answers too, other GETs get the same 503. Until the running requests end, the
  old model's state stands.
- Thinking control: `chat_template_kwargs.enable_thinking`, `enable_thinking`, or `reasoning_effort`
  (`none`/`low`/`medium`/`high`); a reasoning budget (`thinking_token_budget`, `thinking_budget_tokens` or
  `reasoning_budget`, default `--think-budget`) closes the `<think>` block after that many tokens.
- Muse Glimmer's chat format (`src/chat_glimmer.h`, its GGUF template written out in C++, as Hugging Face renders it):
  - the model writes addressed messages: its reasoning to `self` (sent as `reasoning_content`), `commentary` and
    `user` (sent as content), and one tool call a message (sent as `tool_calls`);
  - `reasoning_effort` `low` / `medium` / `high` / `xhigh` is the template's reasoning strength (8 / 32 / 256 / 512;
    `xhigh` when none is given); thinking off opens the answer to the user, with no reasoning before it;
  - the system message holds today's date (`chat_template_kwargs.current_date` sets another), so a client's cached
    system prompt is processed again once a day;
  - tool calls are not forced or held to their schema yet (`tool_choice` `required` is taken as `auto`), and
    `tool_choice` `none` leaves the tools out of the prompt.
- Prefix reuse: consecutive requests that share a prefix (agent loops) only process the new tokens.
  `"cache_prompt": false` in a request (llama.cpp's option, e.g. for benchmarks) evaluates the whole prompt: no
  cached prefix, saved conversation or prefix file is used for it.
- Vision projector: `--mmproj FILE`, or found next to the model: in a Hugging Face snapshot folder, or a folder
  with that model alone, any `mmproj*.gguf`; in a folder of several models only one named after the model
  (`mmproj-<model name>-f16.gguf` for `<model name>-Q4_K_M.gguf`); the log says when it found others.
- Cancelling: when the client closes the connection (Pi: Esc), the server stops within a layer during prompt
  processing (27B: ~1 s) and before the next token during generation, so the next request starts right away. The
  prompt blocks that were complete stay processed. A reply the client drops after an abort or error costs nothing
  on the next request: the resume point sits at the start of the reply's turn header.
- System-prompt cache: the state after a client's system prompt (Pi: ~4K tokens; it contains the project folder
  and its `AGENTS.md`, so each project has its own) is saved to `%USERPROFILE%\.inferzero\zero\prefix\<model>` the first
  time it is processed, written in the background, and loaded when a request starts with it while the server holds
  something else: after a server start, a model switch or another project's conversation. Pi's are kept per project
  folder (read from the `<cwd>` section of its system prompt): each folder keeps its 2 latest versions, which other
  folders do not replace (27B: ~290 MB each); other clients' prompts: the 8 used last. All models together
  stay under `--prefix-cache-gb` (default 8; least recently used go first); `--no-prefix-cache` turns it off.
  Files: `<folder>-<folder hash>-<prompt hash>-<tokens>.arcp`.
- Prompt checkpoints (models with DeltaNet layers, Qwen4 among them, Inkling 2 and Muse Glimmer): such a model can
  resume a cached prompt only where its recurrent states (Glimmer: its sliding rings' window) were kept. Besides
  the system prompt's end and the turn starts, the server keeps them in host RAM at the chunk boundaries of a long
  prompt after the system prompt. A request that shares a long start with the last one (a classifier's conversation that changes at its end, a user message that
  grows) then reads only from the last checkpoint before it diverges. They use up to `ARC_PROMPT_CKPT_GB` of RAM
  (default 1, all slots together; 0 turns them off); past it, they thin out evenly. That RAM is planned at load: the
  automatic RAM tier for a MoE model's experts is that much smaller, and the budget is capped to the RAM left after
  the load less 2 GiB, as the load's line "prompt checkpoints: up to X GiB of host RAM" says. The request's log line
  says how many it holds.
  Muse Glimmer takes them where its prompt goes chunk by chunk (its W8 copies resident, the discrete cards); where
  its prompt goes layer by layer with weights decoded just in time (the iGPUs) it takes none, as no model does there:
  each piece would read every matrix again. Gemma 4 takes none: a rewind within its rings serves it, and its own
  rings are left as they are.
- Long prompts of a Mixture-of-Experts model (Qwen4, the 35B-A3B, Flash Next) go **layer by layer** when the GPU's
  expert cache has room for at most half of the experts, in segments of up to 8,192 tokens (16,384 on the 35B): the
  experts that are not on the GPU are read once a segment, not once a chunk. The same output bit for bit, and
  checkpoints at the same places. The load says the order and why in one line, `long prompts: ...`.
  - With several conversation slots (`--slots`), one chunk at a time as before: a segment would hold up the others.
  - A cancelled request loses the segment it stopped. The same prompt sent again then goes chunk by chunk until it is
    finished, so a client that times out and retries gets there.
  - `ARC_PROMPT_LAYERS=0` turns it off; `=1` turns it on at any cache share and with several slots. Gemma 4, Inkling 2,
    DeepSeek-V4.1 and `--split layer` always go chunk by chunk.
- The NPU next to the GPU (`--npu on|off|force`, default off): the Intel AI Boost NPU computes part of each prompt
  chunk's matrix products while the GPU computes the rest, through Level Zero alone (Qwen3.8 27B and Gemma 4 12B;
  generation unchanged). Where it pays off, how it is turned on and off, and the results:
  [docs/npu-experiment.md](npu-experiment.md).
- Several GPUs (`--gpus N`, inferzero): `--split tensor` (the default: every layer cut over the GPUs) or `--split
  layer` (each GPU a range of layers, also for unlike cards; without `--tensor-split` the shares follow each GPU's
  free memory, since 2026-12-10); `--tensor-split 3,1` gives the GPUs shares of your own ([multi-gpu.md](multi-gpu.md)).
- Copy drafting (`--copy-draft`): drafts copied from an earlier place in the context where the last tokens appear,
  for edits of code or text already in the conversation ([options.md](options.md#copy-drafting---copy-draft)).
- The log: `--log-dir D` puts the log file in D (default `~/.inferzero/logs`, [logging.md](logging.md)); runz has
  `--clear-hang` (deletes the GPU hang marker, [gpu-failsafe.md](gpu-failsafe.md)) and `--must-fit` (exit code 6 when
  the model and the context do not fit the GPU share).
- Conversation slots (`--slots N`, inferzero): the server holds N conversations, each with its own KV cache and
  states; requests in different slots take turns step by step (by GPU time), so two clients answer at the same
  time. When several are generating, their next tokens and drafts run in one engine pass (Qwen dense and MoE, Gemma
  4, and Flash Next without a drafter; logits bit-identical to each slot alone; `ARC_NO_BATCH=1`: turns only). Each
  slot gets the context that fits N of them (streamed MoE models: 128K in all, at least 32K per slot). A step that
  fails ends its requests and starts their conversations over. Use and speeds:
  [USAGE.md, section 3](../USAGE.md#3-managing-the-server).
- Session cache: when a request belongs to another conversation (a new Pi session, or switching back to an older
  one), the server saves the conversation it holds to disk (KV cache, DeltaNet states; `%USERPROFILE%\.inferzero\zero\sessions`)
  and loads a saved one that matches the request, instead of processing its whole prompt again. New conversations
  resume after the system prompt they share (Qwen: a recurrent-state snapshot there, kept in host memory). Saving
  and loading take about a second; outputs are identical to never switching. `--session-cache-gb N` (the server's default 0 = off; zero-server / zero-pi and the launcher start it with 8 GB,
  `zero-pi --session-cache 0` = off). The size holds for all models together: when a save goes over it, other models'
  saved conversations go first (oldest first), then this model's least recently used ones; `zero-server clear-cache` deletes them all. `zero-server stop` /
  `restart` and a model switch save the conversation the server holds first (`POST /sessions/save`), so it is
  loaded afterwards instead of processed again; only a server that is killed loses it.
- Qwen turn snapshot (inferzero): the Qwen templates drop the reasoning of earlier turns as soon as the user
  writes again, so the server also snapshots the start of the last assistant turn and a new message only processes
  that turn again, not the whole conversation. `--preserve-thinking` (Qwen3.6; Qwen3.8 always does) keeps earlier
  reasoning in the prompt instead: nothing is processed again, the context fills faster.
- `--mtp`: speculative decoding. Qwen3.5/3.6/3.8: the model's own MTP (multi-token prediction) block in the GGUF
  (`nextn` tensors). Gemma 4: the assistant drafter `mtp-*.gguf` next to the model (found automatically), which
  reads the main model's KV cache. The drafts are verified in one main-model pass and the next token is still
  sampled from the model's distribution, so the output is unchanged (checked: identical answers at every draft
  count). `--mtp-drafts N`: inferzero 1–7 (default 7 for the 27B, 3 for it on the B-series cards, 7 whenever
  DFlash2 drafts, 5 for the 35B, 3 for the 4B and Flash Next, 2 for the 9B; Gemma 4's drafters always draft 3).
  `--mtp-min-p P` (as runz's): a further draft only while the MTP block gives the last one at least this probability
  (default 0.5; lower drafts more, higher fewer). The output is the same at any value.
  `--mtp-model FILE` (implies `--mtp`): an MTP head in a file of its own, such as Flash Next's
  `mtp-Qwen3.8-Flash-Next-Q4_0.gguf` or `-Q8_0.gguf`; without it the server takes an `mtp-*.gguf` next to the model.
  A dense Qwen3.5 / 3.8 fine-tune shipped without an MTP block can borrow its base model's: `--mtp-model` with the
  base model's `.gguf` (since 2026-11-21). The block is taken only when it matches the model, and otherwise refused
  with a message.
  After a model switch, a head that does not belong to the loaded model is skipped with a line in the log.
  Drafting only while it is faster (since 2026-12-10): per slot, the server times its drafted steps and, now and
  then, a few plain ones, as milliseconds per token produced. When drafting costs more than plain decoding plus
  5 %, over at least 24 drafted steps, that slot decodes without drafts for 32 steps (256 after a loss of more than
  15 %), then tries drafting again; each try that loses again doubles the wait (up to 4,096 steps). A new
  conversation in the slot drafts again, also with one slot (since 2026-12-12). The first 8 drafted steps after a
  load are not counted, nor the one or two slowest of the last 24 where they took over twice the median: a
  kernel's first use cannot turn drafting off. The
  log says when drafting goes off or on again, and each request's line how many steps ran without drafts. Which
  steps draft is all that changes: drafts are verified as before, so the answers are the same. `ARC_MTP_AUTO=0`
  drafts at every step, as before.
- `--dflash DIR` (inferzero: `serverz`, `runz`): speculative decoding with a DFlash2 block drafter, `DIR` being
  the folder with its `config.json` and `model.safetensors` (the snapshot folder of `hf download
  z-lab/Qwen3.8-27B-DFlash2` for the 27B, `hf download incoai/Qwen3.6-35B-A3B-DFlash2` for the 35B), or a drafter's
  `.gguf` file (Muse Glimmer: `dflash-Muse-Glimmer-1.5-30B-Q8_0.gguf` from unsloth's Muse-Glimmer-1.5-30B-GGUF). It drafts a
  block of 7 tokens per pass from the main model's hidden states. The model's MTP block stays loaded and each step
  picks the drafter: DFlash2 while its drafts are accepted, else MTP. Greedy answers are identical to plain decoding.
  A model with a DFlash2 drafter is also listed with one drafter only: `<id>-nodf` drafts with the MTP block only,
  `<id>-df` with DFlash2 only (the MTP block is not loaded); `--draft auto|mtp|dflash` (server, `runz`) does the
  same, default `auto` = both. Which variant for which text: [USAGE.md, section 3](../USAGE.md#3-managing-the-server);
  speeds of each variant: [docs/before-after.md](before-after.md#where-it-stands).
- `--dspark FILE` (Inkling 2): speculative decoding with its DSpark drafter (unsloth's
  `dspark-Inkling-2-Mini-Q8_0.gguf`), for greedy requests (temperature 0). The server does not look for it;
  `zero-server` and both launchers pass the one they find next to the model or in its Hugging Face repository
  ([USAGE.md](../USAGE.md)).
- Images (`image_url` content parts, data URLs) and audio (`input_audio`, `/v1/audio/transcriptions`) when the
  model's `mmproj-*.gguf` is next to it (or given with `--mmproj`): images on Gemma 4 12B / E4B / 26B, Qwen3.5 4B /
  9B, Qwen3.8 27B and Qwen3.6 35B, audio on Gemma 4 12B / E4B; the encoders run on the GPU.
- Constrained tool calls (Gemma 4 and Qwen): while the model writes a tool call, only tokens that keep the call
  valid for the tool's JSON schema are allowed (required arguments such as `path` cannot be left out, only known
  keys); the content stays the model's choice. `ARC_TOOL_CONSTRAINT=0` turns it off; `ARC_LOG_TOOLCALLS=file.jsonl`
  logs the raw text of every tool call.
- During a prompt, streaming responses carry `: prefill N/M` progress comments (also shown in the web UI): one at once,
  with the part taken from the cache as N, then as the GPU finishes layers, at most ~7 a second (a split model: after
  each piece of the prompt).
- Qwen3.8 Flash Next (inferzero only): pass the first part (`...-IQ3_S-00001-of-00002.gguf`) with `-m`; part 2
  must sit next to it (or use the packaged single file); context up to 262,144 with `--ctx`. The precise mode is
  the default since 2026-11-22 (KL under 0.015); `--fast` (or `ARC_FN_PRECISE=0`) is the opt-in fast mode, prompts
  ~1.7x as fast and less exact on markdown and code (KL up to ~0.05). Its MTP head comes as a file of its own
  (`--mtp-model`, above). Its speed and KL: the tables above and "Supported models"; running it:
  [USAGE.md, section 3](../USAGE.md#3-managing-the-server); where its time goes and what was tried: QUEUE F21.13 /
  F21.15.

## Using Pi

`zero-pi` (step 9, or `setup.cmd`) starts the server in the background if it is not running, then Pi; the server
stays loaded between Pi sessions. Choosing the model, the context, the reasoning levels, what each new or resumed
session processes, Esc and compaction: [USAGE.md, section 2](../USAGE.md#2-using-pi) and
[section 5](../USAGE.md#5-context-size-and-when-a-conversation-gets-long).

Manual configuration, if you prefer: add a provider to `~/.pi/agent/models.json`:

```json
{
  "providers": {
    "inferzero": {
      "baseUrl": "http://127.0.0.1:8090/v1",
      "api": "openai-completions",
      "apiKey": "inferzero",
      "models": [
        { "id": "qwen3.8-27b", "reasoning": true, "input": ["text"], "contextWindow": 86016, "maxTokens": 86016,
          "cost": { "input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0 },
          "compat": { "thinkingFormat": "qwen", "supportsReasoningEffort": true,
                      "thinkingTokenBudgetField": "thinking_token_budget", "maxTokensField": "max_tokens" } }
      ]
    }
  }
}
```

then `pi --model inferzero/qwen3.8-27b --thinking low` (Pi sends the reasoning effort and budget; without an
effort the Qwen3.8 template thinks at `xhigh`, which can take very long on a laptop).

## CLI

`bin\runz.exe` runs the engine without the server; `--bench-pp` also prints the time of each generation step.

```powershell
.\bin\runz.exe model.gguf --bench-pp 2048 --n 64                       # prompt-processing and generation speed
.\bin\runz.exe model.gguf --bench-pp 4096 --n 64 --text-file zero\kernels\decode.cl   # the same on a real text
.\bin\runz.exe model.gguf --tokens-file ids.txt --n 64 --show --prof   # time to first token + kernel profile
.\bin\runz.exe model.gguf --text-file prompt.txt --n 128 --prof-gen    # generation speed + per-kernel profile
.\bin\runz.exe model.gguf --perplexity corpus.txt --ppl-chunks 40      # perplexity (llama-perplexity method)
.\bin\runz.exe model.gguf --tokens-file ids.txt --kl-ref ref.bin       # KL vs an f32 reference (tools\ref_forward)
.\bin\runz.exe model.gguf --tokens-file ids.txt --kl-ref ref.bin --kl-decode   # the same, token by token
```

`--bench-pp` alone feeds made-up tokens, which a mixture-of-experts model sends to few of its experts. Settings of its
expert cache are measured on a text: any file with at least N tokens, the first N are used. `zero\kernels\decode.cl`
comes with every package and has over 16K. The first run fills the expert cache, the next ones repeat the same text.
To compare two versions, give both the same copy of the file: it changes with the kernels.

`--mtp` turns on speculative decoding, `--ctx N` sets the context; with `ARC_PROF_LAYERS=8` the profile is split
into groups of 8 layers.

Several GPUs and GPU tuning:

```powershell
.\bin\runz.exe model.gguf --bench-pp 512 --n 64 --gpus 2     # a model split over 2 GPUs (2, 3, 4, ...)
.\bin\serverz.exe -m model.gguf --gpus 4 --slots 4           # the server on a split model
.\bin\mgpu_probe.exe                                         # the GPUs, and what moving data between them costs
.\bin\event_probe.exe                                        # whether GPUs can sync without the CPU in the middle
.\bench\gpu_sweep.ps1 -Model model.gguf                      # every setting, tile and drafting mode swept on this GPU
```

### Standard-v1 protocol benchmark (optional)

`bench\standard_v1_inferzero.py` runs the frozen 22-request Strata standard-v1 suite (1 warmup, 9 performance,
12 sanity) against a running server through the OpenAI-compatible HTTP API and writes a `strata-standard-benchmark`
schema v1 folder (`outputs.jsonl`, `results.json`, `engine.log`, `provenance\`). The fixtures are not vendored:
point `--fixtures` at Strata's `terminal\bench\prompts\standard-v1` bundle (or set
`INFERZERO_STANDARD_V1_FIXTURES`); by default a sibling `Strata-main` / `strata` checkout next to this repository
is looked for. `bench\standard_v1_quick.py` runs only the warmup and one short / 4k / 16k probe (~75 s) for tuning.
Both need Python 3 only (standard library) and are not part of `serverz.exe` / `runz.exe`.

```powershell
python bench\standard_v1_inferzero.py --out out\standard-v1 --variant fast-mtp `
  --engine-version "inferzero 2026.12.21.02-0894f857" --chat-template <chat_template.jinja>
python bench\standard_v1_quick.py --out out\quick.json
```

`--bench-pp` on `runz` measures the bare engine; the standard-v1 script measures the HTTP server path (sampling
payload, chat template, SSE timings) plus the 12 sanity/quality checks, so results can be compared with a Strata
`strata-standard-benchmark` report. A `--fast --mtp` launch and its `ARC_*` environment are passed through the
server, not the script.

What to run on a discrete Arc card (B580 / B570 / Pro B50 / B60 / B65 / B70, A770 / A750 / A580 / A380, a Data
Center GPU Max): [docs/xe2-tuning.md](xe2-tuning.md).

`--gpus N` (runz and serverz) splits the model over N GPUs (Qwen3.5 / 3.6 / 3.8 dense, the 35B-A3B, Flash Next,
Qwen4 and DeepSeek-V4.1; not Inkling 2), and each reads 1/N of the weights per token:
- the heads and FFN columns are divided, and the MoE models' experts too;
- `--slots` gives batched decoding over the split.

Not yet on a split model: DFlash2, and the prompt and session caches on disk. MTP drafting works on both splits (by
tensors since 2026-12-10, by layers since 2026-12-16) and images too (2026-12-15). A model that cannot be
split loads on one GPU. A GPU that hangs makes `/health` answer 503 with `"status": "error"` until a restart, also
while a model loads (its 503 says `"loading"` or `"compiling"`). Details and failsafes:
[docs/multi-gpu.md](multi-gpu.md). `ARC_TP_SIM=1` runs the split on one GPU (a correctness test).
