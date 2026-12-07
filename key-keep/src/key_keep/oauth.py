"""Zero-dependency OAuth 2.0 Device Flow (RFC 8628) & Loopback PKCE (RFC 7636) for `key-keep`.

Designed specifically for human-in-the-loop agentic authentication:
- Agents initiate least-privilege OAuth consent without ever seeing user passwords, cookies, or 2FA.
- Humans approve the requested scopes in their own browser (via a short RFC 8628 code + URL or
  an ephemeral `127.0.0.1` RFC 7636 PKCE callback).
- Access and refresh tokens are written directly into `KeyringVault` (OS Credential Manager /
  Keychain / SecretService / AEAD vault) and NEVER printed to stdout or returned to agent prompts.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .store import KeyringVault
from .transport import validate_hosted_url

OAUTH_KEY_PREFIX = "OAUTH_"
_PROVIDER_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$")


class OAuthError(RuntimeError):
    """Raised when an OAuth 2.0 Device Flow, PKCE, or token refresh operation fails."""


@dataclass(frozen=True)
class OAuthScopeOption:
    """One selectable OAuth 2.0 scope with human description and least-privilege access tier."""

    scope: str
    label: str
    access: str = "read"  # "identity" | "read" | "write" | "admin"
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "scope": self.scope,
            "label": self.label,
            "access": self.access,
            "description": self.description,
        }


@dataclass(frozen=True)
class OAuthProviderSpec:
    """Endpoint specification & selectable scope catalog for an OAuth 2.0 provider."""

    id: str
    name: str
    default_flow: str  # "device" | "pkce"
    token_url: str
    device_authorization_url: str = ""
    authorization_url: str = ""
    default_scopes: tuple[str, ...] = ()
    notes: str = ""
    category: str = "dev-ai"  # "finance" | "business" | "dev-ai" | "gaming-social" | "mobile-identity"
    available_scopes: tuple[OAuthScopeOption, ...] = ()
    docs_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "default_flow": self.default_flow,
            "device_authorization_url": self.device_authorization_url,
            "authorization_url": self.authorization_url,
            "token_url": self.token_url,
            "default_scopes": list(self.default_scopes),
            "available_scopes": [s.to_dict() for s in self.available_scopes],
            "docs_url": self.docs_url,
            "notes": self.notes,
        }


OAUTH_PROVIDER_CATEGORIES: tuple[dict[str, str], ...] = (
    {"id": "finance", "label": "Finance & Banking", "description": "Payments, accounting, open banking & corporate cards"},
    {"id": "business", "label": "Business & Ops", "description": "CRM, docs, team chat, design & project tracking"},
    {"id": "dev-ai", "label": "Dev, Cloud & AI", "description": "Git repos, AI hubs, cloud infra & Android/Workspace"},
    {"id": "gaming-social", "label": "Gaming & Social", "description": "Community servers, game accounts & streaming"},
    {"id": "mobile-identity", "label": "Mobile & Identity", "description": "Apple ID / Sign in with Apple & mobile identity"},
    {"id": "custom", "label": "Discovered & Custom", "description": "Providers auto-discovered via .well-known / RFC 8414 / RFC 9728"},
)

NON_OAUTH_PLATFORMS: tuple[dict[str, str], ...] = (
    {
        "id": "steam",
        "name": "Steam",
        "category": "gaming-social",
        "auth_kind": "OpenID 2.0 + Web API Key",
        "guidance": "Steam does not offer OAuth 2.0. Store your Steam Web API Key in key-keep (`key-keep set STEAM_API_KEY`) and use OpenID 2.0 for player login.",
    },
    {
        "id": "us-banks-plaid",
        "name": "US Consumer/Business Banks (Chase, BofA, Wells, Amex, Capital One)",
        "category": "finance",
        "auth_kind": "Plaid Link / FDX Open Banking",
        "guidance": "Major US banks do not expose direct developer OAuth endpoints. Connect them through Plaid Link (FDX OAuth) or Teller, or use Stripe/QuickBooks/Xero/Ramp OAuth directly.",
    },
    {
        "id": "icloud-personal",
        "name": "Personal iCloud Drive / Mail / Calendar",
        "category": "mobile-identity",
        "auth_kind": "App-Specific Password / App Store Connect JWT",
        "guidance": "Apple Sign-In (`apple`) covers OIDC identity & your own CloudKit apps — not consumer iCloud Drive. For iCloud Mail/CalDAV store an App-Specific Password in key-keep; for iOS publishing store an App Store Connect ES256 key.",
    },
    {
        "id": "shopify",
        "name": "Shopify Store Admin",
        "category": "finance",
        "auth_kind": "Per-Store OAuth 2.0",
        "guidance": "Shopify uses store-specific endpoints (`https://<shop>.myshopify.com/admin/oauth/authorize` & `/access_token`). Set custom URLs via `/t oauth login shopify --auth-url ... --token-url ...`.",
    },
)


OAUTH_PROVIDERS: dict[str, OAuthProviderSpec] = {
    "apple": OAuthProviderSpec(
        id="apple",
        name="Apple (Sign in with Apple / iOS)",
        category="mobile-identity",
        default_flow="pkce",
        authorization_url="https://appleid.apple.com/auth/authorize",
        token_url="https://appleid.apple.com/auth/token",
        default_scopes=("name", "email"),
        available_scopes=(
            OAuthScopeOption("name", "Full Name", "identity", "User display name (returned on first sign-in)"),
            OAuthScopeOption("email", "Email Address", "identity", "Verified or Hide My Email relay address"),
        ),
        docs_url="https://developer.apple.com/documentation/sign_in_with_apple",
        notes="OIDC identity for iOS/macOS/Web & CloudKit apps. Personal iCloud Drive/Mail are not OAuth 2.0.",
    ),
    "atlassian": OAuthProviderSpec(
        id="atlassian",
        name="Atlassian (Jira / Confluence)",
        category="business",
        default_flow="pkce",
        authorization_url="https://auth.atlassian.com/authorize",
        token_url="https://auth.atlassian.com/oauth/token",
        default_scopes=("read:jira-work", "read:jira-user", "offline_access"),
        available_scopes=(
            OAuthScopeOption("read:jira-user", "Read Jira Users", "identity", "Read user profile & account IDs"),
            OAuthScopeOption("read:jira-work", "Read Jira Issues", "read", "Read projects, issues, comments & sprints"),
            OAuthScopeOption("write:jira-work", "Write Jira Issues", "write", "Create and update issues & transitions"),
            OAuthScopeOption("read:confluence-content.all", "Read Confluence", "read", "Read Confluence spaces and pages"),
            OAuthScopeOption("write:confluence-content", "Write Confluence", "write", "Create and edit Confluence pages"),
            OAuthScopeOption("offline_access", "Refresh Token", "read", "Maintain long-lived refresh token"),
        ),
        docs_url="https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/",
        notes="OAuth 2.0 (3LO) for Jira & Confluence Cloud.",
    ),
    "battlenet": OAuthProviderSpec(
        id="battlenet",
        name="Battle.net (Blizzard)",
        category="gaming-social",
        default_flow="pkce",
        authorization_url="https://oauth.battle.net/authorize",
        token_url="https://oauth.battle.net/token",
        default_scopes=("openid",),
        available_scopes=(
            OAuthScopeOption("openid", "BattleTag Identity", "identity", "Sign in and read BattleTag / account ID"),
            OAuthScopeOption("wow.profile", "WoW Profile", "read", "Read World of Warcraft characters & mounts"),
            OAuthScopeOption("sc2.profile", "StarCraft II Profile", "read", "Read SC2 ladder & career stats"),
            OAuthScopeOption("d3.profile", "Diablo III Profile", "read", "Read D3 heroes & progression"),
        ),
        docs_url="https://develop.battle.net/documentation/guides/using-oauth",
        notes="Blizzard Battle.net OAuth 2.0 Authorization Code flow.",
    ),
    "cloudflare": OAuthProviderSpec(
        id="cloudflare",
        name="Cloudflare",
        category="dev-ai",
        default_flow="pkce",
        authorization_url="https://dash.cloudflare.com/oauth2/auth",
        token_url="https://dash.cloudflare.com/oauth2/token",
        default_scopes=("account:read", "zone:read"),
        available_scopes=(
            OAuthScopeOption("account:read", "Read Account", "read", "Read Cloudflare account metadata"),
            OAuthScopeOption("zone:read", "Read Zones & DNS", "read", "Inspect domains and DNS records"),
            OAuthScopeOption("workers_scripts:write", "Deploy Workers", "write", "Create & update Cloudflare Workers"),
            OAuthScopeOption("pages:write", "Deploy Pages", "write", "Publish Cloudflare Pages builds"),
            OAuthScopeOption("offline_access", "Refresh Token", "read", "Issue refresh token for unattended renewal"),
        ),
        docs_url="https://developers.cloudflare.com/fundamentals/api/",
        notes="RFC 7636 Loopback PKCE for Cloudflare Workers / Pages / DNS.",
    ),
    "discord": OAuthProviderSpec(
        id="discord",
        name="Discord",
        category="gaming-social",
        default_flow="pkce",
        authorization_url="https://discord.com/oauth2/authorize",
        token_url="https://discord.com/api/oauth2/token",
        default_scopes=("identify",),
        available_scopes=(
            OAuthScopeOption("identify", "User Identity", "identity", "Read username, avatar & user ID"),
            OAuthScopeOption("email", "Email Address", "identity", "Read account email address"),
            OAuthScopeOption("guilds", "Server List", "read", "List Discord servers the user belongs to"),
            OAuthScopeOption("guilds.members.read", "Server Roles", "read", "Read user roles/nickname in servers"),
            OAuthScopeOption("webhook.incoming", "Incoming Webhook", "write", "Create a channel webhook for notifications"),
            OAuthScopeOption("bot", "Add Bot", "admin", "Authorize a bot into a selected server"),
        ),
        docs_url="https://discord.com/developers/docs/topics/oauth2",
        notes="Discord OAuth 2.0 + PKCE for community ops, webhooks & server tooling.",
    ),
    "epic": OAuthProviderSpec(
        id="epic",
        name="Epic Games",
        category="gaming-social",
        default_flow="pkce",
        authorization_url="https://www.epicgames.com/id/authorize",
        token_url="https://api.epicgames.dev/epic/oauth/v2/token",
        default_scopes=("basic_profile",),
        available_scopes=(
            OAuthScopeOption("basic_profile", "Basic Profile", "identity", "Display name & Epic Account ID"),
            OAuthScopeOption("friends_list", "Friends List", "read", "Read Epic friends roster"),
            OAuthScopeOption("presence", "Online Presence", "read", "Read online/in-game status"),
            OAuthScopeOption("country", "Country Region", "read", "Read account country code"),
        ),
        docs_url="https://dev.epicgames.com/docs/web-api-ref/authentication",
        notes="Epic Account Services (EAS) OAuth 2.0.",
    ),
    "figma": OAuthProviderSpec(
        id="figma",
        name="Figma",
        category="business",
        default_flow="pkce",
        authorization_url="https://www.figma.com/oauth",
        token_url="https://api.figma.com/v1/oauth/token",
        default_scopes=("file_content:read", "file_comments:read"),
        available_scopes=(
            OAuthScopeOption("file_content:read", "Read Design Files", "read", "Read frames, components, SVGs & tokens"),
            OAuthScopeOption("file_comments:read", "Read Comments", "read", "Read design review comments"),
            OAuthScopeOption("file_comments:write", "Post Comments", "write", "Reply to and post design comments"),
            OAuthScopeOption("projects:read", "Read Projects", "read", "List team projects & files"),
        ),
        docs_url="https://www.figma.com/developers/api#oauth2",
        notes="Figma OAuth 2.0 for pulling design tokens, SVGs & review comments.",
    ),
    "github": OAuthProviderSpec(
        id="github",
        name="GitHub",
        category="dev-ai",
        default_flow="device",
        device_authorization_url="https://github.com/login/device/code",
        authorization_url="https://github.com/login/oauth/authorize",
        token_url="https://github.com/login/oauth/access_token",
        default_scopes=("read:user",),
        available_scopes=(
            OAuthScopeOption("read:user", "Read User Profile", "identity", "Read GitHub username & public profile"),
            OAuthScopeOption("user:email", "Read Email", "identity", "Read private account email addresses"),
            OAuthScopeOption("public_repo", "Public Repos", "write", "Read/write public repositories & PRs"),
            OAuthScopeOption("repo", "Full Private Repos", "write", "Full access to private repositories, issues & PRs"),
            OAuthScopeOption("read:org", "Read Orgs", "read", "Read organization & team membership"),
            OAuthScopeOption("workflow", "GitHub Actions", "write", "Update GitHub Actions workflow files"),
            OAuthScopeOption("gist", "Gists", "write", "Create and edit Gists"),
        ),
        docs_url="https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps",
        notes="RFC 8628 Device Flow (requires a GitHub OAuth App or GitHub App client_id).",
    ),
    "gitlab": OAuthProviderSpec(
        id="gitlab",
        name="GitLab",
        category="dev-ai",
        default_flow="pkce",
        authorization_url="https://gitlab.com/oauth/authorize",
        token_url="https://gitlab.com/oauth/token",
        default_scopes=("read_user", "read_api"),
        available_scopes=(
            OAuthScopeOption("read_user", "Read User", "identity", "Read user profile & email"),
            OAuthScopeOption("read_api", "Read API", "read", "Read-only access to projects, MRs & pipelines"),
            OAuthScopeOption("read_repository", "Read Repos", "read", "Clone/fetch repositories"),
            OAuthScopeOption("write_repository", "Write Repos", "write", "Push commits to repositories"),
            OAuthScopeOption("api", "Full API", "admin", "Full read/write access to GitLab API"),
        ),
        docs_url="https://docs.gitlab.com/ee/api/oauth2.html",
        notes="GitLab OAuth 2.0 + PKCE (override URLs for self-hosted GitLab).",
    ),
    "google": OAuthProviderSpec(
        id="google",
        name="Google (Android Play / GCP / Workspace)",
        category="dev-ai",
        default_flow="pkce",
        device_authorization_url="https://oauth2.googleapis.com/device/code",
        authorization_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        default_scopes=("openid", "email"),
        available_scopes=(
            OAuthScopeOption("openid", "OpenID Identity", "identity", "Authenticate Google account identity"),
            OAuthScopeOption("email", "Email Address", "identity", "Read account email address"),
            OAuthScopeOption("profile", "Basic Profile", "identity", "Read name and avatar"),
            OAuthScopeOption("https://www.googleapis.com/auth/androidpublisher", "Android / Google Play", "write", "Manage Android releases, tracks & Play Console"),
            OAuthScopeOption("https://www.googleapis.com/auth/gmail.readonly", "Gmail Read-Only", "read", "Read inbox messages & search threads"),
            OAuthScopeOption("https://www.googleapis.com/auth/drive.readonly", "Google Drive Read-Only", "read", "Read files and Docs/Sheets metadata"),
            OAuthScopeOption("https://www.googleapis.com/auth/calendar.readonly", "Calendar Read-Only", "read", "Read calendar events & schedules"),
            OAuthScopeOption("https://www.googleapis.com/auth/cloud-platform", "GCP Full Cloud", "admin", "Full Google Cloud Platform API access"),
        ),
        docs_url="https://developers.google.com/identity/protocols/oauth2",
        notes="Covers Android/Google Play Console, Workspace (Gmail/Drive/Calendar) & GCP via RFC 7636 PKCE.",
    ),
    "hubspot": OAuthProviderSpec(
        id="hubspot",
        name="HubSpot CRM",
        category="business",
        default_flow="pkce",
        authorization_url="https://app.hubspot.com/oauth/authorize",
        token_url="https://api.hubapi.com/oauth/v1/token",
        default_scopes=("crm.objects.contacts.read", "crm.objects.deals.read"),
        available_scopes=(
            OAuthScopeOption("crm.objects.contacts.read", "Read Contacts", "read", "Read CRM contacts & leads"),
            OAuthScopeOption("crm.objects.contacts.write", "Write Contacts", "write", "Create & update CRM contacts"),
            OAuthScopeOption("crm.objects.companies.read", "Read Companies", "read", "Read account/company records"),
            OAuthScopeOption("crm.objects.deals.read", "Read Deals", "read", "Read sales pipeline & deal stages"),
            OAuthScopeOption("crm.objects.deals.write", "Write Deals", "write", "Update sales pipeline & deal stages"),
        ),
        docs_url="https://developers.hubspot.com/docs/api/oauth-quickstart-guide",
        notes="HubSpot CRM OAuth 2.0 for agentic lead/deal pipeline workflows.",
    ),
    "huggingface": OAuthProviderSpec(
        id="huggingface",
        name="Hugging Face Hub",
        category="dev-ai",
        default_flow="pkce",
        authorization_url="https://huggingface.co/oauth/authorize",
        token_url="https://huggingface.co/oauth/token",
        default_scopes=("openid", "profile", "read-repos"),
        available_scopes=(
            OAuthScopeOption("openid", "OpenID Identity", "identity", "Verify Hugging Face user identity"),
            OAuthScopeOption("profile", "Profile Info", "identity", "Read HF username & avatar"),
            OAuthScopeOption("email", "Email Address", "identity", "Read account email address"),
            OAuthScopeOption("read-repos", "Read Gated Models", "read", "Download private & gated ComfyUI/GGUF/Safetensors repos"),
            OAuthScopeOption("write-repos", "Push Models/Datasets", "write", "Upload checkpoints, LoRAs & datasets"),
            OAuthScopeOption("manage-repos", "Manage Repos", "admin", "Create/delete repos & change visibility"),
            OAuthScopeOption("inference-api", "Inference API", "write", "Invoke serverless HF Inference endpoints"),
        ),
        docs_url="https://huggingface.co/docs/hub/oauth",
        notes="OAuth 2.0 + PKCE for gated model downloads (ComfyUI/LoRA/GGUF) & HF Hub.",
    ),
    "linear": OAuthProviderSpec(
        id="linear",
        name="Linear",
        category="dev-ai",
        default_flow="pkce",
        authorization_url="https://linear.app/oauth/authorize",
        token_url="https://api.linear.app/oauth/token",
        default_scopes=("read",),
        available_scopes=(
            OAuthScopeOption("read", "Read Workspace", "read", "Read issues, projects, cycles & roadmaps"),
            OAuthScopeOption("write", "Write Workspace", "write", "Update issues, labels & states"),
            OAuthScopeOption("issues:create", "Create Issues", "write", "Create new issues without full write"),
            OAuthScopeOption("comments:create", "Create Comments", "write", "Post progress comments on issues"),
        ),
        docs_url="https://developers.linear.app/docs/oauth/authentication",
        notes="RFC 7636 Loopback PKCE for Linear issue tracking.",
    ),
    "microsoft": OAuthProviderSpec(
        id="microsoft",
        name="Microsoft Entra / 365 / Graph",
        category="dev-ai",
        default_flow="device",
        device_authorization_url="https://login.microsoftonline.com/common/oauth2/v2.0/devicecode",
        authorization_url="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
        default_scopes=("openid", "profile", "offline_access", "User.Read"),
        available_scopes=(
            OAuthScopeOption("openid", "OpenID Identity", "identity", "Sign in via Microsoft Entra ID"),
            OAuthScopeOption("profile", "Basic Profile", "identity", "Read display name & tenant info"),
            OAuthScopeOption("offline_access", "Refresh Token", "read", "Keep connection refreshed automatically"),
            OAuthScopeOption("User.Read", "Read Profile", "identity", "Read signed-in user via Graph"),
            OAuthScopeOption("Mail.Read", "Read Outlook Mail", "read", "Read inbox messages via Graph API"),
            OAuthScopeOption("Calendars.Read", "Read Calendars", "read", "Read Outlook meetings & availability"),
            OAuthScopeOption("Files.Read", "Read OneDrive Files", "read", "Read-only access to OneDrive files"),
        ),
        docs_url="https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code",
        notes="RFC 8628 Device Flow for Microsoft 365 / Outlook / Graph APIs.",
    ),
    "notion": OAuthProviderSpec(
        id="notion",
        name="Notion",
        category="business",
        default_flow="pkce",
        authorization_url="https://api.notion.com/v1/oauth/authorize",
        token_url="https://api.notion.com/v1/oauth/token",
        default_scopes=(),
        available_scopes=(),
        docs_url="https://developers.notion.com/docs/authorization",
        notes="Notion OAuth 2.0 (page & database capabilities are chosen visually in Notion's consent screen).",
    ),
    "paypal": OAuthProviderSpec(
        id="paypal",
        name="PayPal",
        category="finance",
        default_flow="pkce",
        authorization_url="https://www.paypal.com/signin/authorize",
        token_url="https://api-m.paypal.com/v1/oauth2/token",
        default_scopes=("openid", "email"),
        available_scopes=(
            OAuthScopeOption("openid", "PayPal Identity", "identity", "Authenticate merchant/account ID"),
            OAuthScopeOption("profile", "Account Profile", "identity", "Read account holder name"),
            OAuthScopeOption("email", "Email Address", "identity", "Read verified account email"),
            OAuthScopeOption("https://uri.paypal.com/services/invoicing", "Invoicing", "write", "Create, send & check PayPal invoices"),
        ),
        docs_url="https://developer.paypal.com/api/rest/authentication/",
        notes="PayPal OAuth 2.0 for merchant identity & invoicing.",
    ),
    "quickbooks": OAuthProviderSpec(
        id="quickbooks",
        name="QuickBooks Online (Intuit)",
        category="finance",
        default_flow="pkce",
        authorization_url="https://appcenter.intuit.com/connect/oauth2",
        token_url="https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer",
        default_scopes=("com.intuit.quickbooks.accounting", "openid", "email"),
        available_scopes=(
            OAuthScopeOption("openid", "OpenID Identity", "identity", "Authenticate Intuit user identity"),
            OAuthScopeOption("email", "Email Address", "identity", "Read Intuit account email"),
            OAuthScopeOption("com.intuit.quickbooks.accounting", "Accounting Ledger", "write", "Read/write invoices, bills, P&L & accounts"),
            OAuthScopeOption("com.intuit.quickbooks.payment", "Payments", "write", "Process & inspect QuickBooks Payments"),
        ),
        docs_url="https://developer.intuit.com/app/developer/qbo/docs/develop/authentication-and-authorization/oauth-2.0",
        notes="Intuit QuickBooks Online OAuth 2.0 for business bookkeeping, invoices & P&L.",
    ),
    "ramp": OAuthProviderSpec(
        id="ramp",
        name="Ramp (Business Banking & Cards)",
        category="finance",
        default_flow="pkce",
        authorization_url="https://app.ramp.com/v1/authorize",
        token_url="https://api.ramp.com/developer/v1/token",
        default_scopes=("transactions:read", "cards:read", "bills:read"),
        available_scopes=(
            OAuthScopeOption("transactions:read", "Read Transactions", "read", "Read corporate card spend & receipts"),
            OAuthScopeOption("cards:read", "Read Cards", "read", "Inspect active virtual/physical cards & limits"),
            OAuthScopeOption("bills:read", "Read Bills / AP", "read", "Read vendor bills & AP schedule"),
            OAuthScopeOption("reimbursements:read", "Read Reimbursements", "read", "Read employee expense reimbursements"),
            OAuthScopeOption("accounting:read", "Read Accounting Sync", "read", "Read GL coding & accounting exports"),
            OAuthScopeOption("bills:write", "Draft/Pay Bills", "write", "Create or update vendor AP bills"),
        ),
        docs_url="https://docs.ramp.com/developer-api/v1/authorization",
        notes="Direct business finance OAuth 2.0 (defaults to read-only least-privilege scopes).",
    ),
    "slack": OAuthProviderSpec(
        id="slack",
        name="Slack",
        category="business",
        default_flow="pkce",
        authorization_url="https://slack.com/oauth/v2/authorize",
        token_url="https://slack.com/api/oauth.v2.access",
        default_scopes=("channels:read", "users:read"),
        available_scopes=(
            OAuthScopeOption("channels:read", "Read Public Channels", "read", "List public channels & topics"),
            OAuthScopeOption("channels:history", "Read Channel Messages", "read", "Read message history in joined channels"),
            OAuthScopeOption("users:read", "Read Users", "identity", "List workspace members & profiles"),
            OAuthScopeOption("chat:write", "Post Messages", "write", "Send messages & status updates to channels"),
            OAuthScopeOption("files:read", "Read Files", "read", "Read uploaded workspace files"),
        ),
        docs_url="https://api.slack.com/authentication/oauth-v2",
        notes="Slack OAuth 2.0 v2 for business alerts, channel summaries & agent notifications.",
    ),
    "stripe": OAuthProviderSpec(
        id="stripe",
        name="Stripe Connect",
        category="finance",
        default_flow="pkce",
        authorization_url="https://connect.stripe.com/oauth/authorize",
        token_url="https://connect.stripe.com/oauth/token",
        default_scopes=("read_only",),
        available_scopes=(
            OAuthScopeOption("read_only", "Read-Only (Recommended)", "read", "Read charges, payouts, subscriptions, customers & invoices"),
            OAuthScopeOption("read_write", "Read & Write (Elevated)", "write", "Create invoices, refunds, customers & modify billing"),
        ),
        docs_url="https://docs.stripe.com/connect/oauth-reference",
        notes="Stripe Connect OAuth 2.0 — defaults to `read_only` for safe agentic revenue/payout auditing.",
    ),
    "truelayer": OAuthProviderSpec(
        id="truelayer",
        name="TrueLayer (UK/EU Open Banking)",
        category="finance",
        default_flow="pkce",
        authorization_url="https://auth.truelayer.com/",
        token_url="https://auth.truelayer.com/connect/token",
        default_scopes=("info", "accounts", "balance", "transactions", "offline_access"),
        available_scopes=(
            OAuthScopeOption("info", "Account Holder Info", "identity", "Read bank account holder identity"),
            OAuthScopeOption("accounts", "Bank Accounts", "read", "List connected checking/savings accounts"),
            OAuthScopeOption("balance", "Balances", "read", "Read real-time available & current balances"),
            OAuthScopeOption("transactions", "Transactions", "read", "Read bank statement transactions"),
            OAuthScopeOption("cards", "Credit Cards", "read", "Read card balances & transactions"),
            OAuthScopeOption("offline_access", "Refresh Token", "read", "Keep read-only banking feed refreshed"),
        ),
        docs_url="https://docs.truelayer.com/docs/data-api-basics",
        notes="PSD2 Open Banking OAuth 2.0 for UK & EU banks (read-only data scopes).",
    ),
    "twitch": OAuthProviderSpec(
        id="twitch",
        name="Twitch",
        category="gaming-social",
        default_flow="device",
        device_authorization_url="https://id.twitch.tv/oauth2/device",
        authorization_url="https://id.twitch.tv/oauth2/authorize",
        token_url="https://id.twitch.tv/oauth2/token",
        default_scopes=("user:read:email",),
        available_scopes=(
            OAuthScopeOption("user:read:email", "User Email", "identity", "Read streamer/viewer account email"),
            OAuthScopeOption("channel:read:subscriptions", "Read Subscribers", "read", "Read channel subscriber list"),
            OAuthScopeOption("chat:read", "Read Chat", "read", "Read live Twitch channel chat"),
            OAuthScopeOption("chat:edit", "Send Chat", "write", "Send messages to Twitch chat"),
        ),
        docs_url="https://dev.twitch.tv/docs/authentication/getting-tokens-oauth/",
        notes="Twitch RFC 8628 Device Flow & PKCE for creator/streaming workflows.",
    ),
    "xero": OAuthProviderSpec(
        id="xero",
        name="Xero Accounting",
        category="finance",
        default_flow="pkce",
        authorization_url="https://login.xero.com/identity/connect/authorize",
        token_url="https://identity.xero.com/connect/token",
        default_scopes=("openid", "offline_access", "accounting.transactions.read", "accounting.reports.read"),
        available_scopes=(
            OAuthScopeOption("openid", "OpenID Identity", "identity", "Authenticate Xero user identity"),
            OAuthScopeOption("offline_access", "Refresh Token", "read", "Maintain automatic token renewal"),
            OAuthScopeOption("accounting.transactions.read", "Read Transactions", "read", "Read invoices, bills & bank transactions"),
            OAuthScopeOption("accounting.reports.read", "Read Financial Reports", "read", "Read P&L, balance sheet & cashflow reports"),
            OAuthScopeOption("accounting.contacts.read", "Read Contacts", "read", "Read customers & suppliers"),
            OAuthScopeOption("accounting.transactions", "Write Transactions", "write", "Create/edit invoices, bills & bank entries"),
        ),
        docs_url="https://developer.xero.com/documentation/guides/oauth2/pkce-flow/",
        notes="Xero OAuth 2.0 + PKCE for accounting, cashflow reports & invoices (read-only defaults).",
    ),
}


@dataclass(frozen=True)
class DeviceAuthorization:
    """RFC 8628 §3.2 device authorization response handed to the user."""

    provider: str
    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: str = ""
    expires_in: int = 900
    interval: int = 5
    copied_to_clipboard: bool = False

    def public_dict(self) -> dict[str, Any]:
        """Return safe user-facing instructions (omits private `device_code`)."""
        return {
            "provider": self.provider,
            "user_code": self.user_code,
            "verification_uri": self.verification_uri,
            "verification_uri_complete": self.verification_uri_complete,
            "expires_in": self.expires_in,
            "interval": self.interval,
            "copied_to_clipboard": self.copied_to_clipboard,
        }


@dataclass(frozen=True)
class OAuthTokenStatus:
    """Redacted metadata about an OAuth connection stored in `KeyringVault` (never holds raw tokens)."""

    ok: bool
    provider: str
    key_name: str
    present: bool
    flow: str = ""
    token_type: str = "Bearer"
    scopes: tuple[str, ...] = ()
    client_id: str = ""
    token_url: str = ""
    has_refresh_token: bool = False
    obtained_at: str = ""
    expires_at: str = ""
    expired: bool = False
    storage_backend: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "provider": self.provider,
            "key_name": self.key_name,
            "present": self.present,
            "flow": self.flow,
            "token_type": self.token_type,
            "scopes": list(self.scopes),
            "client_id": self.client_id,
            "token_url": self.token_url,
            "has_refresh_token": self.has_refresh_token,
            "obtained_at": self.obtained_at,
            "expires_at": self.expires_at,
            "expired": self.expired,
            "storage_backend": self.storage_backend,
        }


def make_oauth_key_name(provider: str) -> str:
    """Normalize a provider ID to its canonical vault key (`OAUTH_<PROVIDER>`)."""
    raw = (provider or "").strip()
    if not _PROVIDER_RE.match(raw):
        raise ValueError(
            f"Invalid OAuth provider ID {provider!r}; use 1..48 chars of [A-Za-z0-9_-]."
        )
    return f"{OAUTH_KEY_PREFIX}{raw.upper().replace('-', '_')}"


def resolve_oauth_provider(
    provider: str,
    *,
    device_url: str = "",
    auth_url: str = "",
    token_url: str = "",
    config_path: Path | None = None,
) -> OAuthProviderSpec:
    """Resolve a built-in provider preset, saved discovered provider, or custom provider spec."""
    pid = (provider or "").strip().lower()
    base = OAUTH_PROVIDERS.get(pid)
    if base is not None:
        return OAuthProviderSpec(
            id=base.id,
            name=base.name,
            category=base.category,
            default_flow=base.default_flow,
            device_authorization_url=device_url or base.device_authorization_url,
            authorization_url=auth_url or base.authorization_url,
            token_url=token_url or base.token_url,
            default_scopes=base.default_scopes,
            available_scopes=base.available_scopes,
            docs_url=base.docs_url,
            notes=base.notes,
        )
    saved = load_oauth_profiles(config_path).get(pid, {})
    eff_token = token_url or str(saved.get("token_url") or "").strip()
    eff_auth = auth_url or str(saved.get("authorization_url") or "").strip()
    eff_dev = device_url or str(saved.get("device_authorization_url") or "").strip()
    if not eff_token:
        known = ", ".join(sorted(OAUTH_PROVIDERS))
        raise OAuthError(
            f"Unknown OAuth provider {provider!r}. Known presets: {known}. "
            "Discover any domain with `/t oauth discover <domain> --save`, or pass --token-url and --device-url/--auth-url."
        )
    default_flow = str(saved.get("flow") or ("device" if eff_dev and not eff_auth else "pkce")).strip().lower()
    if default_flow not in ("device", "pkce"):
        default_flow = "device" if eff_dev and not eff_auth else "pkce"
    saved_scopes = tuple(str(s).strip() for s in (saved.get("scopes") or []) if str(s).strip())
    return OAuthProviderSpec(
        id=pid,
        name=str(saved.get("name") or provider).strip(),
        category=str(saved.get("category") or "custom").strip(),
        default_flow=default_flow,
        device_authorization_url=eff_dev,
        authorization_url=eff_auth,
        token_url=eff_token,
        default_scopes=saved_scopes,
        notes=str(saved.get("notes") or "Discovered custom OAuth 2.0 provider.").strip(),
    )


def _validate_oauth_endpoint(url: str, label: str, *, allow_localhost: bool = False) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise OAuthError(f"Missing required OAuth endpoint: {label}.")
    validate_hosted_url(cleaned, allow_insecure_local=allow_localhost)
    return cleaned


def _http_post_form(
    url: str,
    form_data: dict[str, str],
    *,
    timeout_s: float = 20.0,
    allow_localhost: bool = False,
) -> tuple[int, dict[str, Any]]:
    """POST `application/x-www-form-urlencoded` and parse JSON or query-encoded response."""
    _validate_oauth_endpoint(url, "OAuth endpoint", allow_localhost=allow_localhost)
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "tanukura-key-keep-oauth/0.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200))
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        body = exc.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        raise OAuthError(f"OAuth HTTP request to {url} failed: {exc.reason}") from exc

    body_s = body.strip()
    if not body_s:
        return status, {}
    try:
        parsed = json.loads(body_s)
        if isinstance(parsed, dict):
            return status, parsed
    except ValueError:
        pass
    # GitHub and some legacy OAuth endpoints may return form-urlencoded bodies
    qs = urllib.parse.parse_qs(body_s, keep_blank_values=False)
    if qs:
        return status, {k: v[0] if len(v) == 1 else v for k, v in qs.items()}
    return status, {"raw": body_s[:240]}


def copy_code_to_clipboard(code: str) -> bool:
    """Best-effort OS clipboard copy for one-time RFC 8628 user codes (never fails login)."""
    if not code:
        return False
    cmd: list[str] | None = None
    if os.name == "nt":
        cmd = ["clip"]
    elif shutil.which("termux-clipboard-set"):
        cmd = ["termux-clipboard-set"]
    elif shutil.which("pbcopy"):
        cmd = ["pbcopy"]
    elif shutil.which("wl-copy"):
        cmd = ["wl-copy"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "clipboard"]
    if cmd is None:
        return False
    try:
        proc = subprocess.run(
            cmd,
            input=code.encode("utf-8"),
            capture_output=True,
            timeout=3,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 `(code_verifier, S256 code_challenge)` pair."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _build_token_record(
    *,
    provider: str,
    flow: str,
    client_id: str,
    token_url: str,
    payload: dict[str, Any],
    fallback_scopes: Sequence[str] = (),
    existing_refresh_token: str = "",
) -> dict[str, Any]:
    access_token = str(payload.get("access_token") or "").strip()
    if not access_token:
        err = payload.get("error_description") or payload.get("error") or "Missing access_token in response"
        raise OAuthError(f"OAuth token exchange failed: {err}")

    now_ts = time.time()
    expires_in_raw = payload.get("expires_in")
    expires_at_ts: float | None = None
    if expires_in_raw is not None:
        with contextlib.suppress(TypeError, ValueError):
            secs = float(expires_in_raw)
            if secs > 0:
                expires_at_ts = now_ts + secs

    scope_raw = str(payload.get("scope") or "").strip()
    scopes = [s for s in re.split(r"[\s,]+", scope_raw) if s] if scope_raw else list(fallback_scopes)

    refresh_token = str(payload.get("refresh_token") or existing_refresh_token or "").strip()
    return {
        "schema": "key_keep.oauth_token/v1",
        "provider": provider.lower(),
        "flow": flow,
        "client_id": client_id,
        "token_url": token_url,
        "token_type": str(payload.get("token_type") or "Bearer"),
        "access_token": access_token,
        "refresh_token": refresh_token,
        "scopes": scopes,
        "obtained_at": datetime.fromtimestamp(now_ts, tz=UTC).isoformat(),
        "expires_at": datetime.fromtimestamp(expires_at_ts, tz=UTC).isoformat() if expires_at_ts else "",
        "expires_at_epoch": expires_at_ts or 0.0,
    }


def _record_to_status(
    provider: str,
    key_name: str,
    record: dict[str, Any] | None,
    *,
    storage_backend: str = "",
) -> OAuthTokenStatus:
    if not record:
        return OAuthTokenStatus(
            ok=True,
            provider=provider.lower(),
            key_name=key_name,
            present=False,
        )
    exp_epoch = float(record.get("expires_at_epoch") or 0.0)
    expired = bool(exp_epoch > 0.0 and time.time() >= exp_epoch)
    return OAuthTokenStatus(
        ok=True,
        provider=str(record.get("provider") or provider.lower()),
        key_name=key_name,
        present=True,
        flow=str(record.get("flow") or ""),
        token_type=str(record.get("token_type") or "Bearer"),
        scopes=tuple(str(s) for s in (record.get("scopes") or ())),
        client_id=str(record.get("client_id") or ""),
        token_url=str(record.get("token_url") or ""),
        has_refresh_token=bool(record.get("refresh_token")),
        obtained_at=str(record.get("obtained_at") or ""),
        expires_at=str(record.get("expires_at") or ""),
        expired=expired,
        storage_backend=storage_backend,
    )


def _store_oauth_record(
    store: KeyringVault,
    provider: str,
    record: dict[str, Any],
    *,
    share_globally: bool = False,
) -> OAuthTokenStatus:
    key_name = make_oauth_key_name(provider)
    res = store.set(key_name, json.dumps(record, separators=(",", ":")), share_globally=share_globally)
    backend_label = ",".join(res.backends) if getattr(res, "backends", None) else ""
    return _record_to_status(provider, key_name, record, storage_backend=backend_label)


def _load_oauth_record(store: KeyringVault, provider: str) -> tuple[str, dict[str, Any] | None, str]:
    key_name = make_oauth_key_name(provider)
    lookup = store.lookup(key_name)
    if not lookup.found or not lookup.value:
        return key_name, None, ""
    try:
        parsed = json.loads(lookup.value)
    except ValueError:
        return key_name, None, lookup.source
    return key_name, (parsed if isinstance(parsed, dict) else None), lookup.source


def start_device_flow(
    provider: str,
    client_id: str,
    *,
    scopes: Sequence[str] = (),
    device_url: str = "",
    token_url: str = "",
    copy_clipboard: bool = True,
    allow_localhost: bool = False,
    timeout_s: float = 20.0,
) -> DeviceAuthorization:
    """RFC 8628 §3.1–3.2: request a one-time user code and verification URL."""
    spec = resolve_oauth_provider(provider, device_url=device_url, token_url=token_url)
    dev_ep = _validate_oauth_endpoint(
        spec.device_authorization_url,
        f"device_authorization_url for {spec.id}",
        allow_localhost=allow_localhost,
    )
    eff_scopes = list(scopes) if scopes else list(spec.default_scopes)
    form: dict[str, str] = {"client_id": client_id}
    if eff_scopes:
        form["scope"] = " ".join(eff_scopes)

    status, payload = _http_post_form(dev_ep, form, timeout_s=timeout_s, allow_localhost=allow_localhost)
    if status >= 400 or "error" in payload:
        msg = payload.get("error_description") or payload.get("error") or f"HTTP {status}"
        raise OAuthError(f"Device authorization failed for {spec.id}: {msg}")

    device_code = str(payload.get("device_code") or "").strip()
    user_code = str(payload.get("user_code") or "").strip()
    verification_uri = str(payload.get("verification_uri") or payload.get("verification_url") or "").strip()
    verification_uri_complete = str(payload.get("verification_uri_complete") or "").strip()
    if not device_code or not user_code or not verification_uri:
        raise OAuthError(f"Incomplete RFC 8628 response from {dev_ep}: missing device_code/user_code/verification_uri.")

    copied = copy_code_to_clipboard(user_code) if copy_clipboard else False
    return DeviceAuthorization(
        provider=spec.id,
        device_code=device_code,
        user_code=user_code,
        verification_uri=verification_uri,
        verification_uri_complete=verification_uri_complete,
        expires_in=int(payload.get("expires_in") or 900),
        interval=max(1, int(payload.get("interval") or 5)),
        copied_to_clipboard=copied,
    )


def poll_device_token(
    auth: DeviceAuthorization,
    client_id: str,
    *,
    store: KeyringVault,
    token_url: str = "",
    scopes: Sequence[str] = (),
    share_globally: bool = False,
    allow_localhost: bool = False,
    timeout_s: float | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> OAuthTokenStatus:
    """RFC 8628 §3.4–3.5: poll token endpoint until approved and persist directly to `KeyringVault`."""
    spec = resolve_oauth_provider(auth.provider, token_url=token_url)
    tok_ep = _validate_oauth_endpoint(spec.token_url, f"token_url for {spec.id}", allow_localhost=allow_localhost)

    deadline = time.monotonic() + float(timeout_s if timeout_s is not None else auth.expires_in)
    interval = max(1, int(auth.interval))

    while time.monotonic() < deadline:
        status, payload = _http_post_form(
            tok_ep,
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": auth.device_code,
                "client_id": client_id,
            },
            allow_localhost=allow_localhost,
        )
        if status < 400 and payload.get("access_token"):
            rec = _build_token_record(
                provider=spec.id,
                flow="device",
                client_id=client_id,
                token_url=tok_ep,
                payload=payload,
                fallback_scopes=scopes or spec.default_scopes,
            )
            return _store_oauth_record(store, spec.id, rec, share_globally=share_globally)

        err = str(payload.get("error") or "").strip().lower()
        if err == "authorization_pending":
            sleep_fn(float(interval))
            continue
        if err == "slow_down":
            interval += 5
            sleep_fn(float(interval))
            continue
        if err == "access_denied":
            raise OAuthError(f"User denied OAuth authorization for {spec.id}.")
        if err == "expired_token":
            raise OAuthError(f"Device code expired for {spec.id}; re-run login.")
        desc = payload.get("error_description") or err or f"HTTP {status}"
        raise OAuthError(f"OAuth token poll failed for {spec.id}: {desc}")

    raise OAuthError(f"Timed out waiting for user approval of device code for {spec.id}.")


def login_device_flow(
    provider: str,
    client_id: str,
    *,
    store: KeyringVault,
    scopes: Sequence[str] = (),
    device_url: str = "",
    token_url: str = "",
    open_browser: bool = True,
    copy_clipboard: bool = True,
    share_globally: bool = False,
    allow_localhost: bool = False,
    timeout_s: float | None = None,
    on_user_code: Callable[[DeviceAuthorization], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> OAuthTokenStatus:
    """Complete RFC 8628 Device Flow end-to-end and store tokens directly in `KeyringVault`."""
    auth = start_device_flow(
        provider,
        client_id,
        scopes=scopes,
        device_url=device_url,
        token_url=token_url,
        copy_clipboard=copy_clipboard,
        allow_localhost=allow_localhost,
    )
    if on_user_code is not None:
        on_user_code(auth)
    if open_browser:
        with contextlib.suppress(Exception):
            webbrowser.open(auth.verification_uri_complete or auth.verification_uri)
    return poll_device_token(
        auth,
        client_id,
        store=store,
        token_url=token_url,
        scopes=scopes,
        share_globally=share_globally,
        allow_localhost=allow_localhost,
        timeout_s=timeout_s,
        sleep_fn=sleep_fn,
    )


def login_pkce_flow(
    provider: str,
    client_id: str,
    *,
    store: KeyringVault,
    scopes: Sequence[str] = (),
    auth_url: str = "",
    token_url: str = "",
    client_secret: str = "",
    open_browser: bool = True,
    share_globally: bool = False,
    allow_localhost: bool = False,
    timeout_s: float = 180.0,
    on_authorize_url: Callable[[str], None] | None = None,
) -> OAuthTokenStatus:
    """Complete RFC 7636 Loopback PKCE flow on an ephemeral `127.0.0.1` callback port."""
    spec = resolve_oauth_provider(provider, auth_url=auth_url, token_url=token_url)
    auth_ep = _validate_oauth_endpoint(
        spec.authorization_url, f"authorization_url for {spec.id}", allow_localhost=allow_localhost
    )
    tok_ep = _validate_oauth_endpoint(spec.token_url, f"token_url for {spec.id}", allow_localhost=allow_localhost)
    eff_scopes = list(scopes) if scopes else list(spec.default_scopes)

    verifier, challenge = generate_pkce_pair()
    expected_state = secrets.token_urlsafe(24)
    captured: dict[str, str] = {}
    done_evt = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            captured["code"] = (qs.get("code") or [""])[0]
            captured["state"] = (qs.get("state") or [""])[0]
            captured["error"] = (qs.get("error") or [""])[0]
            body = (
                b"<!doctype html><html><body style='font-family:system-ui;padding:2rem'>"
                b"<h2>Tanukura key-keep authorization complete</h2>"
                b"<p>You can close this tab and return to your terminal.</p></body></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            done_evt.set()

    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = int(server.server_address[1])
    redirect_uri = f"http://127.0.0.1:{port}/callback"

    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": expected_state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if eff_scopes:
        params["scope"] = " ".join(eff_scopes)
    authorize_full_url = f"{auth_ep}?{urllib.parse.urlencode(params)}"

    srv_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    srv_thread.start()
    try:
        if on_authorize_url is not None:
            on_authorize_url(authorize_full_url)
        if open_browser:
            with contextlib.suppress(Exception):
                webbrowser.open(authorize_full_url)
        if not done_evt.wait(timeout=timeout_s):
            raise OAuthError(f"Timed out waiting for PKCE loopback callback for {spec.id}.")
    finally:
        server.shutdown()
        server.server_close()
        srv_thread.join(timeout=3.0)

    if captured.get("error"):
        raise OAuthError(f"OAuth authorization rejected for {spec.id}: {captured['error']}")
    got_state = captured.get("state", "")
    if not got_state or not hmac.compare_digest(got_state, expected_state):
        raise OAuthError("OAuth CSRF state mismatch on PKCE callback.")
    code = captured.get("code", "")
    if not code:
        raise OAuthError("Missing authorization code on PKCE callback.")

    form = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret
    status, payload = _http_post_form(tok_ep, form, allow_localhost=allow_localhost)
    if status >= 400 or "error" in payload:
        msg = payload.get("error_description") or payload.get("error") or f"HTTP {status}"
        raise OAuthError(f"PKCE token exchange failed for {spec.id}: {msg}")

    rec = _build_token_record(
        provider=spec.id,
        flow="pkce",
        client_id=client_id,
        token_url=tok_ep,
        payload=payload,
        fallback_scopes=eff_scopes,
    )
    return _store_oauth_record(store, spec.id, rec, share_globally=share_globally)


def oauth_status(provider: str, *, store: KeyringVault) -> OAuthTokenStatus:
    """Return redacted OAuth token metadata (never exposes plaintext access/refresh tokens)."""
    key_name, rec, source = _load_oauth_record(store, provider)
    return _record_to_status(provider, key_name, rec, storage_backend=source)


def list_oauth_connections(*, store: KeyringVault) -> list[dict[str, Any]]:
    """List redacted metadata for all `OAUTH_*` tokens currently stored in `KeyringVault`."""
    results: list[dict[str, Any]] = []
    for k in sorted(store.list_keys()):
        if not k.startswith(OAUTH_KEY_PREFIX):
            continue
        prov = k[len(OAUTH_KEY_PREFIX) :].lower().replace("_", "-")
        results.append(oauth_status(prov, store=store).to_dict())
    return results


def refresh_oauth_token(
    provider: str,
    *,
    store: KeyringVault,
    client_id: str = "",
    client_secret: str = "",
    token_url: str = "",
    share_globally: bool = False,
    allow_localhost: bool = False,
) -> OAuthTokenStatus:
    """Exchange a stored `refresh_token` for a fresh access token and update `KeyringVault`."""
    _, rec, _ = _load_oauth_record(store, provider)
    if not rec:
        raise OAuthError(f"No stored OAuth credential found for provider {provider!r}.")
    rt = str(rec.get("refresh_token") or "").strip()
    if not rt:
        raise OAuthError(f"Stored OAuth credential for {provider!r} has no refresh_token; re-run login.")

    eff_client_id = client_id or str(rec.get("client_id") or "")
    eff_tok_url = token_url or str(rec.get("token_url") or "")
    if not eff_tok_url:
        eff_tok_url = resolve_oauth_provider(provider).token_url
    _validate_oauth_endpoint(eff_tok_url, f"token_url for {provider}", allow_localhost=allow_localhost)

    form = {
        "grant_type": "refresh_token",
        "refresh_token": rt,
        "client_id": eff_client_id,
    }
    if client_secret:
        form["client_secret"] = client_secret
    status, payload = _http_post_form(eff_tok_url, form, allow_localhost=allow_localhost)
    if status >= 400 or "error" in payload:
        msg = payload.get("error_description") or payload.get("error") or f"HTTP {status}"
        raise OAuthError(f"OAuth token refresh failed for {provider!r}: {msg}")

    updated = _build_token_record(
        provider=str(rec.get("provider") or provider),
        flow=str(rec.get("flow") or "refresh"),
        client_id=eff_client_id,
        token_url=eff_tok_url,
        payload=payload,
        fallback_scopes=rec.get("scopes") or (),
        existing_refresh_token=rt,
    )
    return _store_oauth_record(store, provider, updated, share_globally=share_globally)


def get_valid_oauth_token(
    provider: str,
    *,
    store: KeyringVault,
    auto_refresh: bool = True,
    min_ttl_s: float = 60.0,
    allow_localhost: bool = False,
) -> str:
    """In-process API for trusted tools: return a live access token from vault (auto-refreshing if needed)."""
    _, rec, _ = _load_oauth_record(store, provider)
    if not rec or not rec.get("access_token"):
        raise OAuthError(f"No OAuth token stored for {provider!r}. Run `key-keep oauth login {provider}`.")
    exp_epoch = float(rec.get("expires_at_epoch") or 0.0)
    needs_refresh = bool(exp_epoch > 0.0 and (time.time() + min_ttl_s) >= exp_epoch)
    if needs_refresh and auto_refresh and rec.get("refresh_token"):
        refresh_oauth_token(provider, store=store, allow_localhost=allow_localhost)
        _, rec, _ = _load_oauth_record(store, provider)
        if not rec or not rec.get("access_token"):
            raise OAuthError(f"Refreshed OAuth token missing for {provider!r}.")
    return str(rec["access_token"])


def delete_oauth_token(provider: str, *, store: KeyringVault) -> bool:
    """Delete a stored OAuth token bundle from `KeyringVault`."""
    key_name = make_oauth_key_name(provider)
    return store.delete(key_name)


# ---------------------------------------------------------------------------
# Non-secret per-provider OAuth profile preferences (scopes, public client_id, flow)
# ---------------------------------------------------------------------------

def default_oauth_profiles_path() -> Path:
    """Resolve the non-secret JSON file holding saved per-provider scopes & public client_id."""
    bento_home = os.environ.get("BENTO_HOME", "").strip()
    if bento_home:
        return Path(bento_home).expanduser() / "oauth_profiles.json"
    return Path.home() / ".tanukura" / "oauth_profiles.json"


def load_oauth_profiles(config_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load all saved non-secret OAuth provider preferences (never stores tokens or secrets)."""
    path = config_path or default_oauth_profiles_path()
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    profiles = raw.get("providers") if isinstance(raw.get("providers"), dict) else raw
    out: dict[str, dict[str, Any]] = {}
    for k, v in profiles.items():
        if isinstance(k, str) and isinstance(v, dict):
            out[k.strip().lower()] = dict(v)
    return out


def get_oauth_profile(provider: str, *, config_path: Path | None = None) -> dict[str, Any]:
    """Return effective non-secret config (`scopes`, `client_id`, `flow`, custom URLs) for `provider`."""
    pid = (provider or "").strip().lower()
    make_oauth_key_name(pid)  # validate safe provider ID
    saved = load_oauth_profiles(config_path).get(pid, {})
    preset = OAUTH_PROVIDERS.get(pid)
    default_scopes = list(preset.default_scopes) if preset is not None else []
    raw_scopes = saved.get("scopes")
    if isinstance(raw_scopes, list):
        scopes = [str(s).strip() for s in raw_scopes if str(s).strip()]
    else:
        scopes = default_scopes
    flow = str(saved.get("flow") or (preset.default_flow if preset is not None else "pkce")).strip().lower()
    if flow not in ("auto", "device", "pkce"):
        flow = preset.default_flow if preset is not None else "pkce"
    return {
        "provider": pid,
        "client_id": str(saved.get("client_id") or "").strip(),
        "scopes": scopes,
        "flow": flow,
        "authorization_url": str(saved.get("authorization_url") or (preset.authorization_url if preset else "")).strip(),
        "token_url": str(saved.get("token_url") or (preset.token_url if preset else "")).strip(),
        "device_authorization_url": str(
            saved.get("device_authorization_url") or (preset.device_authorization_url if preset else "")
        ).strip(),
        "customized": bool(saved),
    }


def save_oauth_profile(
    provider: str,
    *,
    scopes: Sequence[str] | None = None,
    client_id: str | None = None,
    flow: str | None = None,
    authorization_url: str | None = None,
    token_url: str | None = None,
    device_authorization_url: str | None = None,
    name: str | None = None,
    category: str | None = None,
    notes: str | None = None,
    issuer: str | None = None,
    discovered_from: str | None = None,
    available_scopes: Sequence[dict[str, Any]] | None = None,
    allow_localhost: bool = False,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Persist non-secret OAuth preferences (`scopes`, public `client_id`, `flow`, custom endpoints) atomically."""
    pid = (provider or "").strip().lower()
    make_oauth_key_name(pid)  # validate safe provider ID
    path = config_path or default_oauth_profiles_path()
    profiles = load_oauth_profiles(path)
    cur = dict(profiles.get(pid, {}))
    if scopes is not None:
        cleaned_scopes: list[str] = []
        for s in scopes:
            tok = str(s or "").strip()
            if tok and tok not in cleaned_scopes:
                cleaned_scopes.append(tok)
        cur["scopes"] = cleaned_scopes
    if client_id is not None:
        cur["client_id"] = str(client_id).strip()
    if flow is not None:
        fl = str(flow).strip().lower()
        if fl not in ("auto", "device", "pkce"):
            raise OAuthError(f"Invalid OAuth flow {flow!r}; expected 'auto', 'device', or 'pkce'.")
        cur["flow"] = fl
    for field_name, val in (
        ("authorization_url", authorization_url),
        ("token_url", token_url),
        ("device_authorization_url", device_authorization_url),
    ):
        if val is not None:
            cleaned_url = str(val).strip()
            if cleaned_url:
                _validate_oauth_endpoint(cleaned_url, field_name, allow_localhost=allow_localhost)
                cur[field_name] = cleaned_url
            else:
                cur.pop(field_name, None)
    if name is not None and str(name).strip():
        cur["name"] = str(name).strip()
    if category is not None and str(category).strip():
        cur["category"] = str(category).strip()
    if notes is not None:
        cur["notes"] = str(notes).strip()
    if issuer is not None and str(issuer).strip():
        cur["issuer"] = str(issuer).strip()
    if discovered_from is not None and str(discovered_from).strip():
        cur["discovered_from"] = str(discovered_from).strip()
    if available_scopes is not None:
        cur["available_scopes"] = [dict(item) for item in available_scopes if isinstance(item, dict) and item.get("scope")]
    cur["updated_at"] = datetime.now(UTC).isoformat()
    profiles[pid] = cur
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"version": 1, "providers": profiles}, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return get_oauth_profile(pid, config_path=path)


def _classify_discovered_scope(scope: str) -> OAuthScopeOption:
    """Heuristically classify a discovered OAuth scope into `identity | read | write | admin`."""
    low = scope.strip().lower()
    if low in ("openid", "profile", "email", "address", "phone", "name", "identify", "basic_profile", "user:read:email"):
        access = "identity"
    elif any(tok in low for tok in ("admin", "manage", "delete", "root", "full", "all", "bot", "cloud-platform")):
        access = "admin"
    elif any(tok in low for tok in ("write", "edit", "create", "update", "post", "send", "pay", "publish", "push", "repo")):
        access = "write"
    else:
        access = "read"
    pretty = scope.rsplit("/", 1)[-1].replace("_", " ").replace("-", " ").replace(":", " · ").strip()
    return OAuthScopeOption(
        scope=scope.strip(),
        label=pretty[:36] or scope.strip(),
        access=access,
        description=f"Discovered scope ({access})",
    )


def _slugify_provider_id(raw: str) -> str:
    """Derive a clean safe provider ID (`[a-z0-9_-]`, 1..48 chars) from a host/issuer."""
    text = (raw or "").strip().lower()
    parsed = urllib.parse.urlparse(text if "://" in text else f"https://{text}")
    host = (parsed.hostname or text).lower()
    for prefix in ("accounts.", "auth.", "login.", "id.", "oauth.", "oauth2.", "api.", "www."):
        if host.startswith(prefix) and len(host) > len(prefix) + 2:
            host = host[len(prefix) :]
            break
    base = host.split(".")[0] if "." in host else host
    slug = re.sub(r"[^a-z0-9_-]+", "-", base).strip("-_")
    if not slug or not slug[0].isalnum():
        slug = f"oauth-{slug or 'custom'}"
    return slug[:48]


def _fetch_well_known_json(url: str, *, timeout_s: float = 10.0, allow_localhost: bool = False) -> dict[str, Any] | None:
    """Fetch and parse one `.well-known` JSON metadata document with strict SSRF validation."""
    _validate_oauth_endpoint(url, "OAuth discovery URL", allow_localhost=allow_localhost)
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "tanukura-key-keep-oauth-discover/0.1",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if getattr(resp, "status", 200) >= 400:
                return None
            raw = resp.read(512 * 1024).decode("utf-8", errors="replace")
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:  # noqa: BLE001
        return None


def discover_oauth_provider(
    domain_or_url: str,
    *,
    provider_id: str = "",
    save: bool = False,
    allow_localhost: bool = False,
    timeout_s: float = 10.0,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Auto-discover OAuth 2.0 / OIDC endpoints & scopes via RFC 8414, OIDC Discovery 1.0, and RFC 9728.

    Probes:
      1. `<base>/.well-known/openid-configuration`
      2. `<base>/.well-known/oauth-authorization-server` (RFC 8414)
      3. `<base>/.well-known/oauth-protected-resource` (RFC 9728 -> follows `authorization_servers[0]`)
    """
    raw = (domain_or_url or "").strip()
    if not raw:
        raise OAuthError("Missing domain or URL to discover (e.g. 'accounts.google.com' or 'huggingface.co').")
    if "://" not in raw:
        raw = f"https://{raw}"
    _validate_oauth_endpoint(raw, "target domain/URL", allow_localhost=allow_localhost)
    parsed = urllib.parse.urlparse(raw)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path_prefix = parsed.path.rstrip("/")

    candidates: list[str] = []
    if path_prefix.endswith(
        ("/.well-known/openid-configuration", "/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource")
    ):
        candidates.append(raw)
    else:
        if path_prefix:
            candidates.append(f"{origin}{path_prefix}/.well-known/openid-configuration")
            candidates.append(f"{origin}/.well-known/oauth-authorization-server{path_prefix}")
            candidates.append(f"{origin}{path_prefix}/.well-known/oauth-authorization-server")
        candidates.append(f"{origin}/.well-known/openid-configuration")
        candidates.append(f"{origin}/.well-known/oauth-authorization-server")
        candidates.append(f"{origin}/.well-known/oauth-protected-resource")

    probed: list[str] = []
    meta: dict[str, Any] | None = None
    matched_url = ""
    protected_resource_meta: dict[str, Any] | None = None

    for cand in candidates:
        if cand in probed:
            continue
        probed.append(cand)
        doc = _fetch_well_known_json(cand, timeout_s=timeout_s, allow_localhost=allow_localhost)
        if not doc:
            continue
        # RFC 9728 Protected Resource Metadata -> resolve its authorization_servers[0]!
        if "authorization_servers" in doc and "token_endpoint" not in doc:
            protected_resource_meta = doc
            auth_servers = doc.get("authorization_servers")
            if isinstance(auth_servers, list) and auth_servers:
                as_base = str(auth_servers[0]).rstrip("/")
                for suffix in ("/.well-known/openid-configuration", "/.well-known/oauth-authorization-server"):
                    sub_url = f"{as_base}{suffix}"
                    probed.append(sub_url)
                    sub_doc = _fetch_well_known_json(sub_url, timeout_s=timeout_s, allow_localhost=allow_localhost)
                    if sub_doc and (sub_doc.get("token_endpoint") or sub_doc.get("authorization_endpoint")):
                        meta = sub_doc
                        matched_url = sub_url
                        break
            if meta is not None:
                break
            continue
        if doc.get("token_endpoint") or doc.get("authorization_endpoint") or doc.get("device_authorization_endpoint"):
            meta = doc
            matched_url = cand
            break

    if meta is None:
        raise OAuthError(
            f"No OAuth 2.0 / OIDC metadata found at {raw!r} (probed {len(probed)} .well-known URLs). "
            "Some providers (like Discord/Stripe/GitHub) do not publish RFC 8414 metadata; check built-in presets or configure custom endpoints."
        )

    issuer = str(meta.get("issuer") or origin).strip()
    auth_ep = str(meta.get("authorization_endpoint") or "").strip()
    token_ep = str(meta.get("token_endpoint") or "").strip()
    device_ep = str(meta.get("device_authorization_endpoint") or "").strip()
    revocation_ep = str(meta.get("revocation_endpoint") or "").strip()
    jwks_uri = str(meta.get("jwks_uri") or "").strip()

    # Validate discovered endpoints before accepting them (prevent SSRF via malicious metadata!)
    for lbl, ep in (("authorization_endpoint", auth_ep), ("token_endpoint", token_ep), ("device_authorization_endpoint", device_ep)):
        if ep:
            _validate_oauth_endpoint(ep, lbl, allow_localhost=allow_localhost)

    grants = [str(g) for g in (meta.get("grant_types_supported") or []) if str(g).strip()]
    pkce_methods = [str(m) for m in (meta.get("code_challenge_methods_supported") or []) if str(m).strip()]
    raw_scopes = meta.get("scopes_supported") or (
        protected_resource_meta.get("scopes_supported") if isinstance(protected_resource_meta, dict) else []
    ) or []
    scopes_supported = [str(s).strip() for s in raw_scopes if str(s).strip()]
    classified_scopes = [_classify_discovered_scope(s) for s in scopes_supported[:32]]

    # Default to least-privilege identity/read scopes (never auto-select write/admin scopes!)
    least_priv_defaults = [s.scope for s in classified_scopes if s.access == "identity"][:3]
    if not least_priv_defaults:
        least_priv_defaults = [s.scope for s in classified_scopes if s.access == "read"][:3]

    supports_pkce = "S256" in pkce_methods or bool(auth_ep)
    supports_device = bool(device_ep) or "urn:ietf:params:oauth:grant-type:device_code" in grants
    recommended_flow = "device" if (supports_device and not auth_ep) else "pkce"

    pid = _slugify_provider_id(provider_id or issuer or raw)
    make_oauth_key_name(pid)
    display_host = urllib.parse.urlparse(issuer).hostname or pid
    display_name = f"{pid.replace('-', ' ').title()} ({display_host})"

    saved_profile: dict[str, Any] | None = None
    if save:
        saved_profile = save_oauth_profile(
            pid,
            scopes=least_priv_defaults,
            flow=recommended_flow,
            authorization_url=auth_ep,
            token_url=token_ep,
            device_authorization_url=device_ep,
            name=display_name,
            category="custom" if pid not in OAUTH_PROVIDERS else OAUTH_PROVIDERS[pid].category,
            notes=f"Auto-discovered via {matched_url}",
            issuer=issuer,
            discovered_from=matched_url,
            available_scopes=[s.to_dict() for s in classified_scopes],
            allow_localhost=allow_localhost,
            config_path=config_path,
        )

    return {
        "ok": True,
        "provider_id": pid,
        "name": display_name,
        "builtin_match": pid in OAUTH_PROVIDERS,
        "discovered_from": matched_url,
        "probed_urls": probed,
        "issuer": issuer,
        "authorization_url": auth_ep,
        "token_url": token_ep,
        "device_authorization_url": device_ep,
        "revocation_url": revocation_ep,
        "jwks_uri": jwks_uri,
        "recommended_flow": recommended_flow,
        "supports_pkce_s256": "S256" in pkce_methods,
        "supports_pkce": supports_pkce,
        "supports_device_flow": supports_device,
        "grant_types_supported": grants,
        "scopes_supported": scopes_supported,
        "default_scopes": least_priv_defaults,
        "available_scopes": [s.to_dict() for s in classified_scopes],
        "saved": bool(save),
        "profile": saved_profile,
        "synergies": [
            f"Run `/t api scan {origin}` (api-atlas) to map OpenAPI operations & request/response schemas alongside OAuth.",
            f"Run `/t oauth scopes {pid}` or open Bento Web Hub (:8760 -> OAuth & Scopes) to pick exact scopes before login.",
            f"After `/t oauth login {pid} --client-id <id>`, tokens stay in OS vault (`key-keep`) and appear in `bento://oauth/status`.",
        ],
    }


def reset_oauth_profile(provider: str, *, config_path: Path | None = None) -> dict[str, Any]:
    """Remove saved overrides for `provider`, reverting to built-in least-privilege defaults."""
    pid = (provider or "").strip().lower()
    make_oauth_key_name(pid)
    path = config_path or default_oauth_profiles_path()
    profiles = load_oauth_profiles(path)
    if pid in profiles:
        profiles.pop(pid, None)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"version": 1, "providers": profiles}, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    return get_oauth_profile(pid, config_path=path)


__all__ = [
    "NON_OAUTH_PLATFORMS",
    "OAUTH_KEY_PREFIX",
    "OAUTH_PROVIDERS",
    "OAUTH_PROVIDER_CATEGORIES",
    "DeviceAuthorization",
    "OAuthError",
    "OAuthProviderSpec",
    "OAuthScopeOption",
    "OAuthTokenStatus",
    "copy_code_to_clipboard",
    "default_oauth_profiles_path",
    "delete_oauth_token",
    "discover_oauth_provider",
    "generate_pkce_pair",
    "get_oauth_profile",
    "get_valid_oauth_token",
    "list_oauth_connections",
    "load_oauth_profiles",
    "login_device_flow",
    "login_pkce_flow",
    "make_oauth_key_name",
    "oauth_status",
    "poll_device_token",
    "refresh_oauth_token",
    "reset_oauth_profile",
    "resolve_oauth_provider",
    "save_oauth_profile",
    "start_device_flow",
]
