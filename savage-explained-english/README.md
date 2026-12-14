# Savage Explained English (`savage-explained-english` / `see`)

**Savage Explained English (SEE)** is a reusable **80/20 writing standard, linter, and agent tool** for websites, apps, error messages, and user guides.

**80%** of your copy uses **ASD-STE100 precision** so people know what a control does and what to do next. **20%** uses **plain human explanation** so people quickly understand *why* it helps them.

---

## When to Employ SEE (and When NOT To)

Run `see when` anytime to check whether SEE fits your task:

| Surface / Artifact | Employ SEE? | Target Split | When & Why |
| :--- | :---: | :--- | :--- |
| **Public Websites & Landing Pages** | **YES** | `80% STE / 20% Human` (`--profile web`) | Visitors decide in seconds what your product does and why they care. |
| **Interactive App UI** | **YES** | `85% STE / 15% Human` (`--profile app_ui`) | Buttons, sidebars, forms, and tooltips need instant clarity. |
| **Error Messages & Validation** | **STRICT STE** | `100% STE / 0% Fluff` (`--profile errors`) | State what happened and what to do next — zero jokes or jargon. |
| **User Docs, Help & READMEs** | **YES** | `80% STE / 20% Human` (`--profile docs`) | Pair exact steps (80%) with short mental models (20%). |
| **Transactional Emails** | **YES** | `80% STE / 20% Human` (`--profile email`) | Readers scan emails in 5 seconds; keep the action unmistakable. |
| **Terms & Privacy Pages** | **SUMMARY ONLY** | SEE Summary + Intact Legal Body | Keep legal clauses intact and place a SEE **Plain-English Summary** at the top. |
| **Creative Fiction & Dialogue** | **NO (Exempt)** | Exempt | Never flatten literary voice, rhythm, or story prose. |
| **Internal Code & Schemas** | **NO (Exempt)** | Exempt internals | Engineering terms belong in code; run SEE only on CLI help and user-facing errors. |

---

## The 7 Core SEE Rules

1. **`SEE-TERM` (One Term, One Meaning):** Enforce approved product terms from `see-glossary.json` and block synonyms.
2. **`SEE-JARGON` (Zero Leaked Engineering Terms):** Keep `database`, `payload`, `OTP`, `JSON`, `URN`, and `endpoint` out of public visitor screens.
3. **`SEE-BUZZWORD` (Plain Words):** Replace `leverage`, `utilize`, `seamlessly`, `orchestrate`, and `empower` with direct verbs.
4. **`SEE-LEN` (Short Sentences):** Keep instructions `<= 20` words and explanations `<= 25` words. Put one action per sentence.
5. **`SEE-PASSIVE` (Active Voice):** Start instructions with clear action verbs (`Enter`, `Select`, `Save`, `Check`).
6. **`SEE-NOUN-STACK` (Tight Nouns):** Limit noun clusters to 3 words max unless using an approved feature name.
7. **`SEE-ACTION` & `SEE-SPLIT`:** Make errors actionable and keep the overall page near the target 80/20 balance.

---

## Quick Start

### Install Locally

```powershell
cd C:\FABL\REPOS\TANUKURA\tanukura-tools\savage-explained-english
uv venv .venv
uv pip install --python .\.venv\Scripts\python.exe -e ".[dev]"
```

### Run CLI Commands

```powershell
# 1. Check whether SEE applies to a task
see when "updating StoryArch signup modal"
see when "writing chapter 4 fiction prose"

# 2. Initialize a project glossary (presets: default | storyarch-web | storyarch-studio)
see init C:\FABL\REPOS\storyarch-web --preset storyarch-web --print-agents

# 3. Audit a file, directory, or inline snippet
see check C:\FABL\REPOS\storyarch-web\sites\aux-demo\trivia.js --preset storyarch-web --profile web --strict
see check "Leverage our backend database payload in order to seamlessly orchestrate OTP verification." --text --preset storyarch-web

# 4. Inspect standards and profiles as JSON (for CI or agents)
see rules --json

# 5. Install Code Puppy Universal Constructor wrapper
see install-plugin
```

---

## Running Tests

```powershell
cd C:\FABL\REPOS\TANUKURA\tanukura-tools\savage-explained-english
.\.venv\Scripts\pytest.exe -v
```

## License

MIT — Copyright (C) 2026 Tanukura.
