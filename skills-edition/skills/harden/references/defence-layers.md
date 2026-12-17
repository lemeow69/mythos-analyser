# Defence layers

For each layer: what it buys against a flaw nobody has found yet, the evidence
to look for in a repository, and what good looks like. A layer with no evidence
either way is "Not visible in repo", which is a question for the user.

Contents: 1 Attack surface · 2 Input boundary · 3 Identity and least privilege ·
4 Isolation · 5 Network egress and segmentation · 6 Exploit mitigations for
native code · 7 Browser containment · 8 Secrets blast radius · 9 Data
protection and recovery · 10 Supply chain and patch agility · 11 Detection ·
12 Response

## 1. Attack surface

**Buys:** code that is not reachable cannot carry a reachable zero-day.

- **Evidence:** debug routes, admin consoles, sample apps and docs endpoints in
  the production entry point; unused dependencies, parsers and file formats;
  features behind no flag; management ports published in container build files,
  compose files and manifests; verbose metadata (introspection, actuator, server
  banners).
- **Good:** production build excludes dev tooling; unused endpoints and
  dependencies deleted; risky features off by default behind flags; only the
  ports that serve users are published; admin paths on a separate listener or
  network.

## 2. Input boundary

**Buys:** most exploits need input the designers never expected. Rejecting it
early kills many unknown bugs before they are reached.

- **Evidence:** schema validation at every entry point (pydantic, zod, JSON
  Schema, bean validation) or handlers indexing raw bodies; body-size, upload,
  depth, time and rate limits; strict content types; unknown fields rejected or
  silently accepted; parsers for complex formats (images, PDF, XML, archives,
  YAML) running in the main process.
- **Good:** allowlist validation with unknown fields rejected; limits at the
  edge and in the app; complex parsing in a sandboxed worker with a timeout and
  memory cap; canonicalise before validating.

## 3. Identity and least privilege

**Buys:** a compromised component can only do what its identity may do.

- **Evidence:** routes authenticated by default or by opt-in; one database user
  for everything (often the owner) or per-service roles; cloud roles with
  wildcards; long-lived keys or short-lived federated credentials; CI tokens
  with write scope on every job; shared service accounts; admin functions in
  the same process and session as user functions.
- **Good:** deny by default with a short public list; the app's database role
  cannot alter schema or read tables it does not use; row-level security for
  tenant data; scoped, short-lived credentials (OIDC, workload identity);
  step-up authentication for admin and money movement.

## 4. Isolation

**Buys:** code execution in one place does not become control of the host or
the neighbours.

- **Evidence:** container `USER`, read-only root filesystem, dropped
  capabilities, seccomp or AppArmor profiles, `privileged`, host mounts, the
  Docker socket; resource limits; whether risky work (rendering, conversion,
  user-supplied code, AI tool calls) shares a process with secrets; systemd
  sandboxing directives; per-tenant separation.
- **Good:** non-root, read-only filesystem, `cap_drop: ALL`,
  `no-new-privileges`, default seccomp; risky parsing and any code execution in
  a separate sandbox (gVisor, Firecracker, WASM, nsjail) with no credentials
  and no network; AI agents run with the end user's permissions and a tool
  allowlist.

## 5. Network egress and segmentation

**Buys:** the single most effective control against unknown flaws in server
code. An exploit that cannot call out cannot fetch a payload, exfiltrate data,
reach the metadata service or pivot.

- **Evidence:** egress rules in Kubernetes NetworkPolicy, security groups,
  firewall or proxy config; databases and caches bound to every interface or
  published ports; instance metadata v1; flat networks where every service can
  reach every other; outbound calls to user-supplied URLs.
- **Good:** default-deny egress with an allowlist of destinations; data stores
  reachable only from the services that use them; metadata service restricted
  (IMDSv2, hop limit 1) or blocked; outbound user-driven fetches through a
  filtering proxy; mutual TLS or signed requests between services.

## 6. Exploit mitigations for native code

**Buys:** turns many memory-corruption bugs from code execution into a crash.

- **Evidence:** compiler and linker hardening in build files (stack protectors,
  fortified source, position-independent executables, full RELRO with immediate
  binding, CFI, sanitizers in test builds); fuzz targets and sanitizer jobs in CI; `unsafe`
  blocks and FFI boundaries; native extensions in otherwise memory-safe apps;
  panics or aborts on overflow.
- **Good:** hardening flags on every release build; every parser of untrusted
  input fuzzed continuously with ASan and UBSan; new parsing code written in a
  memory-safe language; allocator hardening where available.

## 7. Browser containment

**Buys:** limits what an unknown XSS or a compromised third-party script can do.

- **Evidence:** `Content-Security-Policy` (and whether it allows
  `unsafe-inline`), Trusted Types, `frame-ancestors`, cookie flags (`HttpOnly`,
  `Secure`, `SameSite`), Subresource Integrity on external scripts, COOP/COEP,
  tokens in `localStorage`, third-party scripts on pages that handle secrets.
- **Good:** strict nonce-based CSP, Trusted Types enforced, session cookies
  `HttpOnly; Secure; SameSite=Lax` or stricter, SRI and pinned versions for
  third-party code, sensitive pages free of third-party scripts.

## 8. Secrets blast radius

**Buys:** a stolen secret opens one door for a short time instead of every door
for ever.

- **Evidence:** which secrets each component can read; one key reused across
  environments or purposes; secrets in source, images, CI variables shared by
  all jobs, or client bundles; expiry and rotation; whether rotation has ever
  been done (a documented, scripted path).
- **Good:** per-service, per-environment secrets from a manager; short
  lifetimes; rotation that is automated and rehearsed; separate signing keys
  per purpose; startup that fails when a secret is missing rather than falling
  back to a default.

## 9. Data protection and recovery

**Buys:** less to steal, and a way back after destruction or ransomware.

- **Evidence:** which fields are stored at all, and which are encrypted at the
  field level; responses built from whole records; retention and deletion jobs;
  backups configured in code, whether they are immutable or offline, and
  whether a restore is ever tested; database constraints protecting invariants.
- **Good:** collect and keep the minimum; field-level encryption or
  tokenisation for the most sensitive data with keys outside the database;
  immutable backups in a separate account; restore drills on a schedule;
  constraints so corrupted writes fail.

## 10. Supply chain and patch agility

**Buys:** shrinks the window between a public advisory and your fix, and limits
what a poisoned dependency can do.

- **Evidence:** lockfiles with hashes; automated update tooling (Dependabot,
  Renovate); the age of current pins; base images pinned by digest and rebuilt
  regularly; actions pinned by commit; package setup scripts allowed; a software bill
  of materials; build provenance or signing; number of direct dependencies for
  what the app does; tests that would catch a breaking upgrade.
- **Good:** a dependency fix can ship the same day: locked and hashed
  dependencies, update pull requests merged weekly, CI that proves an upgrade
  safe, scheduled image rebuilds, SBOM published per build, package setup scripts
  disabled where the ecosystem allows.

## 11. Detection

**Buys:** an unknown attack is by definition not blocked by signature, so the
goal is to notice the behaviour: the failed attempts before success and the
actions after it.

- **Evidence:** structured security logging for authentication results,
  authorization denials, validation rejections, admin actions, money movement
  and configuration changes; whether logs leave the host; alert rules in code;
  rate anomalies; canary tokens or honey records; integrity checks on deployed
  files; audit tables.
- **Good:** security events logged with actor, action, object and result, and
  shipped off-host where the application cannot rewrite them; alerts on spikes
  in denials and validation failures, on admin actions outside change windows
  and on any touch of a canary; secrets and personal data kept out of logs.

## 12. Response

**Buys:** minutes instead of days between noticing and stopping.

- **Evidence:** feature flags or kill switches for risky features; a way to
  revoke all sessions and rotate all secrets; rollback and redeploy automation;
  a `SECURITY.md` with a contact; an incident runbook; rate-limit and WAF
  rules kept in code so a virtual patch can be shipped fast.
- **Good:** any feature can be switched off without a deploy; sessions and keys
  revocable in one step; rollback tested; a virtual-patch path (WAF rule, edge
  filter, input rule) that can block an exploit pattern while the real fix is
  written; a practised runbook naming who decides and who communicates.
