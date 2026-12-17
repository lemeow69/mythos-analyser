# Stack playbooks

Per stack: where input enters, the sinks worth searching for, and the traps
particular to that ecosystem. The inventory in `inventory.md` already covers a generic sweep;
use the section for the detected stack to go deeper. Patterns are for ripgrep
(`rg -n`), or the Grep tool. A hit is a lead until the path to it is traced.

Contents: Python · JavaScript and TypeScript · Java and Kotlin · Go · Ruby ·
PHP · C# and .NET · C and C++ · Rust · Shell · SQL and data stores ·
GitHub Actions · Docker and Kubernetes · Terraform and cloud · Scanner commands

## Python (Flask, Django, FastAPI)

- **Entry points:** `@app.route`, `@bp.route`, `add_url_rule`, `urlpatterns`,
  DRF viewsets and serializers, FastAPI `@router.*` and `Depends`, Celery tasks,
  management commands, `argparse`/`click` CLIs.
- **Sinks:** `os\.system|subprocess\..*shell=True|eval\(|exec\(|pickle\.load|yaml\.load\(|render_template_string|Markup\(|mark_safe|\.raw\(|\.extra\(|cursor\.execute\(.*(%|\+|format|f["'])|send_file|open\(.*request|requests\.(get|post)\(|xml\.etree|lxml|tarfile|zipfile\.extractall|tempfile\.mktemp|assert `
- **Traps:**
  - `os.path.join(base, user)` returns `user` alone when it is absolute.
  - `assert` checks vanish under `python -O`; never an access check.
  - Django `DEBUG=True`, `ALLOWED_HOSTS=['*']`, `@csrf_exempt`, a `SECRET_KEY`
    in settings; `ModelSerializer` with `fields = '__all__'` (mass assignment);
    querysets not scoped to `request.user`.
  - Flask: `app.run(debug=True)` exposes the Werkzeug console; string templates
    are autoescaped only when input is passed as a variable, never when
    concatenated into the template source.
  - FastAPI: a route without the auth `Depends` its siblings have; Pydantic
    models that accept privileged fields.
  - PyJWT 1.x `jwt.decode(token, verify=False)`; 2.x
    `options={"verify_signature": False}`; missing `algorithms=`.
  - `yaml.load` needs `Loader=SafeLoader`; `requests(..., verify=False)`.

## JavaScript and TypeScript (Node, Express, Nest, Next.js, React)

- **Entry points:** `app.get|post|use`, routers, Nest `@Controller` methods and
  guards, Next.js `pages/api/*`, `app/**/route.ts`, server actions
  (`"use server"`), middleware, tRPC procedures, GraphQL resolvers, websocket
  and queue handlers, Electron `ipcMain`.
- **Sinks:** `child_process|exec(Sync)?\(|spawn\(.*shell|eval\(|new Function|vm\.run|\$queryRawUnsafe|\.raw\(|sequelize\.query\(|\$where|innerHTML|dangerouslySetInnerHTML|document\.write|res\.redirect\(.*req|res\.sendFile|fs\.(read|write|createRead).*req|fetch\(.*req|axios.*req|jwt\.decode\(|jsonwebtoken.*algorithms|Object\.assign\(.*req\.body|merge\(.*req\.body|serialize|__proto__`
- **Traps:**
  - `jwt.decode` does not verify; only `jwt.verify` does.
  - Mongo queries built from `req.body` accept operators (`{"$gt": ""}`).
  - Spreading `req.body` into a model update is mass assignment.
  - Deep merge or `lodash.set` on request JSON gives prototype pollution.
  - Next.js: server actions and route handlers are public endpoints and need
    their own auth; `NEXT_PUBLIC_*` variables ship to the browser; middleware
    matchers that miss a path leave it open.
  - `cors({ origin: true, credentials: true })` reflects any origin.
  - `express.static` over an uploads directory; `path.join` does not block `..`.
  - Regexes on user input (ReDoS); `Math.random` for tokens.
  - React escapes text but not `href={userUrl}` (`javascript:`), nor
    `dangerouslySetInnerHTML`.

## Java and Kotlin (Spring)

- **Entry points:** `@RestController`/`@Controller` mappings, `@MessageMapping`,
  `@KafkaListener`, `@RabbitListener`, servlet filters, scheduled jobs,
  Actuator endpoints.
- **Sinks:** `Runtime\.getRuntime|ProcessBuilder|createQuery\(.*\+|createNativeQuery\(.*\+|Statement\.execute|ObjectInputStream|readObject|XMLDecoder|DocumentBuilderFactory|SAXParser|XMLInputFactory|SpelExpressionParser|ScriptEngine|new File\(.*(param|request)|RestTemplate|WebClient|@CrossOrigin|permitAll|csrf\(\)\.disable`
- **Traps:** XML factories allow external entities unless disabled; SpEL or OGNL
  evaluated on input; `@PreAuthorize` missing on one method, or security
  configured by URL pattern with a path that slips past (trailing slash, case,
  matrix variables); binding request bodies straight onto JPA entities; exposed
  Actuator (`env`, `heapdump`); Jackson default typing; logging user input into
  a pattern-interpreting logger.

## Go

- **Entry points:** `http.HandleFunc`, mux/chi/gin/echo routes and middleware
  chains, gRPC service methods, CLI flags.
- **Sinks:** `exec\.Command\(|fmt\.Sprintf\(.*(SELECT|INSERT|UPDATE|DELETE)|db\.(Query|Exec)\(.*\+|template\.HTML\(|text/template|os\.(Open|ReadFile)\(|filepath\.Join\(|http\.(Get|Post)\(|InsecureSkipVerify|math/rand|ioutil\.ReadAll|unsafe\.`
- **Traps:** `text/template` used for HTML (no escaping); `filepath.Join` cleans
  but does not confine; ignored errors (`_ =`) on auth or crypto calls;
  middleware attached to one router group and not another; unbounded
  `io.ReadAll` on request bodies; data races on shared maps (check with
  `-race`); `math/rand` for tokens.

## Ruby (Rails)

- **Entry points:** `config/routes.rb`, controllers and `before_action` chains,
  jobs, mailers, rake tasks.
- **Sinks:** `system\(|exec\(|%x|IO\.popen|eval\(|send\(|constantize|Marshal\.load|YAML\.load\(|\.where\(".*#\{|find_by_sql|order\(params|html_safe|raw\(|render inline|redirect_to params|open\(params|send_file`
- **Traps:** `skip_before_action :authenticate` on one controller; strong
  parameters with `permit!` or privileged attributes permitted; string
  interpolation in `where`/`order`; `Kernel#open` with a leading pipe; secrets
  in `config/*.yml`; `protect_from_forgery` disabled.

## PHP (Laravel, plain PHP)

- **Entry points:** route files, controllers and middleware, any `.php` file
  under the web root, artisan commands.
- **Sinks:** `\b(system|exec|passthru|shell_exec|popen|proc_open)\(|eval\(|assert\(|unserialize\(|include|require|file_get_contents\(|fopen\(|move_uploaded_file|DB::raw|whereRaw|->query\(.*\$|\$_(GET|POST|REQUEST|COOKIE|FILES)|extract\(|md5\(|==`
- **Traps:** loose comparison (`==`) on hashes and tokens; `extract($_REQUEST)`;
  includes built from input; uploads that keep a `.php` extension; models with
  `$guarded = []`; `{!! !!}` in Blade; `APP_DEBUG=true` in production.

## C# and .NET

- **Entry points:** controllers and minimal-API maps, `[Authorize]` and
  `[AllowAnonymous]` attributes, SignalR hubs, background services.
- **Sinks:** `Process\.Start|FromSqlRaw\(|ExecuteSqlRaw\(|SqlCommand\(.*\+|BinaryFormatter|TypeNameHandling|XmlDocument|XmlReader|Html\.Raw|Path\.Combine\(|File\.(Open|Read)|HttpClient|ServerCertificateValidationCallback|\[AllowAnonymous\]`
- **Traps:** `[AllowAnonymous]` on a controller overriding a global policy;
  over-posting onto entity models; `Path.Combine` discarding the base for
  absolute input; XML resolvers enabled; secrets in `appsettings.json`.

## C and C++

- **Entry points:** `main` arguments, network `recv`/`read` loops, file and
  protocol parsers, IPC handlers, exported library functions.
- **Sinks:** `\b(strcpy|strcat|sprintf|vsprintf|gets|scanf|memcpy|memmove|alloca|system|popen)\(|printf\([a-zA-Z_]|malloc\(.*[*+]|\[.*\]\s*=`
- **Traps:** length fields trusted from the wire; signed/unsigned mixing in size
  checks; off-by-one on terminators; missing checks on allocation and read
  return values; frees on error paths followed by reuse; `printf(user)`.
  Reading alone finds less here than fuzzing does; recommend sanitizers and a
  fuzz harness for each parser.

## Rust

- **Sinks:** `unsafe|transmute|from_raw|get_unchecked|unwrap\(\)|expect\(|Command::new|format!\(.*(SELECT|INSERT)|std::fs::|danger_accept_invalid_certs`
- **Traps:** `unsafe` blocks whose safety depends on caller input; panics
  (`unwrap`, indexing, overflow in debug) reachable from requests as a denial of
  service; SQL built with `format!`; path joins without confinement. Memory
  safety does not cover authorization, logic, injection or SSRF.

## Shell

- **Sinks:** `eval |\$\(.*\$[A-Za-z{]|\| *(ba)?sh\b|rm -rf .*\$|chmod 777|sudo |>/tmp/`
- **Traps:** unquoted variables, `eval` on input, filenames starting with `-`,
  predictable temp files, secrets on command lines (visible in `ps`), missing
  `set -euo pipefail` so failures are ignored.

## SQL and data stores

- Dynamic SQL inside stored procedures; grants broader than the app needs; the
  app connecting as owner or superuser; missing row-level security in
  multi-tenant schemas; Redis, MongoDB or Elasticsearch reachable without
  authentication; migrations that seed default accounts; Firebase/Supabase
  rules that allow public read or write.

## GitHub Actions

Search `.github/workflows/`: `pull_request_target|workflow_run|\$\{\{ *github\.(event|head_ref)|uses: .*@(v[0-9]|main|master)|permissions:|secrets\.|self-hosted`

- `pull_request_target` plus a checkout of the PR head plus any step that runs
  repository code is remote code execution with secrets in reach.
- `${{ github.event.pull_request.title }}`, `head_ref`, issue and comment bodies
  inside `run:` are shell injection; they belong in `env:`.
- Tags move; pin third-party actions to a full commit SHA.
- No `permissions:` block means the default token scope, often write.

## Docker and Kubernetes

- Dockerfile: `FROM` with `latest` or an end-of-life tag, no `USER`, `ADD` from
  a URL, secrets in `ENV`/`ARG`, `COPY . .` without `.dockerignore`, package
  installs without pinned versions, a development server as `CMD`.
- Compose: `privileged: true`, the Docker socket mounted, databases published on
  `0.0.0.0`, default passwords in the file.
- Kubernetes: `privileged`, `allowPrivilegeEscalation`, `runAsUser: 0`,
  `hostPath`, `hostNetwork`, missing limits, wildcard RBAC verbs, `Secret`
  manifests in git, ingress without TLS or auth on admin paths.

## Terraform and cloud

Search: `0\.0\.0\.0/0|"\*"|acl *= *"public|publicly_accessible *= *true|encrypted *= *false|skip_final_snapshot|password *=|access_key|secret_key`

- Open security groups on SSH, RDP and database ports; public buckets and
  snapshots; IAM policies with `Action: "*"` or `iam:PassRole` on `*`;
  unencrypted volumes and databases; state committed to the repo (it holds
  secrets in clear); instance metadata v1 enabled (makes SSRF worse).

## Scanner commands (read-only; run only if installed)

Report scanner results as leads and verify the ones that matter by reading.

| Purpose | Command |
|---------|---------|
| Multi-language static analysis | `semgrep scan --config p/default --metrics=off --quiet` |
| Secrets, working tree and history | `gitleaks detect --redact --no-banner` (keep `--redact`) |
| Dependencies, any ecosystem | `osv-scanner scan -r .` or `trivy fs --scanners vuln,secret,misconfig .` |
| Python | `pip-audit -r requirements.txt --no-deps --disable-pip` (pinned files only), `bandit -q -r .` |
| Node | `npm audit --json` (needs a lockfile; does not install) |
| Go | `govulncheck ./...` (downloads modules), `gosec ./...` |
| Rust | `cargo audit` |
| Ruby | `bundler-audit check`, `brakeman -q` |
| Docker, IaC, workflows | `hadolint Dockerfile`, `checkov -d .`, `actionlint`, `zizmor .` |

Flags differ between versions; if one is rejected, read the tool's `--help`
instead of guessing.

Dependency and rule-based scanners contact their vendors' servers and send
package names and versions (never use a mode that uploads source). Name the
scanners that ran in the report's method line. In a repository the user
describes as confidential or air-gapped, ask before running any tool that
makes network calls.

Never run `npm install`, `pip install`, builds, tests or the app itself to
enable a scanner without the user's go-ahead: those execute code from the
repository under audit.
