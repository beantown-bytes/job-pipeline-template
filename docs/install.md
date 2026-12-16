# Install the tools

Everything the pipeline needs, step by step, on macOS, Linux or Windows (WSL2). When you're done, go back to
the README's [Quick start](../README.md#quick-start). The commands here are the short path; each tool's own
site, linked below, has the full instructions.

## What you need
| Tool | What it's for | Needed? |
| --- | --- | --- |
| A terminal | Typing the commands below. macOS: Terminal. Windows: Ubuntu, inside WSL2 | Yes |
| git | Cloning your private copy, the daily run's checks, and its optional daily commit | Yes |
| Python 3.12 or later | The whole pipeline. 3.15 is recommended: `.python-version` names the tested version | Yes |
| The Python packages | Fetching jobs, reading your settings, the PDF. Quick start step 2 installs them into `.venv` | Yes |
| A GitHub account | Your private copy of the template | Yes |
| An LLM agent CLI | Onboarding, then scoring each day's jobs ([Your agent CLI](#your-agent-cli)) | Yes |
| GitHub CLI (`gh`) | The easiest way to sign git in to GitHub, which a private repo needs | Recommended |
| Node.js and npm | Only if your agent CLI installs with npm. The pipeline itself doesn't use them | Optional |

Why 3.12: the numpy version pinned in `constraints.txt` won't install on an older Python. A Mac's built-in
`python3` is 3.9, so don't use it. The agent runs every weekday, so each run uses its plan or credits.

## macOS
[Homebrew](https://brew.sh) installs everything but the agent.
1. **Homebrew.** Paste the install command from [brew.sh](https://brew.sh) into Terminal:
   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
   It asks for your Mac password. It also installs Apple's Command Line Tools, which include git. When it
   finishes, run the commands it prints under **Next steps** (they put `brew` on your PATH), then open a new
   Terminal window.
2. **Python and the GitHub CLI:**
   ```bash
   brew install python@3.15 gh
   ```
3. **Check:**
   ```bash
   git --version          # git version 2.x
   python3.15 --version   # Python 3.15.x
   ```

Type `python3.15` wherever a command needs Python: plain `python3` is Apple's 3.9. To match
`.python-version` exactly, use [pyenv](https://github.com/pyenv/pyenv#installation) instead of Homebrew's
Python; it reads that file.

## Linux and Windows (WSL2)
Untested. These steps are for Ubuntu, on its own or inside WSL2. On another distribution, install the same
tools with its package manager.

### Windows: set up WSL2 first
The pipeline runs inside WSL2, Windows' built-in Linux. Native Windows isn't supported
([why](scheduled-task.md#windows-wsl2--task-scheduler)).
1. Open PowerShell as Administrator and run `wsl --install`. It installs WSL2 and Ubuntu. Restart when asked.
2. Open **Ubuntu** from the Start menu, and create your Linux user name and password.
3. Do everything below, and the README's Quick start, inside Ubuntu. Clone into your Linux home folder
   (`~`), not under `/mnt/c`. Install your agent CLI inside Ubuntu too: one installed on the Windows side
   isn't used.

Microsoft's guide: [Install WSL](https://learn.microsoft.com/windows/wsl/install).

### git and Python
```bash
sudo apt update
sudo apt install -y git curl ca-certificates software-properties-common
python3 --version
```
If that prints Python 3.12 or later, Ubuntu's own Python will do (3.15 is the tested one): run
`sudo apt install -y python3-venv`, then type `python3` wherever this guide says `python3.15`. If it's
older, add Python 3.15 from the [deadsnakes PPA](https://launchpad.net/~deadsnakes/+archive/ubuntu/ppa):
```bash
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt update
sudo apt install -y python3.15 python3.15-venv
python3.15 --version
```
Don't skip the `-venv` package: without it, building `.venv` fails with "ensurepip is not available". For
the exact version in `.python-version`, or a distribution deadsnakes doesn't cover, use
[pyenv](https://github.com/pyenv/pyenv#installation).

### GitHub CLI
Install `gh` from its [Linux install page](https://github.com/cli/cli/blob/trunk/docs/install_linux.md)
(Ubuntu uses GitHub's apt repository).

## Sign git in to GitHub
Your copy is private, so git needs your GitHub sign-in to clone it, and to push if you turn on
`git.commit_daily`. GitHub doesn't accept your account password there. The simplest way:
```bash
gh auth login
```
Choose **GitHub.com**, then **HTTPS**, answer **Yes** to "Authenticate Git with your GitHub credentials?",
and log in with your browser. `gh auth status` then shows you're logged in, and `git clone` works. If you
already use SSH keys with GitHub, clone with the SSH address instead.

With `gh`, you can also make the private copy (Quick start step 1) from the terminal:
```bash
gh repo create YOUR-REPO --template beantown-bytes/job-pipeline-template --private --clone
cd YOUR-REPO
```
That makes the private copy and clones it, so skip the `git clone` in step 2.

## Your agent CLI
Any LLM agent command-line tool can run the pipeline if it can do what's listed below. Pick one, and
install it the way its own site says.

### What it must do
- **Run with no one at the keyboard.** The scheduler starts it with the run prompt as its last argument,
  and nobody is there to approve anything.
- **Follow `AGENTS.md`.** The run prompt (`scripts/headless-prompt.md`) points it there.
- **Run commands and edit files in this folder, with network access.** The run fetches job boards.
- **Send email, only for `delivery.method: agent-email`.** That method uses Claude's Gmail connector. With
  any other agent, use `smtp` or `local-only` ([Delivery](../README.md#delivery)).

### Install it and sign in
Follow the install and sign-in steps on your tool's site. For example:
- [Claude Code](https://code.claude.com/docs/en/setup) (tested here)
- [Codex CLI](https://github.com/openai/codex) (untested here)
- [Gemini CLI](https://github.com/google-gemini/gemini-cli) (untested here)

Then open a new terminal, check that `your-cli --version` works (with your tool's command in place of
`your-cli`), and start it once in this folder so it can sign you in. Scheduled runs use that same sign-in.

If your tool installs with npm, it needs [Node.js and npm](https://nodejs.org/en/download), at the version
its site names. Install Node with Homebrew (`brew install node`) or your distribution's packages, not a
version manager like nvm: an nvm install lives under `~/.nvm`, where scheduled runs don't look (see
[Can the scheduler find it?](#can-the-scheduler-find-it)).

### Point the runner at it
The scheduled runner starts the command in `AGENT_CMD`, or `claude -p` when that isn't set. For any other
tool, set `AGENT_CMD` to its non-interactive command (its site names the flag), with its own permission and
sandbox flags: the runner adds only the prompt. Where to set it, with an example:
[The agent: `AGENT_CMD`](scheduled-task.md#the-agent-agent_cmd).

### Can the scheduler find it?
The runner doesn't use your terminal's PATH. It looks for commands only in `~/.local/bin`,
`/opt/homebrew/bin`, `/usr/local/bin` and the system folders (`scripts/run-headless.sh`). So a tool that
works in your terminal can still be "command not found" in a scheduled run. Check with the runner's PATH,
with your tool's command in place of `your-cli`:
```bash
env -i HOME="$HOME" PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
  bash -c 'command -v your-cli'
```
If it prints a path, you're set. If it prints nothing, put the full path in `AGENT_CMD`
(`command -v your-cli` in your own terminal prints it), e.g. `AGENT_CMD="/full/path/to/your-cli <its flags>"`.
A full path to `claude` still gets the runner's unattended options, because the runner matches on the
command's name. A tool written in JavaScript also needs `node` in one of those folders, which is why an nvm
install doesn't work here.

## Check everything
```bash
git --version            # git version 2.x
python3.15 --version     # Python 3.12 or later (or python3, if that's the one you use)
gh auth status           # Logged in to github.com
your-cli --version       # your agent CLI
```
Run the check in [Can the scheduler find it?](#can-the-scheduler-find-it) too. After Quick start step 2:
```bash
.venv/bin/python --version                        # the same Python
.venv/bin/python -m unittest discover -s tests    # the offline tests: OK
```

## Troubleshooting
| What you see | Fix |
| --- | --- |
| `pip install` fails on numpy: "No matching distribution" or "Requires-Python" | `.venv` was built with an older Python. Delete it (`rm -rf .venv`), then build it again with `python3.15 -m venv .venv` |
| "ensurepip is not available" when building `.venv` | Linux: `sudo apt install -y python3.15-venv` (or `python3-venv` for Ubuntu's own Python) |
| "command not found" right after installing a tool | Open a new terminal window. On macOS, check that you ran Homebrew's **Next steps** |
| Your agent CLI works in a terminal, but scheduled runs say "command not found" | [Can the scheduler find it?](#can-the-scheduler-find-it) |
| `git clone` asks for a username and password | [Sign git in to GitHub](#sign-git-in-to-github) |
