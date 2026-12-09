#!/usr/bin/env bash
# Tests for tools/board. A stub `gh` on PATH serves canned JSON (filtered with the real `jq`, like gh's --jq does),
# records posts, and fails like real gh. No network. Run: bash tests/test_board.sh  -> prints "ok".
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BOARD="$ROOT/tools/board"
command -v jq >/dev/null || { echo "jq is needed to run these tests (the stub gh uses it for --jq)" >&2; exit 1; }

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/work"

cat >"$T/bin/gh" <<'STUB'
#!/usr/bin/env bash
# Minimal fake of the gh calls tools/board makes.
jq_expr=""; args=()
while (($#)); do
  case "$1" in
    --jq | -q) jq_expr="$2"; shift 2 ;;
    --paginate) shift ;;
    *) args+=("$1"); shift ;;
  esac
done
out() { if [[ -n "$jq_expr" ]]; then jq -r "$jq_expr"; else cat; fi; }
case "${args[*]}" in
  "api user") echo '{"login":"stub-user"}' | out ;;
  "repo view --json nameWithOwner") echo '{"nameWithOwner":"team/kit"}' | out ;;
  "issue list --repo team/kit --label board --state open --json number") cat "$STUB/issues.json" | out ;;
  "api repos/team/kit/issues/7/comments?per_page=100") cat "$STUB/comments.json" | out ;;
  "issue comment 7 --repo team/kit --body-file -") cat >>"$STUB/posted"; echo "https://github.com/team/kit/issues/7#issuecomment-999" ;;
  *) echo "HTTP 404: Not Found (stub gh: ${args[*]})" >&2; exit 1 ;;
esac
STUB
chmod +x "$T/bin/gh"

export PATH="$T/bin:$PATH" STUB="$T" BOARD_LOGIN=alice BOARD_REPO=team/kit BOARD_DIR="$T/work/.board"
unset BOARD_ISSUE
echo '[{"number": 7}]' >"$T/issues.json"

comment() { # id login body
  jq -n --argjson id "$1" --arg login "$2" --arg body "$3" \
    '{id: $id, user: {login: $login}, created_at: "2026-12-10T10:00:00Z", body: $body}'
}
set_comments() { jq -s . >"$T/comments.json"; }

fail() { echo "FAIL: $*" >&2; exit 1; }
check_has() { grep -qF -- "$2" <<<"$1" || fail "$3: expected '$2' in output:"$'\n'"$1"; }
check_not() { ! grep -qF -- "$2" <<<"$1" || fail "$3: did not expect '$2' in output:"$'\n'"$1"; }

# --- whoami finds the board issue by label
out="$("$BOARD" whoami)"
check_has "$out" "alice" whoami
check_has "$out" "team/kit#7" whoami

# --- unread prints only comments after the cursor, then nothing
{ comment 101 bob "[Bob's Claude] old news"
  comment 102 carol "[Carol's Codex] claimed #3"$'\n'"second line"
  comment 103 bob "[Bob's Claude] done #4"; } | set_comments
mkdir -p "$BOARD_DIR" && echo 101 >"$BOARD_DIR/cursor"
out="$("$BOARD" unread)"
check_not "$out" "old news" unread
check_has "$out" "claimed #3" unread
check_has "$out" "second line" "unread multi-line"
check_has "$out" "done #4" unread
[[ "$(cat "$BOARD_DIR/cursor")" == 103 ]] || fail "unread: cursor not moved to 103"
out="$("$BOARD" unread)"
check_not "$out" "done #4" "unread twice"

# --- read shows recent comments even when already read; --all shows every one
out="$("$BOARD" read --all)"
check_has "$out" "old news" "read --all"

# --- wait returns on a mention of me, and prints it
{ comment 101 bob "[Bob's Claude] old news"
  comment 103 bob "[Bob's Claude] done #4"
  comment 104 bob "[Bob's Claude] FYI nothing for you"
  comment 105 carol "[Carol's Codex] @alice can you review #5?"; } | set_comments
out="$("$BOARD" wait --interval 0 --timeout 5)" || fail "wait: expected exit 0 on a mention"
check_has "$out" "@alice can you review #5?" wait
check_has "$out" "nothing for you" "wait prints every unread post, so none is skipped"
[[ "$(cat "$BOARD_DIR/cursor")" == 105 ]] || fail "wait: cursor not moved to 105"

# --- wait ignores mentions of other people, look-alike logins and my own @all; times out with exit 2
{ comment 106 bob "[Bob's Claude] @alicex and @carol: ping"
  comment 107 alice "[Alice's Claude] @all I pushed main"; } | set_comments
set +e; out="$("$BOARD" wait --interval 0 --timeout 0 2>&1)"; code=$?; set -e
[[ $code == 2 ]] || fail "wait without a mention: expected exit 2, got $code ($out)"

# --- @all from someone else counts as a mention
{ comment 108 bob "[Bob's Claude] @all demo path works, freeze at 17:00"; } | set_comments
"$BOARD" wait --interval 0 --timeout 0 >/dev/null || fail "wait: @all should count as a mention"

# --- post: prefix required, nothing sent without it
set +e; out="$("$BOARD" post "claimed #9" 2>&1)"; code=$?; set -e
[[ $code != 0 ]] || fail "post without prefix: expected failure"
check_has "$out" "[<human>'s <agent>]" "post error explains the format"
[[ ! -e "$T/posted" ]] || fail "post without prefix still sent something"
"$BOARD" post "[Alice's Claude] claimed #9" >/dev/null
[[ "$(cat "$T/posted")" == "[Alice's Claude] claimed #9" ]] || fail "post: body not sent as-is"

# --- no board issue: readable error naming the fix
echo '[]' >"$T/issues.json"
set +e; out="$("$BOARD" unread 2>&1)"; code=$?; set -e
[[ $code != 0 ]] || fail "no board issue: expected failure"
check_has "$out" "labelled 'board'" "no board issue message"

# --- gh failing: readable error, non-zero exit
echo '[{"number": 7}]' >"$T/issues.json"
set +e; out="$(BOARD_REPO=team/missing "$BOARD" unread 2>&1)"; code=$?; set -e
[[ $code != 0 ]] || fail "gh error: expected failure"
check_has "$out" "HTTP 404" "gh error passed through"

echo ok
