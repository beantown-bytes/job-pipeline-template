# Sourced by run-headless.sh (and tests/test_run_headless.py). Builds the headless agent's command line.
#
#   agent_command "$PROMPT"     # sets the array AGENT_ARGV; run it with "${AGENT_ARGV[@]}"
#
# AGENT_CMD names the agent, as words separated by spaces (no quoting): default `claude -p`. Examples:
#   AGENT_CMD="claude -p --model sonnet"
#   AGENT_CMD="codex exec --sandbox workspace-write --config sandbox_workspace_write.network_access=true"
#
# Claude gets the prompt right after its own words, then this repo's unattended options: the permission
# allowlist (scripts/headless-settings.json), no prompts, plain text output. Any other agent gets the
# prompt as its last argument and must bring its own sandbox and approval flags (docs/scheduled-task.md).
AGENT_CMD_DEFAULT="claude -p"
CLAUDE_UNATTENDED_OPTS=(--settings scripts/headless-settings.json
                        --permission-mode dontAsk --permission-prompts none --output-format text)

agent_command() {   # agent_command prompt -> AGENT_ARGV
  local -a words
  read -r -a words <<< "${AGENT_CMD:-}"
  (( ${#words[@]} )) || read -r -a words <<< "$AGENT_CMD_DEFAULT"
  if [[ "${words[0]##*/}" == claude ]]; then
    AGENT_ARGV=("${words[@]}" "$1" "${CLAUDE_UNATTENDED_OPTS[@]}")
  else
    AGENT_ARGV=("${words[@]}" "$1")
  fi
}
