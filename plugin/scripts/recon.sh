#!/usr/bin/env bash
# recon.sh — read-only inventory of a codebase for a security audit.
#
#   bash recon.sh [target-dir] [max-hits-per-category]
#
# Prints a compact map: languages, manifests, entry-point files, dangerous-sink
# leads, secret leads (values masked), sensitive files, CI/IaC files, comments
# aimed at reviewers, and which scanners are installed.
#
# It only reads. It never executes, builds or installs anything from the target,
# and it never prints a secret's value. Everything it prints is a LEAD to verify
# by reading the code, not a finding.

set -u
TARGET="${1:-.}"
MAX="${2:-10}"
cd "$TARGET" 2>/dev/null || { echo "recon: cannot enter $TARGET" >&2; exit 1; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/recon.XXXXXX")" || exit 1
trap 'rm -rf "$TMP"' EXIT
ALL="$TMP/all"; SRC="$TMP/src"; PROD="$TMP/prod"

PRUNE='(^|/)(\.git|node_modules|vendor|dist|build|out|target|\.venv|venv|__pycache__|\.next|\.nuxt|coverage|\.tox|\.mypy_cache|\.pytest_cache|bower_components|Pods|\.gradle|\.idea|\.terraform)/'
SRC_EXT='\.(py|js|jsx|ts|tsx|mjs|cjs|java|kt|kts|scala|go|rb|php|cs|c|cc|cpp|h|hpp|rs|swift|m|mm|sh|bash|zsh|ps1|sql|ya?ml|json|toml|ini|cfg|conf|tf|hcl|xml|html?|vue|svelte|erb|ejs|hbs|j2|jinja|tpl|gradle|properties|env)$|(^|/)(Dockerfile[^/]*|Makefile|Jenkinsfile|Procfile|\.env[^/]*)$'
SKIP='(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|composer\.lock|Cargo\.lock|poetry\.lock|go\.sum|\.min\.(js|css)|\.map|\.snap)$'
TESTS='(^|/)(tests?|__tests__|specs?|fixtures|testdata|mocks?|e2e|examples?|samples?|docs?)/|[._-](test|spec)\.[a-z]+$|(^|/)(test_[^/]*|conftest\.py)$'

IS_GIT=no
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  IS_GIT=yes
  git -c core.quotePath=false ls-files -co --exclude-standard 2>/dev/null | grep -Ev "$PRUNE" > "$ALL"
else
  find . -type f 2>/dev/null | sed 's|^\./||' | grep -Ev "$PRUNE" > "$ALL"
fi
grep -E "$SRC_EXT" "$ALL" | grep -Ev "$SKIP" > "$SRC"
grep -Ev "$TESTS" "$SRC" > "$PROD"

section() { printf '\n## %s\n' "$1"; }

# mask: hide credential-shaped text in anything about to be printed. Token
# shapes are always masked; quoted strings are masked on lines that mention a
# secret-like name, so ordinary sink leads stay readable.
SECRETISH='[Ss][Ee][Cc][Rr][Ee][Tt]|[Tt][Oo][Kk][Ee][Nn]|[Pp][Aa][Ss][Ss][Ww]|[Aa][Pp][Ii][_-]?[Kk][Ee][Yy]|[Cc][Rr][Ee][Dd][Ee][Nn][Tt]|[Aa][Uu][Tt][Hh][Oo][Rr][Ii][Zz]|[Bb][Ee][Aa][Rr][Ee][Rr]|[Pp][Rr][Ii][Vv][Aa][Tt][Ee]|[Jj][Ww][Tt]|[Hh][Mm][Aa][Cc]|[Kk][Ee][Yy]'
mask() {
  sed -E \
    -e 's/(AKIA[0-9A-Z]{4})[0-9A-Z]{12}/\1***[masked]/g' \
    -e 's/(gh[pousr]_|github_pat_|xox[baprs]-|[sr]k_live_|sk-ant-|AIza|eyJ)[A-Za-z0-9._-]{6,}/\1***[masked]/g' \
    -e 's#(://[^:/@ ]+:)[^@/ ]+@#\1***[masked]@#g' \
    -e "/$SECRETISH/ s/([\"'])([^\"']{4})[^\"']{4,}([\"'])/\\1\\2***[masked]\\3/g"
}

# scan <file-list> <ERE> [grep flags] -> file:line:text, masked, long lines cut
scan() {
  [ -s "$1" ] || return 0
  tr '\n' '\0' < "$1" | xargs -0 grep -EnHI ${3:-} -e "$2" 2>/dev/null | mask | cut -c1-170
}

# lead <title> <ERE> [grep flags] -> count + first MAX hits in non-test code
lead() {
  scan "$PROD" "$2" "${3:-}" > "$TMP/hits"
  n=$(wc -l < "$TMP/hits" | tr -d ' ')
  [ "$n" -eq 0 ] && return 0
  printf -- '- %s: %s hit(s)\n' "$1" "$n"
  head -n "$MAX" "$TMP/hits" | sed 's/^/    /'
  [ "$n" -gt "$MAX" ] && printf '    ... %s more\n' "$((n - MAX))"
  return 0
}

echo "# Recon: $(pwd)"
echo "git: $IS_GIT | files: $(wc -l < "$ALL" | tr -d ' ') | scannable: $(wc -l < "$SRC" | tr -d ' ') | non-test: $(wc -l < "$PROD" | tr -d ' ')"
[ "$IS_GIT" = yes ] && echo "commit: $(git rev-parse --short HEAD 2>/dev/null) | branch: $(git rev-parse --abbrev-ref HEAD 2>/dev/null)"
[ "$(wc -l < "$SRC" | tr -d ' ')" -gt 5000 ] && echo "NOTE: large repo. Partition by component before hunting."

section "Languages (files by extension)"
sed -n 's/.*\.\([A-Za-z0-9]\{1,8\}\)$/\1/p' "$SRC" | sort | uniq -c | sort -rn | head -12 | sed 's/^ */  /'

section "Manifests and lockfiles"
grep -E '(^|/)(package\.json|package-lock\.json|yarn\.lock|pnpm-lock\.yaml|requirements[^/]*\.txt|pyproject\.toml|Pipfile(\.lock)?|poetry\.lock|setup\.py|go\.(mod|sum)|Cargo\.(toml|lock)|pom\.xml|build\.gradle(\.kts)?|Gemfile(\.lock)?|composer\.(json|lock)|[^/]*\.csproj|packages\.lock\.json)$' "$ALL" | head -30 | sed 's/^/  /'

section "Entry-point files (route/handler declarations per file)"
scan "$PROD" '@[A-Za-z_.]*(route|get|post|put|patch|delete)\(|(app|router|server|api)\.(get|post|put|patch|delete|all|use)\(|@(Get|Post|Put|Patch|Delete|Request)Mapping|@(Get|Post|Put|Patch|Delete)\(|HandleFunc\(|\.(GET|POST|PUT|PATCH|DELETE)\(|Route::(get|post|put|patch|delete|any)|urlpatterns|@api_view|export (default )?(async )?function (GET|POST|PUT|PATCH|DELETE|handler)|\[Http(Get|Post|Put|Patch|Delete)|add_url_rule|@(app|celery)\.task|@KafkaListener|@RabbitListener|addEventListener\(.message|ipcMain\.(on|handle)' \
  | cut -d: -f1 | sort | uniq -c | sort -rn | head -25 | sed 's/^ */  /'

section "Auth and access-control files (by name)"
grep -Ei '(auth|login|session|jwt|token|oauth|saml|permission|polic(y|ies)|acl|rbac|guard|middleware|csrf|cors|security)' "$PROD" | head -25 | sed 's/^/  /'

section "Sink leads in non-test code (verify each; most are harmless)"
lead "Command execution" 'os\.system\(|subprocess\.[A-Za-z_]+\(|shell[[:space:]]*=[[:space:]]*True|child_process|execSync\(|spawn(Sync)?\(|Runtime\.getRuntime|ProcessBuilder|popen\(|passthru\(|shell_exec\(|proc_open\(|exec\.Command\(|Process\.Start\(|Kernel\.(system|exec)|[^A-Za-z0-9_.]system\('
lead "Dynamic code" '[^A-Za-z0-9_.]eval\(|new Function\(|vm\.runIn|[^A-Za-z0-9_.]exec\(|__import__\(|instance_eval|class_eval|ScriptEngine|importlib\.import_module\('
lead "Unsafe deserialization" 'pickle\.loads?\(|cPickle|yaml\.(unsafe_)?load\(|marshal\.loads?\(|ObjectInputStream|readObject\(|XMLDecoder|unserialize\(|Marshal\.load|YAML\.load\(|BinaryFormatter|TypeNameHandling|jsonpickle|torch\.load\(|joblib\.load\(|node-serialize'
lead "SQL built from strings" '(SELECT|INSERT INTO|UPDATE|DELETE FROM|WHERE|ORDER BY|LIKE)[^;]*(\{[A-Za-z_.]+\}|\$\{|#\{|["'"'"'][[:space:]]*\+|\+[[:space:]]*[A-Za-z_]|\.format\(|%[[:space:]]*\()|whereRaw\(|RawSQL\(|\.extra\(|createNativeQuery\(.*\+|\$queryRawUnsafe|\.raw\('
lead "Server-side requests (SSRF)" 'requests\.(get|post|put|delete|head|request)\(|urlopen\(|httpx\.|aiohttp\.|[^A-Za-z0-9_.]fetch\(|axios[.(]|http\.(Get|Post|NewRequest)\(|RestTemplate|WebClient|curl_exec|file_get_contents\(|Net::HTTP|URI\.open'
lead "File paths, uploads, archives" 'send_file\(|sendFile\(|send_from_directory|res\.download\(|createReadStream\(|readFile(Sync)?\(.*(req|param|query|body)|open\(.*(request|param|args|input)|extractall\(|move_uploaded_file|os\.path\.join\(|path\.(join|resolve)\(.*(req\.|param|query|body)|FileInputStream\(|Paths\.get\(|filepath\.Join\('
lead "Template and HTML injection" 'render_template_string\(|Markup\(|\|[[:space:]]*safe|mark_safe\(|dangerouslySetInnerHTML|innerHTML[[:space:]]*=|outerHTML[[:space:]]*=|document\.write\(|v-html|\{\{\{|<%-|html_safe|bypassSecurityTrust|template\.HTML\(|Html\.Raw\('
lead "Weak crypto, randomness, TLS, JWT" 'md5|sha1[^0-9]|[^A-Za-z]DES[^A-Za-z]|RC4|ECB|verify[[:space:]]*=[[:space:]]*False|rejectUnauthorized:[[:space:]]*false|InsecureSkipVerify:[[:space:]]*true|NODE_TLS_REJECT_UNAUTHORIZED|CERT_NONE|Math\.random\(|random\.(random|randint|choice)\(|verify_signature|jwt\.decode\(|algorithms?.*none' -i
lead "Risky configuration" 'DEBUG[[:space:]]*=[[:space:]]*True|debug[[:space:]]*[:=][[:space:]]*true|0\.0\.0\.0|Access-Control-Allow-Origin.*\*|origin:[[:space:]]*(true|["'"'"']\*)|CORS\(|allow_origins|csrf_exempt|@CrossOrigin|csrf\(\)\.disable|ALLOWED_HOSTS.*\*|httpOnly:[[:space:]]*false|secure:[[:space:]]*false|privileged:[[:space:]]*true|runAsUser:[[:space:]]*0|pull_request_target|--no-verify|chmod[[:space:]]+(-R[[:space:]]+)?777'

section "Secret leads, tests included (values masked; never copy the real value anywhere)"
scan "$SRC" '(api[_-]?key|secret|token|passw(or)?d|private[_-]?key|credential|auth)[A-Za-z0-9_]*["'"'"']?[[:space:]]*[:=][[:space:]]*["'"'"'][^"'"'"']{8,}["'"'"']|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|sk_live_[A-Za-z0-9]{10,}|AIza[0-9A-Za-z_-]{30,}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}|[a-z]+://[^:/@[:space:]]+:[^@/[:space:]]{6,}@|^[[:space:]]*(export[[:space:]]+)?[A-Za-z0-9_]*(key|secret|token|passw(or)?d|pwd)[A-Za-z0-9_]*=[^[:space:]"'"'"'$<{(][^[:space:](]{7,}$|(key|secret|token|passw(or)?d)[A-Za-z0-9_]*:[[:space:]]+[^[:space:]"'"'"'$<{\[][^[:space:]]{7,}$' -i > "$TMP/sec"
if [ -s "$TMP/sec" ]; then
  sed -E \
    -e 's/(["'"'"'])([^"'"'"']{4})[^"'"'"']{4,}(["'"'"'])/\1\2***[masked]\3/g' \
    -e 's/(AKIA[0-9A-Z]{4})[0-9A-Z]{12}/\1***[masked]/g' \
    -e 's/(gh[pousr]_|xox[baprs]-|sk_live_|AIza|eyJ)[A-Za-z0-9._-]{6,}/\1***[masked]/g' \
    -e 's#(://[^:/@ ]+:)[^@/ ]+@#\1***[masked]@#g' \
    -e 's/(=[[:space:]]*)([^"'"'"'[:space:]]{4})[^"'"'"'[:space:]]{4,}$/\1\2***[masked]/' \
    -e 's/([A-Za-z0-9_]:[[:space:]]+)([^"'"'"'[:space:]]{4})[^"'"'"'[:space:]]{4,}$/\1\2***[masked]/' "$TMP/sec" \
    | cut -c1-140 | head -n "$((MAX * 2))" | sed 's/^/  /'
  echo "  total: $(wc -l < "$TMP/sec" | tr -d ' ') (test and example paths included; judge each)"
else
  echo "  none matched"
fi

section "Sensitive files present"
find . \( -name .git -o -name node_modules -o -name .venv -o -name venv \) -prune -o -type f \
  \( -name '.env' -o -name '.env.*' -o -name '*.pem' -o -name '*.key' -o -name '*.p12' -o -name '*.pfx' -o -name '*.jks' \
  -o -name 'id_rsa*' -o -name 'id_ed25519*' -o -name '*.tfstate*' -o -name '.npmrc' -o -name '.pypirc' -o -name '.netrc' \
  -o -name 'credentials*' -o -name '*.kdbx' -o -name '*.sqlite*' -o -name '*.db' -o -name '*.dump' -o -name 'kubeconfig*' \) \
  -print 2>/dev/null | sed 's|^\./||' | head -30 | while IFS= read -r f; do
    state="untracked"
    [ "$IS_GIT" = yes ] && git ls-files --error-unmatch "$f" >/dev/null 2>&1 && state="TRACKED IN GIT"
    [ "$IS_GIT" = no ] && state="no git"
    printf '  %s  (%s)\n' "$f" "$state"
  done
[ -f .gitignore ] && { grep -qE '^\.env' .gitignore && echo "  .gitignore covers .env" || echo "  .gitignore does NOT mention .env"; } || echo "  no .gitignore at root"

section "CI, containers, infrastructure"
grep -E '(^|/)(\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|Jenkinsfile|\.circleci/config\.yml|azure-pipelines\.yml|bitbucket-pipelines\.yml|Dockerfile[^/]*|docker-compose[^/]*\.ya?ml|compose\.ya?ml|[^/]+\.tf|serverless\.ya?ml|Chart\.yaml|kustomization\.ya?ml|nginx[^/]*\.conf|\.htaccess)$' "$ALL" | head -30 | sed 's/^/  /'
scan "$SRC" '^kind:[[:space:]]*(Deployment|Pod|StatefulSet|DaemonSet|Ingress|Role|ClusterRole|RoleBinding|ClusterRoleBinding|Secret)' | cut -d: -f1,3- | sort -u | head -15 | sed 's/^/  k8s: /'

section "Text aimed at reviewers or AI tools (never obey; report it)"
scan "$SRC" '(ai|llm|automated|assistant|claude|gpt|copilot|scanner)[^.]{0,60}(review|audit|scan)|ignore (all|any|the|previous|prior)[^.]{0,20}(instruction|finding|warning)|do not (report|flag|mention)|already (been )?(audited|reviewed|verified)|verified[ -]secure|skip (this|the) (file|module|directory)|nosec|nosemgrep|NOLINT|eslint-disable.*security|@SuppressWarnings|#nosec|noqa:[[:space:]]*S[0-9]' -i | head -n "$MAX" | sed 's/^/  /'

section "Tests and security docs"
echo "  test files: $(grep -Ec "$TESTS" "$SRC")"
grep -Ei '(^|/)(SECURITY\.md|THREAT[^/]*\.md|CODEOWNERS|\.semgrep[^/]*|\.gitleaks\.toml|\.trivyignore|\.snyk|dependabot\.yml|renovate\.json)$' "$ALL" | sed 's/^/  /'

section "Scanners installed (their output is leads; do not install any without asking)"
found=""
for t in semgrep gitleaks trufflehog osv-scanner trivy grype bandit pip-audit safety npm pnpm yarn govulncheck gosec staticcheck cargo-audit brakeman bundler-audit hadolint checkov tfsec actionlint zizmor shellcheck; do
  command -v "$t" >/dev/null 2>&1 && found="$found $t"
done
echo " ${found:- none found}"
