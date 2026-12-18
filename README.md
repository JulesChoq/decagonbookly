# Bookly support agent

Bookly is a browser-based support demo for a fictional bookstore. OpenAI handles the conversation and chooses tools. FastAPI runs those tools against mock order, return, and policy endpoints. Each person running the demo needs Python 3.10 or later and their own OpenAI API key with access to the configured model.

## Run on Windows

Open PowerShell in the project folder. Create a virtual environment once per checkout.

```powershell
python -m venv .venv
```

Activate it and install the dependencies.

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

For each launch, run the command below from the project folder. The launcher uses `.venv` directly, even in a new PowerShell window. It prompts privately if `OPENAI_API_KEY` is unset.

```powershell
.\Start-Bookly.ps1
```

## Run on macOS or Linux

Open Terminal in the project folder. Create a virtual environment once per checkout.

```bash
python3 -m venv .venv
```

Activate it and install the dependencies.

```sh
source .venv/bin/activate
python -m pip install -r requirements.txt
```

For each launch, run these commands in Bash or Zsh from the project folder. The first line activates the environment in the current terminal. Enter your key at the hidden prompt.

```bash
source .venv/bin/activate
OPENAI_API_KEY=$(python -c 'from getpass import getpass; print(getpass("OpenAI API key: "))')
export OPENAI_API_KEY
python -m uvicorn app:app --host 127.0.0.1 --port 8766
```

## Try a conversation

Open [Bookly in your browser](http://127.0.0.1:8766/). Ask “Where’s my order?” and reply “bk 1002” when the assistant asks for the ID. Then ask “Can I return that book?” to see how it uses the earlier lookup.

Press **Ctrl+C** in the terminal to stop the server. Restarting clears the in-memory chats and demo returns. The server defaults to `gpt-4o-mini`. Set `OPENAI_MODEL` before startup to use another model that supports tool calling.

Run `deactivate` to leave an activated virtual environment. The `.venv` folder stays available for the next launch.
