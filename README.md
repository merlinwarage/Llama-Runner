<div align="center">

# ⚡ llama-server runner

**A fast, keyboard-friendly desktop launcher for [`llama-server`](https://github.com/ggml-org/llama.cpp/tree/master/tools/server).**
Pick a model, tweak its flags, hit **F5**. Every model lives as a section in a single `models.ini`.

![Platform](https://img.shields.io/badge/platform-Windows-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-Tkinter-informational)
![Dependencies](https://img.shields.io/badge/runtime%20deps-none-brightgreen)

<img src="docs/console.png" alt="Console" width="49%"><img src="docs/config.png" alt="Config" width="49%"><img src="docs/advanced.png" alt="Advanced" width="49%">
<img src="docs/settings.png" alt="Settings" width="49%"><img src="docs/benchmark.png" alt="Benchmark" width="49%"><img src="docs/bench-settings.png" alt="Benchmark Settings" width="49%">
<img src="docs/info.png" alt="Info" width="49%"> <img src="docs/workflow.png" alt="Workflow" width="49%">

</div>

---

## Why

Juggling a pile of `.bat` files for every model and every flag combination gets old quickly. This app replaces them with:

- one **`models.ini`** holding all your model presets,
- a **config editor** so you never hand-edit flags again,
- a **live console** with start / stop / restart on a single key.

It is a single small Tkinter app with no third-party runtime dependencies.

## Features

|                               |                                                                                                                                                                                                                                                                                                                                              |
| ----------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Models from `models.ini`**  | Each `[section]` is a model. `[*]` holds defaults every model inherits. Same format as llama-server's router-mode presets (keys are flags without the leading dashes).                                                                                                                                                                       |
| **Built-in config editor**    | Form fields for the common flags (context, GPU layers, `n-cpu-moe`, threads, batch/ubatch, flash-attn, K/V cache types, parallel, host, port, mmproj, jinja, mlock, …) plus a free-text box for everything else.                                                                                                                             |
| **Live command preview**      | See the exact command line, with global defaults merged in, before you start. Inherited values are hinted (`↳ global: 32768`, `↳ model file: 0.95`, `↳ llama.cpp: 40`).                                                                                                                                                                                                               |
| **One-key control**           | `F5` start / restart, `Shift+F5` stop, `F6` open WebUI.                                                                                                                                                                                                                                                                                      |
| **One or many models**        | With `models-max = 1` in `[*]`, starting a model stops the running one first (handy on a single GPU). Any other value lets several servers run side by side on consecutive ports and turns the Console into an **agent graph**. See [Agent workflows](#agent-workflows).                                                                     |
| **Auto-open WebUI**           | Optional. Opens the browser when the server is ready (detected from the log line or a `/health` check, whichever comes first).                                                                                                                                                                                                               |
| **MCP support**               | Global `--mcp-servers-config` path and "Use MCP" switch, with a per-model override (`default` / `on` / `off`).                                                                                                                                                                                                                               |
| **llama.cpp auto-update**     | On first run (if no `.llama_cpp-version` file exists), the bundled `update-llama-server.ps1` runs in a background console to fetch the latest CUDA-matched Windows release from GitHub. A **Update llama-server** button in Settings runs it on demand.                                                                                      |
| **Speed readout**             | Prompt-processing and generation tokens/s parsed from the server log and shown in the header.                                                                                                                                                                                                                                                |
| **Benchmark menu**            | `llama-bench` runner for the selected model: tick tests (baseline, batch, KV cache, threads, MoE, context depth, custom), pick values, compare the results in a chart or table. Markdown reports included.                                                                                                                                                                                                                          |
| **Safe editing**              | Comments and layout in `models.ini` are preserved; a `models.ini.bak` is written on every save; edits made in an external editor are picked up when the window regains focus.                                                                                                                                                                |
| **Model info (Hugging Face)** | Right-click a model → **Model info…**, or use the **⌕ HF** button next to the title (it has a search box). Searches the Hugging Face API, shows the 10 most downloaded matches as expandable rows with all details and a link to the model page. Shown only while `huggingface.co` is reachable. See [Model info](#model-info-hugging-face). |
| **Quality of life**           | Model filter with arrow-key switching, context menu, duplicate / rename / delete, "New from GGUF…" file picker, log copy/save, dark theme with dark title bar.                                                                                                                                                                               |

## Quick start

### Option A: download the release

Grab the latest `LlamaRunner-*-win64.zip` from the [**Releases**](../../releases) page, unzip it, and run `LlamaRunner.exe`.

### Option B: run from source

```bat
git clone https://github.com/merlinwarage/Llama-Runner.git
cd Llama-Runner
run-dev.bat
```

Needs **Windows** and **Python 3.10+** with Tkinter. There is nothing to `pip install` to run it.

### Option C: build your own `.exe`

See [Building from source](#building-from-source).

### First run

1. Open the **Settings** tab and set the path to your `llama-server.exe`. [https://github.com/ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) (or use the bundled latest version)
2. Point **Models config** at your `models.ini` (or use the bundled example).
3. Select a model in the sidebar and press **F5**.

> No models yet? Click **＋ New from GGUF…**, pick a `.gguf` file, and a section is created for you.

## llama.cpp auto-update

The app bundles a PowerShell script (`update-llama-server.ps1`) that fetches the latest `llama.cpp` Windows CUDA release from GitHub and extracts it next to the exe.

- **Automatic**: On first run, if the version marker file (`.llama_cpp-version`) is missing, the script runs in a background console window.
- **Manual**: Open **Settings** → **Update llama-server** button to run it anytime.
- The script detects your CUDA version, downloads the matching `llama-*-bin-win-cuda-<ver>-x64.zip` (and the `cudart` runtime), and writes a version file so it skips re-downloads on subsequent starts.
- Requires internet access and allows GitHub API calls (rate limited to 50 req/h without a token; set `GITHUB_TOKEN` env var for higher limits).

The downloaded `llama-server.exe`, `llama.dll`, and CUDA runtime binaries end up in the llama-server folder beside of the exe, so the app finds them automatically.

## Llama-Runner self-update

A few seconds after start the app asks GitHub for the latest Llama-Runner release (turn this off in **Settings**: *Check GitHub for a new Llama-Runner release when the app starts*). If it is newer than the running version, a **⬆ vX.Y.Z** badge appears next to the app title and **Settings** shows **⬆ Update to vX.Y.Z**. **⬆ Check for app updates** checks on demand.

Updating downloads the release `.zip`, checks its size and SHA-256, and swaps the files in place. Then it offers to restart, with the same questions as closing the app (running servers, unsaved changes).

- Kept: the whole `config/` folder is left alone (`models.ini`, `settings.ini`, workflows, examples), as are downloaded llama.cpp binaries and your own files in `llama-server/`.
- Replaced: `LlamaRunner.exe`, `runtime/`, the docs, `update-llama-server.ps1` and the bundled chat templates (edits to a bundled template are overwritten).
- If any file cannot be replaced (no write access, file locked), everything is rolled back and nothing changes. In a protected folder such as `Program Files`, run the app as administrator once, or update by hand.
- Old files are renamed to `*.llr-old` while the app runs and deleted on the next start.
- Run from source: the app only reports the new release and offers the release page; update with `git pull`.

## LlamaC chat client

While a server runs, the header shows **💬 LlamaC** next to **🌐 WebUI**. It starts [LlamaC](https://github.com/merlinwarage/LlamaC), a native Windows chat client, from the folder of `LlamaRunner.exe`. If `llamac.exe` is not there yet, the latest release is downloaded first (size and SHA-256 checked) and unpacked into that folder. Files of Llama-Runner are not overwritten: LlamaC's file of the same name is saved with `_LLAMAC` added (`README_LLAMAC.md`). Its chats and settings are in `data/`, and an existing `data/` is kept. LlamaC updates itself afterwards.

**WebUI** is shown while the selected model's server runs, **LlamaC** while any server runs.

## Building from source

### Requirements

| Requirement          | Details                                                                                                                                                                                                                                                                                       |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **OS**               | Windows 10 / 11, 64-bit (the app uses `taskkill` and Windows-specific APIs; builds on other OSes are not supported).                                                                                                                                                                          |
| **Python**           | 3.10 or newer, 64-bit, from [python.org](https://www.python.org/downloads/windows/), installed with the **py launcher** and **tcl/tk and IDLE** options enabled (Tkinter ships with these). The Microsoft Store build can run from source, but building the exe needs the python.org install. |
| **C compiler**       | Visual Studio 2019/2022 or Build Tools with the **Desktop development with C++** workload. `build.bat` finds it automatically (via `vswhere`); no Developer prompt needed.                                                                                                                    |
| **Runtime packages** | **None.** The app only uses the Python standard library (`tkinter`, `configparser`, `subprocess`, `threading`, `urllib`, …). The build needs no pip packages either.                                                                                                                          |

The bundler embeds the Python you build with, so that install needs its `include\` and `libs\` folders (a python.org install has them).

Check your setup (in `cmd`). There is no PyInstaller or other pip package to install:

```bat
py --version
py -c "import tkinter; print('tk', tkinter.TkVersion)"
py -c "import sys, os; print('headers+libs', os.path.isfile(sys.base_prefix + '/include/Python.h') and os.path.isdir(sys.base_prefix + '/libs'))"
"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property displayName
```

The last two lines should print `headers+libs True` and the name of your Visual Studio / Build Tools install. If the last line prints nothing, the C++ workload is missing.

### Build

```bat
git clone https://github.com/merlinwarage/Llama-Runner.git
cd Llama-Runner
build.bat
```

`build.bat` cleans old output and runs `py packer\pack.py --onedir --out dist\LlamaRunner.exe`, which:

1. finds the stdlib modules the app reaches (`modulefinder`, whole packages) and compiles them with the app into `lib.zip`,
2. adds `python3X.dll`, the extension modules in use plus the DLLs they import, and the Tcl/Tk library,
3. writes it all to `dist\runtime\` and compiles the launcher `packer\stub.c` with MSVC, together with the icon, version info and manifest. The launcher loads Python from `runtime\`.

The result is `dist\LlamaRunner.exe` (about 250 KB) plus `dist\runtime\` (about 30 MB). `config\` and `llama-server\` are copied next to it.

Without `--onedir`, the packer makes one self-extracting exe instead (about 10 MB, LZMS-compressed, unpacked once to `%LOCALAPPDATA%\LlamaRunner\runtime\<build id>\`). Antivirus ML heuristics flag that variant much more often. Local state (`config\runtime\`, `config\workflows.json`) is not copied.

If the app ever imports a stdlib module only by name (`importlib.import_module("x")`), add it to `FORCE` in `packer\pack.py`.

### Run without building

```bat
run-dev.bat
```

## `models.ini`

One section per model. Keys are `llama-server` flags **without the leading dashes**. `[*]` holds defaults; a model's own keys override them.

```ini
; Defaults inherited by every model
[*]
threads = 8
n-gpu-layers = 99
flash-attn = on
cache-type-k = q8_0
cache-type-v = q8_0
batch-size = 2048
ubatch-size = 512
ctx-size = 32768
jinja = true

[Qwen3-0.6B-Q8_0]
model = C:/models/Qwen3-0.6B-Q8_0.gguf

[Qwen3-30B-A3B]
model = C:/models/Qwen3-30B-A3B-Q4_K_M.gguf
n-cpu-moe = 28
ctx-size = 65536
```

Think twice before you put sampling values (`temp`, `top-k`, `top-p`, `min-p`) into `[*]`: they override what the author of each model recommends. Many GGUF files contain recommended values, and `llama-server` uses them when nothing else is set. The `models.ini` that comes with the app therefore leaves them out. It also has no `ctx-size`: `llama-server` then uses the largest context that fits in the VRAM, and at least `fit-ctx`. **Without a GPU** it uses the full length of the model, which can need a lot of RAM, so set `ctx-size` there or use Auto-configure.

## Auto-configure

**Config tab → ⚙ Auto-configure…** checks the PC and the selected model, then suggests load settings.

- **What it checks**: GPUs (as your `llama-server` build sees them) and the VRAM that is really free, including what other programs use, RAM, physical/performance cores, the type of drive the model is on, and the model's real memory layout. The layout comes from `llama-fit-params`, which ships with newer llama.cpp builds and must be in the same folder as the `llama-server` used for that model.
- **Any model**: there is no built-in model list. A new architecture works as soon as your llama.cpp build supports it.
- **What do you use this model for?** The answer decides how the VRAM is shared out:
  - *A bit of everything*: up to 64k context.
  - *Chat*: up to 32k, larger micro-batch if it fits.
  - *Coding & agents*: up to 128k (64k with the MoE cache), larger micro-batch if it fits, because agents send long prompts.
  - *Long documents*: as much context as fits, up to the model's own limit.
  - *Images*: up to 32k, and the vision projector stays on the GPU unless it is too big for it. Only shown for models with an `mmproj`.

  A larger context that you set for the model yourself is kept when it fits, except for *Chat*.
- **Models larger than the VRAM**: dense models get a moderate context and leave the layer placement to `fit`. MoE models use llama.cpp's MoE cache (`moe-cache-fit`): the experts stay in RAM and the busiest ones are cached in VRAM.
- **MTP**: models that contain their own draft layers get speculative decoding (`spec-type = draft-mtp`).
- **DFlash / DFlash2**: draft models on your PC are found and the largest one that fits in VRAM together with the model and enough context is suggested. The file name must contain `dflash` (or `dflash2`) and the name of the model, for example `Qwen3-8B-DFlash-Q8_0.gguf`. The file can be in the folder of the model, or in a neighbouring one (`publisher\model\` layout) if the whole model name matches. The file header decides the type and whether the draft fits the model. For *Chat* a draft may cost some context (not below 16k), for the other uses it may not. A draft anywhere else works too: set `spec-draft-model` yourself. The VRAM of the draft is an estimate, because `llama-fit-params` cannot measure it.
- **Your llama-server build decides**: options that a build does not know are not suggested for it.
- **What it sets**: context, KV cache type, micro-batch, threads, projector offload, load mode, MoE cache, and MTP or DFlash. Manual placement (`cpu-moe`, `override-tensor`, ...) is only removed when everything fits in VRAM.
- **Sampling values** (temperature, top-k, ...) come only from the model file, if its author put recommended values there. They are suggested when your settings differ from them. If you set your own value for this model, the suggestion is not ticked. Without recommended values nothing is suggested.
- **Nothing is saved automatically**: every suggestion shows the old value and the reason, and can be unticked. **Fill in settings** only fills in the form; `Ctrl+S` saves it, **Revert** undoes it.
- **Save as copy** writes the ticked settings to a new model entry (`<name>-auto`) right away and leaves the original as it is, so you can compare both.

Stop running servers first: their VRAM counts as used.

**⏱ Test speed…** (optional) measures instead of calculating. It starts the real `llama-server` with your settings and the suggested ones, compares the drafters the model can use (none, MTP, up to three DFlash files), then changes one setting at a time (MoE cache CPU share, draft length, micro-batch, CPU threads) and keeps a change only if it is at least 5% faster and leaves some VRAM free. A DFlash draft that loses is tried again with draft length 2, because small drafts often pay off only when they guess a few tokens. If no draft fits next to the model, only the smallest is tried, if possible with a smaller KV cache type or less context so that it fits. Variants are ranked by the time for one typical answer (2000 prompt tokens, 400 generated). Large models take several minutes, because every run loads the model again. **Stop** ends the test and its server at once.

## AI review

**Config tab → ✨ AI review…** asks a model that is running in the app to review the settings of the selected model (another one, or itself). Unlike Auto-configure it can use your notes: it reads the comment above the section, what you type into the dialog, the hardware facts and the sampling values recommended in the model file.

- **Local**: the request goes only to the `llama-server` started by the app. API keys, tokens and folder paths are not sent.
- **Checked**: the model can only use a fixed list of settings. Values are validated, options your `llama-server` build does not know are dropped, and changes that need more memory are measured with `llama-fit-params`. Changes that do not fit in VRAM, and settings that only affect speed, are not ticked: a model cannot measure speed.
- **⏱ Test speed…** measures the suggestions with the real `llama-server`, one after the other (settings that belong together are tested together), and ticks only what helped. It needs the VRAM, so it asks to stop the running model first.
- **Nothing is saved automatically**: same preview as Auto-configure. **Save as copy** creates `<name>-ai`.
- It is an opinion and can be wrong. Larger models (about 20B and up) give better reviews; small ones may fail to answer in the required format. Thinking models can take a few minutes.

## MCP

Set once in **Settings**:

- **MCP config path**, passed as `--mcp-servers-config <path>`. A relative path is tried against the app folder first, then the `llama-server.exe` folder.
- **Use MCP by default**, the global switch.

Then override per model in its **Config** tab (`default` / `on` / `off`). The choice is stored as `mcp = on|off` in that model's section, or in `[*]` to apply to all models. If MCP is enabled but the file cannot be found, the server is not started and the console says which paths were checked.

## Agent workflows

Turn on **Agentic mode** in **Settings** to enable this. The switch sets `models-max` in the `[*]` section of `models.ini`: on = `0`, off = `1`. Editing the value by hand works too, and the switch follows it.

`models-max` in `[*]` decides how many servers may run at once:

| `models-max` | Behaviour                                                              |
| ------------ | ---------------------------------------------------------------------- |
| `1`          | Classic: one server at a time, starting another stops the running one. |
| `N` (> 1)    | Up to N servers side by side.                                          |
| `0` / unset  | Unlimited.                                                             |

With more than one allowed, servers get the `[*]` port first (`9931` if none is set), then the next free ports (`9932`, `9933`, …). A per-model `port` is ignored in this mode. With `--port` in **Extra args** counting starts there instead.

The **Console** tab then shows **Log** and **Agent graph** tabs:

- **＋ Add agent** places a model from `models.ini` as a node with its own name, role and system prompt. The same model can be added several times: those nodes share one `llama-server` (each request carries its own system prompt) unless **Dedicated instance** is ticked, which starts a separate process on its own port.
- Drag from a node's right **●** connector onto another node to connect them. A node can have several connections, and agents can call further agents (nesting stops at depth 4). Click a connection to choose how it is used:

    | Mode       | What happens                                                                                                                                                                                                                                                                                  |
    | ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
    | **Tool**   | Default. A gets an `ask_<B>` tool and decides itself when to call it. Needs a model that calls tools reliably.                                                                                                                                                                                |
    | **Pipe**   | A's finished result always goes to B, and B's output is what A's caller receives. Good for fixed chains (draft → translate → summarize).                                                                                                                                                      |
    | **Review** | B always checks A's result. Unless B's first line contains the approve word (default `APPROVED`), B's notes go back to A in the same conversation and A revises, up to _max rounds_ (default 3). A's caller receives the final result, with B's last notes attached if it was never approved. |

    Pipe and Review are run by the hub after the agent answers, so they work even with small models that rarely call tools. Several automatic connections from one node run in the order they were created. They apply when the hub runs a node as an agent, not to the node you are chatting with directly. Example: Boss → Coder as Tool, Coder → Tester as Review.

- **★ Main** is the node you chat with: **Chat (main)** opens its WebUI. Its server is started with an extra stdio MCP server called `agents` (LlamaRunner itself, `--mcp-bridge`) that exposes one `ask_<agent>` tool per connection. Calls run through a hub inside LlamaRunner (listens on the `[*]` host, random port, token-protected) and show up live in the graph and the activity strip.
- Agents do not see your chat. Every delegation is a fresh conversation: the node's system prompt plus the task text.
- **Start all** loads the workflow's servers one after another, main first, so each sees the VRAM left by the previous one.
- Workflows are saved in `config/workflows.json`. Generated MCP configs go to `config/runtime/`.

Requirements and caveats: delegation relies on tool calling, so use models with tool support and `jinja = true`. The `agents` MCP server uses llama-server's experimental `--mcp-servers-config` support. Restart the main server after changing its outgoing connections or switching the main node.

### Example workflows

Two ready-made workflows ship in `config/workflows.example.json`. They are loaded on first run (when there is no `config/workflows.json` yet), and you can add them again at any time with the workflow **＋** button → **Example: …**. Every node starts on one model, so all agents share a single server. The model is your last-used model, or the first one in `models.ini`. You can then give individual nodes a stronger model.

| Workflow            | Nodes (★ = main)                                       | Connections                                                                                                |
| ------------------- | ------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------- |
| **Coding team**     | ★ Lead, Coder, Debugger, Reviewer                      | Lead → Coder and Lead → Debugger as Tool; Coder → Reviewer and Debugger → Reviewer as Review (3 rounds)    |
| **Daily assistant** | ★ Assistant, Writer, Editor, Analyst, Checker, Planner | Assistant → Writer / Analyst / Planner as Tool; Writer → Editor and Analyst → Checker as Review (2 rounds) |

- **Coding team:** the Lead clarifies the request, writes a precise task and sends it to the Coder (new code) or the Debugger (errors). Their code is reviewed automatically for completeness, bugs, edge cases and security problems before the Lead gets it.
- **Daily assistant:** the Assistant handles small things itself and sends emails and documents to the Writer, summaries, comparisons and calculations to the Analyst, and plans and checklists to the Planner. The Editor and Checker reject invented facts and unsupported claims.

The main node's system prompt applies to your own chat only if you set it in your chat client (WebUI **Settings → System message**, or the external client). Copy it from the node's inspector.

### Using the agents from other chat clients

Any MCP client can take a node's place. It then gets that node's `ask_<agent>` tools, one per outgoing connection. Right-click a node (or use the **⎘ MCP** buttons in its inspector) and copy a ready-to-paste config:

- **Copy MCP config (stdio)** is for clients that start a command (Claude Desktop, Cursor, LM Studio, VS Code). It runs `LlamaRunner.exe --mcp-bridge <hub url> <workflow> <node>`, with the token in `LLR_HUB_TOKEN`.
- **Copy MCP config (HTTP)** is for clients that connect by URL. It uses Streamable HTTP at `http://<[*] host>:<hub_port>/mcp/<workflow>/<node id>` with an `Authorization: Bearer <token>` header. Responses are plain JSON (no SSE), and CORS is allowed, so browser clients work too.

The copied entry uses the `mcpServers` layout. Some clients name the keys differently (for example VS Code uses `servers`), so adjust the outer key if needed.

**Long-running tasks.** Many clients stop a tool call after about 60 seconds, and a coding task with review rounds takes longer. An agent call from an outside client therefore waits at most the **Agent tool wait** from Settings (default 50 s). If the work isn't done by then, it answers "still working, job_id N" while the agents keep going. The model then calls the extra `check_agent_job` tool with that id, which waits again and returns the result when it's ready. Keep the setting below your client's tool timeout. A single HTTP client can override it with `?wait=<seconds>` on its URL. llama-server's own built-in bridge waits up to about 29 minutes, so no job checks are needed there.

Copied configs keep working across restarts. The hub always uses the **Agent hub port** from Settings (default `9930`), and the token is kept in `config/runtime/hub_token` (git-ignored). To revoke every copied config, delete that file and re-copy. If the port is taken, the hub falls back to a random port and shows a warning. Copied configs will not match until the port is free again. While `models-max` is not `1`, the hub runs whenever LlamaRunner is open, so a client works even with no main server started. The agent nodes it calls must be running.

If `[*] host` is `0.0.0.0`, the hub is reachable from your network (still token-protected), and the copied URL points at `127.0.0.1`. Replace it with this machine's address for clients on other machines. Agent answers go to whichever client calls the tools, so think before connecting a cloud-hosted client to agents that handle internal data.

## Model info (Hugging Face)

Look up a model on [Hugging Face](https://huggingface.co) without leaving the app.

- **From a model**: right-click it in the sidebar → **Model info…**. The dialog searches for that model's name.
- **Free search**: click **⌕ HF** at the top right of the sidebar. The dialog has a search box (prefilled with the selected model); press `Enter` or click **Search**.
- **Results**: up to 10 matches, sorted by download count. Click a row to expand it and see every field the API returns; the link at the bottom opens the model page in your browser.
- **Smart search**: trailing quant/format tags are removed (`glm-4-7-flash-q4-k-m` → `glm-4-7-flash`), and version numbers are also tried with a dot (`4-7` → `4.7`). Both searches run in parallel and the results are merged. If nothing is found, the full name is tried.
- **Availability**: both the menu item and the button appear only while `https://huggingface.co` is reachable (checked in the background at startup and every 2 minutes). Searches use `https://huggingface.co/api/models`; results are not cached.

## Keyboard shortcuts

| Key                  | Action                                        |
| -------------------- | --------------------------------------------- |
| `F5`                 | Start model (restart if running) / benchmark  |
| `Shift+F5`           | Stop (server start or benchmark, too)         |
| `F6`                 | Open WebUI in the browser                     |
| `Ctrl+S`             | Save config to `models.ini`                   |
| `Ctrl+F`             | Focus model filter (`↑` / `↓` switches model) |
| `Ctrl+Shift+N`       | New model from a GGUF file                    |
| `Ctrl+Shift+D`       | Duplicate selected model                      |
| `Ctrl+R`             | Reload `models.ini`                           |
| `Ctrl+L`             | Clear console / benchmark log                 |
| `Ctrl+1` / `2` / `3` | Console / Config / Settings tab               |
| `Ctrl+1` … `4`       | Benchmark: Tests / Results / Log / Settings   |

Starting a model auto-saves unsaved config changes first.

## Settings reference

Stored in `settings.ini` next to the app (shared with the Benchmark view, which saves its fields by itself):

```ini
[paths]
models_ini = ./config/models.ini
bench_exe  = ./llama-server/llama-bench.exe

[server]
server_exe   = ./llama-server/llama-server.exe
extra_args   =                      ; appended to every command
open_browser = 1                    ; open WebUI when ready
stop_on_exit = 1                    ; stop the server when the app closes
mcp_config   = ./config/mcp.json
use_mcp      = 0
hub_port     = 9930                 ; agent hub for workflows (0 = random port)
tool_wait    = 50                   ; s an outside agent call waits before answering "still working, job N"
check_updates = 1                   ; check GitHub for a new Llama-Runner release on start
```

The checkboxes in the Settings tab save instantly. Paths need **Apply & save**.

## Project layout

```
launcher.py             App window, sidebar, shortcuts, theme
server/widgets/hf_info.py  Hugging Face model info dialog and search
server/server_panel.py  llama-server runner: models.ini editor, process control, console
server/agents/          Agent workflows: graph store, local hub, stdio MCP bridge
server/views/graph.py   Agent graph editor (Console tab when models-max != 1)
bench/                  llama-bench view (tests, results chart, Markdown reports)
build.bat               One-file build (packer/: C stub + embedded Python)
run-dev.bat             Run from source
update-llama-server.ps1 Auto-downloads latest llama.cpp Windows CUDA release
config/models.ini       Example model presets
config/settings.ini     Example settings
config/mcp.json.example Example mcp
config/workflows.example.json  Example agent workflows (Coding team, Daily assistant)
```

## Notes and limitations

- **Windows only.** Process control relies on `taskkill`, and there are a few Windows-specific touches (dark title bar, Explorer integration).
- **Stop is graceful first.** LlamaRunner sends the server a Ctrl+C, the same as pressing it in a terminal, so it can finish and shut down cleanly. If it hasn't exited after `stop-timeout` seconds (default 10, set per model or in `[*]`; `0` = kill at once), it is force-killed (`taskkill /T /F`). Pressing **Stop** again while it waits forces it immediately. Closing the app stops all servers this way in parallel, and waits at most 15 s.
- **Single model by default.** With `models-max = 1` in `[*]`, starting a second model stops the first. See [Agent workflows](#agent-workflows) for running several.
- Per-model environment variables (for example `CUDA_VISIBLE_DEVICES`) are not supported yet.
- Flag names are passed through as written, so use the names your `llama-server` build understands (`llama-server --help`).

## Troubleshooting

| Problem                                                 | Fix                                                                                                                                     |
| ------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Antivirus blocks or deletes `LlamaRunner.exe`           | Known false positive for unsigned single-file apps, see [Antivirus warning](#️-antivirus-warning). Build it yourself or run from source. |
| `llama-server not found`                                | Set the path in **Settings** and press **Apply & save**.                                                                                |
| `error while handling argument "--xyz": expected value` | A key has a bare flag where a value is needed. Check the **Command** preview in the Config tab.                                         |
| WebUI does not open                                     | Enable **Open the WebUI…** in Settings. The console logs `[ready - opening …]` when it fires. Use **F6** to open it manually.           |
| `Port in use` prompt                                    | Another process is listening on that port. Change `port` for the model (default `9931`) or stop the other process.                      |
| `MCP config not found`                                  | Fix the path in Settings, or set the model's MCP to `off`.                                                                              |
| `llama-server not found after update`                   | Press **F5** to restart the app; the auto-detect will find the freshly installed `llama-server.exe`.                                    |
| `No module named tkinter` when building                 | Reinstall Python from python.org with the **tcl/tk and IDLE** option enabled.                                                           |
| Edits in `models.ini` not showing                       | Press `Ctrl+R`. Unsaved changes in the editor block auto-reload.                                                                        |

## Contributing

Fork it, enjoy it. The build needs only Python and the MSVC compiler, so it is easy to hack on.

## License

MIT

## Acknowledgements

Built around [llama.cpp](https://github.com/ggml-org/llama.cpp) and its `llama-server` / `llama-bench` tools.
