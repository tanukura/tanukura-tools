# Tanukura Key Storage & Agent Delivery Workflow (`key-keep` + `cipher-crest`)

This document maps how cryptographic keys and secrets are **stored across Windows, macOS, and Linux** (`key-keep`), **audited without secret leakage** (`cipher-crest`), and **safely passed to AI agents and child tools** without ever exposing plaintext values to the LLM context window.

---

## 1. End-to-End Storage, Governance & Redaction Workflow

```mermaid
flowchart TD
    subgraph OS["OS Key Storage Backends (key-keep)"]
        direction LR

        subgraph WIN["Windows"]
            W1["Windows Credential Manager\n(advapi32 CredWriteW / CredReadW)\nTarget: service:key"]
            W2["Per-OS AEAD Vault\n%APPDATA%/key-keep/secrets\n(ChaCha20-Poly1305 + HKDF-SHA256)"]
            W1 --> W2
        end

        subgraph MAC["macOS"]
            M1["macOS Keychain\n(security add/find-generic-password)\n-s service -a key"]
            M2["Per-OS AEAD Vault\n~/Library/Application Support/key-keep/secrets\n(chmod 0700)"]
            M1 --> M2
        end

        subgraph LIN["Linux"]
            L1["Desktop: SecretService\n(secret-tool via D-Bus)"]
            L2["Headless/VPS: systemd-creds\n$XDG_CONFIG_HOME/key-keep/credstore.encrypted/*.cred\n(TPM2/host key, --user on systemd >= 256, 0600)"]
            L3["Per-OS AEAD Vault\n$XDG_CONFIG_HOME/key-keep/secrets\n(Fail-closed: requires KEY_KEEP_MASTER_KEY)"]
            L1 --> L2 --> L3
        end

        SH["Shared Cross-App AEAD Vault (All OSes)\n$KEY_KEEP_HOME or ~/.key-keep"]
        ENV["Process Environment Fallback\n(CI auto-enabled or explicit --allow-env,\nvault_first precedence)"]
    end

    LOOKUP["KeyringVault.lookup(key)\n1. OS Native -> 2. systemd-creds -> 3. Per-OS AEAD\n4. Shared AEAD -> 5. Process Env"]

    W2 --> LOOKUP
    M2 --> LOOKUP
    L3 --> LOOKUP
    SH --> LOOKUP
    ENV --> LOOKUP

    subgraph GOV["key-keep AI Governance & Safe Delivery"]
        CHECK["Presence-Only Audit\ncheck_keys() -> CredentialStatus(key, present, source)\n(Never returns secret values)"]
        AUTH["AI Governance Gate\nauthorize_ai_credential_use()\n- ai_access: deny / read_only / plan / deploy_with_approval\n- Tenant owner_id & asset_id isolation\n- Human approval gate for mutating actions"]
        DELIV_MEM["In-Memory Child Process Injection\nephemeral_env() / key-keep exec\n(env={**os.environ, **injected}; cleared on exit)"]
        DELIV_CTR["Container / K8s Mounts\nRAM-backed tmpfs /run/secrets/KEY:ro\nor stdin -> podman/docker/kubectl"]
        DELIV_NET["Remote Delivery\nHTTPS + HMAC-SHA256 + AEAD Sealed Envelope\nor stdin -> gh / gcloud / wrangler / fly"]
        SCRUB["Log & Stderr Redaction\nredact_text() scrubs any leaked secret bytes"]
    end

    LOOKUP --> CHECK
    LOOKUP --> AUTH
    AUTH -->|"Allowed (or Human Approved)"| DELIV_MEM
    AUTH -->|"Allowed (or Human Approved)"| DELIV_CTR
    AUTH -->|"Allowed (or Human Approved)"| DELIV_NET
    DELIV_MEM --> SCRUB
    DELIV_CTR --> SCRUB
    DELIV_NET --> SCRUB

    subgraph CC["cipher-crest (Zero Storage — Read-Only Inspector & Redactor)"]
        INP["Cryptographic Inputs\nJWT / JWK / PEM / OpenSSH / Artifacts / SBOM"]
        REDACT["Automatic Private-Key & Secret Redaction\n- JWK d,p,q,dp,dq,qi,k,oth -> [REDACTED_PRIVATE_KEY_MATERIAL]\n- PEM PRIVATE KEY blocks -> Blocked & Redacted\n- OpenSSH PRIVATE KEY -> Rejected\n- JWT secret claims -> [REDACTED_BY_CIPHER_CREST]"]
        OUT["Sanitized Agent Output\nPydantic JSON Report + RFC 7638 / SHA-256 Thumbprints\n+ Optional PNG Security Crest Audit Card"]
        INP --> REDACT --> OUT
    end

    AGENT["AI Coding Agent (LLM Context Window)\nSees ONLY key presence, governance verdicts,\nredacted tool output, and sanitized audit cards"]

    CHECK --> AGENT
    AUTH -->|"Denied / Needs Approval"| AGENT
    SCRUB --> AGENT
    OUT --> AGENT
```

---

## 2. Runtime Sequence: How Agents Use Keys Without Seeing Plaintext

```mermaid
sequenceDiagram
    autonumber
    participant User as User / Operator
    participant Agent as AI Agent (LLM Context)
    participant CC as cipher-crest (Inspector)
    participant KK as key-keep (Governance & Vault)
    participant OS as OS Keystore (CredMan / Keychain / SecretService / systemd-creds)
    participant Proc as Target Subprocess / Container / Remote API

    Note over User,OS: 1. Key Storage (Human-controlled, never via CLI argv)
    User->>KK: key-keep set API_TOKEN (hidden prompt or stdin)
    KK->>OS: Write secret to native OS store + AEAD vault (fail-closed)
    OS-->>KK: Stored (ok=True, backends=[...])
    KK-->>User: StoreResult(ok=True, key="API_TOKEN")

    Note over Agent,KK: 2. Agent Presence Check (Zero Secret Exposure)
    Agent->>KK: key-keep check --keys API_TOKEN
    KK->>OS: Verify existence only
    OS-->>KK: Found in backend
    KK-->>Agent: CredentialStatus(key="API_TOKEN", present=True, source="windows-credential-manager")

    Note over Agent,Proc: 3. Governed Execution (Secret Stays Out of LLM Context)
    Agent->>KK: Request mutating action (exec / deploy / push-https)
    KK->>KK: authorize_ai_credential_use(policy, owner_id, asset_id, action)
    alt Requires Human Approval
        KK-->>Agent: AIGovernanceDecision(allowed=False, requires_approval=True)
        Agent->>User: Request approval for action
        User-->>KK: human_approved=True
    end
    KK->>OS: Lookup secret in RAM
    OS-->>KK: Plaintext secret (in-memory only)
    KK->>Proc: Inject via ephemeral child env / tmpfs /run/secrets / stdin / sealed HTTPS
    Proc-->>KK: stdout / stderr / exit code
    KK->>KK: Wipe in-memory dict + redact_text(stdout, stderr)
    KK-->>Agent: Redacted command result only

    Note over Agent,CC: 4. Cryptographic Envelope Inspection (cipher-crest)
    Agent->>CC: cipher_inspect_jwk / jwt / pem / ssh
    CC->>CC: Validate RFC/FIPS/ISO rules & redact private fields/claims
    CC-->>Agent: Sanitized JSON report + thumbprints + optional PNG Audit Card
```

---

## 3. Quick OS Storage Reference (`key-keep`)

| Platform | Primary Backend | Location / Target | Fallback Encrypted Vault |
| :--- | :--- | :--- | :--- |
| **Windows** | Windows Credential Manager (`advapi32`) | Generic Credential `service:key` (or `key@service`) | `%APPDATA%\key-keep\secrets\` (`ChaCha20-Poly1305`) |
| **macOS** | macOS Keychain (`security`) | Generic Password `-s service -a key` | `~/Library/Application Support/key-keep/secrets/` (`0700`) |
| **Linux (Desktop)** | SecretService (`secret-tool`) | D-Bus keyring (`service`, `key`) | `$XDG_CONFIG_HOME/key-keep/secrets/` (`0700`) |
| **Linux (Headless / VPS)** | `systemd-creds` (TPM2 / host key) | `$XDG_CONFIG_HOME/key-keep/credstore.encrypted/*.cred` (`0600`) | Same XDG AEAD vault (fail-closed; needs `KEY_KEEP_MASTER_KEY`) |
| **All OSes (Shared)** | Shared AEAD Vault | `$KEY_KEEP_HOME` or `~/.key-keep` (legacy `~/.savage-vault`) | Lookup order: Native → `systemd-creds` → Per-OS AEAD → Shared AEAD → Env |

> **Design Invariant:** `cipher-crest` stores **zero keys** on any OS; `key-keep` stores keys **outside repositories** and delivers them to child processes/containers in RAM or `tmpfs` so plaintext secrets never enter agent prompts or conversation logs.
