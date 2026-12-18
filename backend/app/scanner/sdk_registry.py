"""Provider/SDK registry, independent of language adapters.

A provider (OpenAI, Stripe, AWS, Google Cloud) may ship SDKs in many
languages; all are normalized under one provider identity while the
language-specific package/import/operation details are preserved on
each finding.  A direct HTTP call to a provider *domain* is **not**
treated as SDK usage — SDK findings require import/instantiation/
operation evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse


@dataclass(frozen=True)
class ProviderDef:
    provider_id: str
    name: str
    # ecosystem -> package names (lowercase; prefix match for scoped pkgs)
    packages: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # lowercase substrings that identify an import of this provider's SDK
    import_markers: tuple[str, ...] = ()
    # client class / factory names suggesting instantiation (regex, case-sensitive where noted)
    client_patterns: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    known_operations: tuple[str, ...] = ()


PROVIDERS: tuple[ProviderDef, ...] = (
    ProviderDef(
        provider_id="openai",
        name="OpenAI",
        packages={
            "python": ("openai",),
            "npm": ("openai",),
            "java": ("openai-java", "com.openai:openai-java"),
            "go": ("github.com/openai/openai-go",),
            "php": ("openai-php/client",),
            "ruby": ("ruby-openai",),
            "dotnet": ("openai",),
        },
        import_markers=("openai",),
        client_patterns=(r"\bOpenAI\s*\(", r"\bnew\s+OpenAI\b", r"\bOpenAIClient\b"),
        domains=("api.openai.com",),
        known_operations=(
            "chat.completions.create",
            "completions.create",
            "embeddings.create",
        ),
    ),
    ProviderDef(
        provider_id="stripe",
        name="Stripe",
        packages={
            "python": ("stripe",),
            "npm": ("stripe",),
            "java": ("stripe-java", "com.stripe:stripe-java"),
            "go": ("github.com/stripe/stripe-go",),
            "php": ("stripe/stripe-php",),
            "ruby": ("stripe",),
            "dotnet": ("stripe.net",),
        },
        import_markers=("stripe",),
        client_patterns=(
            r"\bstripe\s*\.\s*api[_-]?key\s*=",
            r"\bnew\s+StripeClient\b",
            r"\bStripe\s*\(",
            r"\bCharge\s*\.\s*create\b",
        ),
        domains=("api.stripe.com",),
    ),
    ProviderDef(
        provider_id="aws",
        name="AWS",
        packages={
            "python": ("boto3", "botocore"),
            "npm": ("@aws-sdk/", "aws-sdk"),
            "java": ("software.amazon.awssdk", "com.amazonaws:aws-java-sdk"),
            "go": ("github.com/aws/aws-sdk-go", "github.com/aws/aws-sdk-go-v2"),
            "php": ("aws/aws-sdk-php",),
            "ruby": ("aws-sdk", "aws-sdk-s3", "aws-sdk-sqs"),
            "dotnet": ("awssdk",),
            "cargo": ("aws-sdk-", "aws-config"),
        },
        import_markers=(
            "boto3",
            "botocore",
            "@aws-sdk",
            "aws-sdk",
            "aws_sdk",
            "aws.amazon",
            "amazonaws",
            "awssdk",
        ),
        client_patterns=(
            r"\bboto3\s*\.\s*client\s*\(",
            r"\bboto3\s*\.\s*resource\s*\(",
            r"\bS3Client\s*\.\s*create\b",
            r"\bnew\s+Aws\\|S3Client\b",
        ),
        domains=("amazonaws.com",),
    ),
    ProviderDef(
        provider_id="google_cloud",
        name="Google Cloud",
        packages={
            "python": (
                "google-cloud-",
                "google-cloud",
                "google-api-python-client",
                "google-generativeai",
            ),
            "npm": ("@google-cloud/", "googleapis", "@google/generative-ai"),
            "java": ("google-cloud-", "com.google.cloud:google-cloud"),
            "go": ("cloud.google.com/go/", "google.golang.org/api"),
            "php": ("google/cloud-", "google/apiclient"),
            "ruby": ("google-cloud-",),
            "dotnet": ("google.cloud.",),
        },
        import_markers=(
            "@google-cloud",
            "google-cloud",
            "googleapis",
            "cloud.google.com/go",
        ),
        client_patterns=(r"\bgoogle\.cloud\b", r"@google-cloud/"),
        domains=("googleapis.com", "firebase.googleapis.com"),
    ),
    ProviderDef(
        provider_id="github",
        name="GitHub",
        packages={
            "python": ("PyGithub", "github3.py"),
            "npm": ("@octokit/rest", "@octokit/core", "@octokit/", "octokit"),
            "java": ("org.kohsuke:github-api",),
            "go": ("github.com/google/go-github",),
            "php": ("knplabs/github-api",),
            "ruby": ("octokit",),
            "dotnet": ("Octokit",),
            "cargo": ("octocrab", "github3"),
        },
        import_markers=("octokit", "pygithub", "github3.py", "go-github"),
        client_patterns=(r"\bOctokit\s*\(", r"\bnew\s+Octokit\b", r"\boctokit\s*\("),
        domains=("api.github.com",),
    ),
    ProviderDef(
        provider_id="twilio",
        name="Twilio",
        packages={
            "python": ("twilio",),
            "npm": ("twilio",),
            "php": ("twilio/sdk",),
            "ruby": ("twilio-ruby",),
            "go": ("github.com/twilio/twilio-go",),
            "dotnet": ("Twilio",),
            "cargo": ("twilio",),
        },
        import_markers=("twilio",),
        client_patterns=(
            r"\bTwilio\s*\(",
            r"\bnew\s+Twilio\b",
            r"\btwilio\.rest\b",
            r"\bTwilioClient\b",
        ),
        domains=("api.twilio.com",),
    ),
    ProviderDef(
        provider_id="sendgrid",
        name="SendGrid",
        packages={
            "python": ("sendgrid",),
            "npm": ("@sendgrid/mail", "@sendgrid/client", "@sendgrid/"),
            "php": ("sendgrid/sendgrid",),
            "ruby": ("sendgrid-ruby",),
            "go": ("github.com/sendgrid/sendgrid-go",),
        },
        import_markers=("sendgrid",),
        client_patterns=(r"\bSendGridAPIClient\b", r"@sendgrid/", r"\bsgMail\b"),
        domains=("api.sendgrid.com",),
    ),
    ProviderDef(
        provider_id="slack",
        name="Slack",
        packages={
            "python": ("slack_sdk", "slackclient"),
            "npm": ("@slack/web-api", "@slack/bolt", "@slack/"),
            "go": ("github.com/slack-go/slack",),
            "ruby": ("slack-ruby-client",),
            "php": ("slackapi/slack-sdk",),
        },
        import_markers=("slack_sdk", "@slack/", "slack-go", "slack-ruby"),
        client_patterns=(r"\bSlack::Web::Client\b", r"\bWebClient\s*\("),
        domains=("hooks.slack.com", "api.slack.com"),
    ),
    ProviderDef(
        provider_id="discord",
        name="Discord",
        packages={
            "python": ("discord.py", "discord"),
            "npm": ("discord.js", "discord-api-types", "@discordjs/"),
            "go": ("github.com/bwmarrin/discordgo",),
            "ruby": ("discordrb",),
        },
        import_markers=("discord.py", "discord.js", "discordrb", "@discordjs/"),
        client_patterns=(r"\bdiscord\.Client\b", r"\bClient\s*\(\s*intents\s*="),
        domains=("discord.com", "discordapp.com"),
    ),
    ProviderDef(
        provider_id="telegram",
        name="Telegram",
        packages={
            "python": ("python-telegram-bot", "telegram"),
            "npm": ("node-telegram-bot-api", "telegraf"),
            "go": ("github.com/go-telegram-bot-api/telegram-bot-api",),
        },
        import_markers=("telegram", "telegraf"),
        client_patterns=(r"\bTelegramBot\b", r"\bBot\s*\(\s*[\"'][\d]", ),
        domains=("api.telegram.org",),
    ),
    ProviderDef(
        provider_id="supabase",
        name="Supabase",
        packages={
            "python": ("supabase",),
            "npm": ("@supabase/supabase-js", "@supabase/", "supabase"),
        },
        import_markers=("supabase",),
        client_patterns=(r"\bcreateClient\s*\(", r"\bcreate_client\s*\("),
        domains=("supabase.co",),
    ),
    ProviderDef(
        provider_id="firebase",
        name="Firebase",
        packages={
            "python": ("firebase-admin",),
            "npm": ("firebase", "@firebase/"),
            "java": ("com.google.firebase:firebase-admin",),
            "go": ("firebase.google.com/go",),
            "php": ("kreait/firebase-php",),
        },
        import_markers=("firebase",),
        client_patterns=(r"\bfirebase_admin\b", r"\binitializeApp\s*\("),
        domains=("firebaseio.com", "firebasestorage.googleapis.com"),
    ),
    ProviderDef(
        provider_id="sentry",
        name="Sentry",
        packages={
            "python": ("sentry-sdk",),
            "npm": ("@sentry/node", "@sentry/browser", "@sentry/"),
            "java": ("io.sentry:sentry",),
            "go": ("github.com/getsentry/sentry-go",),
            "php": ("sentry/sentry",),
            "ruby": ("sentry-ruby", "sentry-rails"),
            "dotnet": ("Sentry",),
        },
        import_markers=("sentry",),
        client_patterns=(r"\bsentry_sdk\.init\b", r"\bSentrySDK\.init\b", r"@sentry/"),
        domains=("sentry.io",),
    ),
    ProviderDef(
        provider_id="auth0",
        name="Auth0",
        packages={
            "python": ("auth0-python",),
            "npm": ("auth0", "@auth0/auth0-react", "@auth0/"),
            "go": ("github.com/auth0/go-auth0",),
            "ruby": ("auth0",),
        },
        import_markers=("auth0",),
        client_patterns=(r"\bAuth0Client\b", r"\bManagementClient\b"),
        domains=("auth0.com",),
    ),
    ProviderDef(
        provider_id="clerk",
        name="Clerk",
        packages={
            "npm": ("@clerk/clerk-sdk-node", "@clerk/backend", "@clerk/"),
            "python": ("clerk-sdk-python",),
        },
        import_markers=("@clerk", "clerk-sdk"),
        client_patterns=(r"@clerk/",),
        domains=("clerk.accounts.dev",),
    ),
    ProviderDef(
        provider_id="paypal",
        name="PayPal",
        packages={
            "python": ("paypalrestsdk", "paypal-server-sdk"),
            "npm": ("@paypal/checkout-server-sdk", "@paypal/"),
            "php": ("paypal/paypal-checkout-sdk",),
        },
        import_markers=("paypal",),
        client_patterns=(r"\bPayPalHttpClient\b", r"\bpaypalrestsdk\b"),
        domains=("paypal.com",),
    ),
    ProviderDef(
        provider_id="razorpay",
        name="Razorpay",
        packages={
            "python": ("razorpay",),
            "npm": ("razorpay",),
            "php": ("razorpay/razorpay",),
            "ruby": ("razorpay",),
        },
        import_markers=("razorpay",),
        client_patterns=(r"\bRazorpay\s*\(", r"\bnew\s+Razorpay\b"),
        domains=("api.razorpay.com",),
    ),
    ProviderDef(
        provider_id="anthropic",
        name="Anthropic",
        packages={
            "python": ("anthropic",),
            "npm": ("@anthropic-ai/sdk", "@anthropic-ai/"),
            "go": ("github.com/anthropics/anthropic-sdk-go",),
            "ruby": ("anthropic",),
            "php": ("anthropic-ai/sdk",),
        },
        import_markers=("anthropic",),
        client_patterns=(r"\bAnthropic\s*\(", r"\bnew\s+Anthropic\b"),
        domains=("api.anthropic.com",),
    ),
    ProviderDef(
        provider_id="azure",
        name="Azure",
        packages={
            "python": (
                "azure-identity",
                "azure-core",
                "azure-storage-blob",
                "azure-keyvault",
                "azure/",
            ),
            "npm": ("@azure/identity", "@azure/"),
            "go": ("sdk/azidentity", "sdk/azcore", "github.com/Azure/azure-sdk-for-go"),
            "java": ("com.azure:azure-identity", "com.azure:azure-storage-blob"),
            "dotnet": ("Azure.Identity", "Azure.Storage.Blobs", "Azure.Security.KeyVault"),
            "php": ("microsoft/azure-storage-blob",),
        },
        import_markers=("@azure/", "com.azure", "azure-sdk", "microsoftazure"),
        client_patterns=(r"@azure/", r"\bDefaultAzureCredential\b"),
        domains=("core.windows.net", "database.windows.net", "azurefd.net"),
    ),
    ProviderDef(
        provider_id="algolia",
        name="Algolia",
        packages={
            "python": ("algoliasearch",),
            "npm": ("algoliasearch", "@algolia/"),
            "php": ("algolia/algoliasearch-client-php",),
            "go": ("github.com/algolia/algoliasearch-client-go",),
        },
        import_markers=("algolia",),
        client_patterns=(r"\balgoliasearch\s*\(", r"\bAlgolia\s*\("),
        domains=("algolia.net",),
    ),
    ProviderDef(
        provider_id="mapbox",
        name="Mapbox",
        packages={"npm": ("mapbox-gl", "@mapbox/")},
        import_markers=("mapbox",),
        client_patterns=(r"\bmapboxgl\.",),
        domains=("api.mapbox.com",),
    ),
    ProviderDef(
        provider_id="posthog",
        name="PostHog",
        packages={
            "python": ("posthog",),
            "npm": ("posthog-js", "posthog-node", "posthog"),
        },
        import_markers=("posthog",),
        client_patterns=(r"\bPostHog\s*\(", r"\bposthog\.init\b"),
        domains=("posthog.com",),
    ),
    ProviderDef(
        provider_id="mixpanel",
        name="Mixpanel",
        packages={"python": ("mixpanel",), "npm": ("mixpanel", "mixpanel-browser")},
        import_markers=("mixpanel",),
        client_patterns=(r"\bmixpanel\.init\b", r"\bMixpanel\s*\("),
        domains=("api.mixpanel.com",),
    ),
    ProviderDef(
        provider_id="segment",
        name="Segment",
        packages={
            "python": ("analytics-python", "segment-analytics-python"),
            "npm": ("@segment/analytics-node", "@segment/"),
        },
        import_markers=("@segment/", "segment-analytics", "analytics-python"),
        client_patterns=(r"@segment/",),
        domains=("api.segment.io", "segment.io"),
    ),
    ProviderDef(
        provider_id="mailgun",
        name="Mailgun",
        packages={
            "python": ("mailgun-py3",),
            "npm": ("mailgun.js", "mailgun-js"),
            "php": ("mailgun/mailgun-php",),
            "go": ("github.com/mailgun/mailgun-go",),
        },
        import_markers=("mailgun",),
        client_patterns=(r"\bMailgun\s*\(", r"\bnew\s+Mailgun\b"),
        domains=("api.mailgun.net",),
    ),
    ProviderDef(
        provider_id="mailchimp",
        name="Mailchimp",
        packages={
            "python": ("mailchimp-marketing",),
            "npm": ("@mailchimp/mailchimp_marketing", "@mailchimp/"),
        },
        import_markers=("mailchimp",),
        client_patterns=(r"@mailchimp/",),
        domains=("mailchimp.com",),
    ),
    ProviderDef(
        provider_id="resend",
        name="Resend",
        packages={"python": ("resend",), "npm": ("resend",)},
        import_markers=("resend",),
        client_patterns=(r"\bnew\s+Resend\b", r"\bResend\s*\("),
        domains=("api.resend.com",),
    ),
    ProviderDef(
        provider_id="shopify",
        name="Shopify",
        packages={
            "python": ("shopify-api", "shopify_python"),
            "npm": ("@shopify/shopify-api", "@shopify/"),
            "ruby": ("shopify_api",),
        },
        import_markers=("shopify",),
        client_patterns=(r"@shopify/", r"\bShopifyAPI\b"),
        domains=("myshopify.com",),
    ),
    ProviderDef(
        provider_id="spotify",
        name="Spotify",
        packages={
            "python": ("spotipy",),
            "npm": ("spotify-web-api-node", "spotify-web-api-js"),
        },
        import_markers=("spotify", "spotipy"),
        client_patterns=(r"\bSpotifyWebApi\b",),
        domains=("api.spotify.com",),
    ),
    ProviderDef(
        provider_id="plaid",
        name="Plaid",
        packages={"python": ("plaid-python", "plaid"), "npm": ("plaid",)},
        import_markers=("plaid",),
        client_patterns=(r"\bPlaidApi\b", r"\bnew\s+Plaid\b"),
        domains=("plaid.com",),
    ),
    ProviderDef(
        provider_id="pusher",
        name="Pusher",
        packages={
            "python": ("pusher",),
            "npm": ("pusher", "pusher-js"),
            "php": ("pusher/pusher-php-server",),
            "ruby": ("pusher",),
        },
        import_markers=("pusher",),
        client_patterns=(r"\bPusher\s*\(", r"\bnew\s+Pusher\b"),
        domains=("pusher.com",),
    ),
    ProviderDef(
        provider_id="gitlab",
        name="GitLab",
        packages={
            "python": ("python-gitlab",),
            "npm": ("@gitbeaker/core", "@gitbeaker/", "@gitlab/"),
            "go": ("gitlab.com/gitlab-org/api/client-go",),
            "ruby": ("gitlab",),
        },
        import_markers=("@gitbeaker", "python-gitlab", "gitlab-org"),
        client_patterns=(r"@gitbeaker/",),
        domains=("gitlab.com",),
    ),
    ProviderDef(
        provider_id="openweather",
        name="OpenWeather",
        packages={"python": ("pyowm",), "npm": ("openweathermap",)},
        import_markers=("openweathermap", "pyowm"),
        client_patterns=(),
        domains=("api.openweathermap.org",),
    ),
    ProviderDef(
        provider_id="newsapi",
        name="NewsAPI",
        packages={"python": ("newsapi-python",), "npm": ("newsapi",)},
        import_markers=("newsapi",),
        client_patterns=(r"\bNewsApi\s*\(",),
        domains=("newsapi.org",),
    ),
    ProviderDef(
        provider_id="unsplash",
        name="Unsplash",
        packages={"npm": ("unsplash-js",), "python": ("unsplash",)},
        import_markers=("unsplash",),
        client_patterns=(),
        domains=("api.unsplash.com",),
    ),
)

_BY_ID = {p.provider_id: p for p in PROVIDERS}


def provider_by_id(provider_id: str) -> ProviderDef | None:
    return _BY_ID.get(provider_id)


def is_sdk_package(ecosystem: str, package: str) -> ProviderDef | None:
    """Return the provider if ``package`` is a known SDK package."""
    lowered = package.lower()
    ecosystem_key = ecosystem.lower()
    for provider in PROVIDERS:
        candidates: list[str] = []
        candidates.extend(provider.packages.get(ecosystem_key, ()))
        if ecosystem_key in {"npm", "js", "javascript", "typescript"}:
            candidates.extend(provider.packages.get("npm", ()))
        elif ecosystem_key in {"pypi", "python"}:
            candidates.extend(provider.packages.get("python", ()))
        for candidate in candidates:
            cand = candidate.lower()
            if (
                cand.endswith(("-", "/", ":", "."))
                or "/" in cand
                and cand.endswith("/")
            ):
                if lowered.startswith(cand):
                    return provider
            elif lowered == cand or lowered.startswith((cand + "-", cand + "/")):
                return provider
    return None


def provider_for_import(import_text: str) -> ProviderDef | None:
    """Match an import/require/using line against provider markers."""
    lowered = import_text.lower()
    for provider in PROVIDERS:
        if any(marker in lowered for marker in provider.import_markers):
            return provider
    return None


def provider_for_sdk_package_name(package: str) -> ProviderDef | None:
    """Match a bare module/package name (Python/JS import specifier)."""
    lowered = package.lower().strip("\"'")
    for provider in PROVIDERS:
        for names in provider.packages.values():
            for name in names:
                cand = name.lower()
                base = cand.rstrip("-/")
                if (
                    lowered == cand
                    or lowered == base
                    or any(
                        lowered.startswith(base + sep) for sep in ("/", "-", ".", ":")
                    )
                ):
                    return provider
    return None


def provider_for_domain(url: str | None) -> ProviderDef | None:
    if not url:
        return None
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return None
    for provider in PROVIDERS:
        for domain in provider.domains:
            if host == domain or host.endswith("." + domain):
                return provider
    return None


def match_client_pattern(
    text: str, providers: tuple[ProviderDef, ...] | None = None
) -> tuple[ProviderDef, str] | None:
    """Return (provider, matched text) if a line instantiates an SDK client."""
    for provider in PROVIDERS if providers is None else providers:
        for pattern in provider.client_patterns:
            match = re.search(pattern, text)
            if match:
                return provider, match.group(0)
    return None


# HTTP client libraries that are worth recording as dependency findings.
HTTP_CLIENT_PACKAGES: dict[str, tuple[str, ...]] = {
    "python": ("requests", "httpx", "aiohttp", "urllib3"),
    "npm": (
        "axios",
        "node-fetch",
        "got",
        "ky",
        "undici",
        "superagent",
        "wretch",
        "ofetch",
    ),
    "go": ("github.com/go-resty/resty",),
    "php": ("guzzlehttp/guzzle",),
    "ruby": ("faraday", "httparty", "rest-client", "http", "typhoeus"),
    "dotnet": ("restsharp",),
    "java": ("okhttp", "retrofit", "com.squareup.okhttp3:okhttp"),
    "cargo": ("reqwest", "hyper", "ureq"),
}


# --- Framework / utility packages (never third-party APIs) ------------------
# Package roots (first segment, or @scope/name for scoped packages) that
# provide application infrastructure or generic utilities.  Method calls
# on these packages (router.push, cookies().set, pathname.startsWith…)
# are framework usage, not external API integrations.  Matching is by
# normalized root so subpath imports (next/navigation, @angular/core…)
# are covered.
FRAMEWORK_PACKAGE_ROOTS: frozenset[str] = frozenset(
    {
        "next",
        "react",
        "react-dom",
        "react-router",
        "react-router-dom",
        "vue",
        "vue-router",
        "@vue/",
        "nuxt",
        "@nuxt/",
        "angular",
        "@angular/",
        "svelte",
        "@sveltejs/",
        "astro",
        "gatsby",
        "remix",
        "@remix-run/",
        "django",
        "flask",
        "fastapi",
        "express",
        "@nestjs/",
        "nestjs",
        "spring-boot",
        "spring-framework",
        "laravel",
        "rails",
        "rubyonrails",
        "phoenix",
        "gin",
        "fiber",
        "aspnetcore",
        "blazor",
    }
)

UTILITY_PACKAGE_ROOTS: frozenset[str] = frozenset(
    {
        "lodash",
        "underscore",
        "date-fns",
        "moment",
        "dayjs",
        "zod",
        "clsx",
        "classnames",
        "tailwind-merge",
        "class-variance-authority",
        "framer-motion",
        "motion",
        "lucide-react",
        "react-icons",
        "@radix-ui/",
        "@reduxjs/",
        "redux",
        "@tanstack/react-query",
        "@tanstack/react-router",
        "react-hook-form",
        "uuid",
        "nanoid",
        "eslint",
        "prettier",
        "typescript",
        "webpack",
        "vite",
        "esbuild",
        "jest",
        "vitest",
        "@testing-library/",
        "tailwindcss",
        "bootstrap",
        "jquery",
        "three",
        "@types/",
        "ts-node",
        "nodemon",
    }
)


def _package_root(package: str) -> str:
    """Root segment of a package specifier (keeps @scope/ for scoped)."""
    cleaned = package.strip().strip("\"'").lower()
    if cleaned.startswith("@"):
        parts = cleaned.split("/")
        return (parts[0] + "/") if parts else cleaned
    return cleaned.split("/")[0].split(".")[0]


def package_kind(package: str | None) -> str | None:
    """``"framework"`` / ``"utility"`` for infra packages, else None.

    HTTP-client libraries (axios & friends) are deliberately *not*
    classified here: a bare dependency is not an integration, but
    calls through them are direct-HTTP evidence handled elsewhere.
    """
    if not package:
        return None
    root = _package_root(package)
    lowered = package.strip().lower()
    if root in FRAMEWORK_PACKAGE_ROOTS or lowered in FRAMEWORK_PACKAGE_ROOTS:
        return "framework"
    if root in UTILITY_PACKAGE_ROOTS or lowered in UTILITY_PACKAGE_ROOTS:
        return "utility"
    # Scoped prefixes stored with a trailing slash match by prefix.
    for prefix in FRAMEWORK_PACKAGE_ROOTS:
        if prefix.endswith("/") and lowered.startswith(prefix):
            return "framework"
    for prefix in UTILITY_PACKAGE_ROOTS:
        if prefix.endswith("/") and lowered.startswith(prefix):
            return "utility"
    return None


def framework_for_package(package: str | None) -> str | None:
    """Framework display name for a framework package, else None."""
    if package_kind(package) != "framework":
        return None
    root = _package_root(package or "")
    names = {
        "next": "Next.js",
        "react": "React",
        "react-dom": "React",
        "vue": "Vue",
        "nuxt": "Nuxt",
        "svelte": "Svelte",
        "astro": "Astro",
        "django": "Django",
        "flask": "Flask",
        "fastapi": "FastAPI",
        "express": "Express",
    }
    if root in names:
        return names[root]
    if root.endswith("/"):
        return root.rstrip("/").lstrip("@")
    return root


def provider_for_evidence_text(text: str | None) -> ProviderDef | None:
    """Provider evidenced by env-var/config text (e.g. NEXT_PUBLIC_SUPABASE_URL).

    Used only when the text *names* the provider (``<PROVIDER>_URL``,
    ``<PROVIDER>_API_KEY``… style markers from the registry), which is
    sufficient proof to correlate a dynamic-URL HTTP call with the
    same provider's SDK evidence.
    """
    if not text:
        return None
    upper = text.upper()
    for provider in PROVIDERS:
        markers = {provider.provider_id.upper()}
        for marker in provider.import_markers:
            cleaned = re.sub(r"[^A-Z0-9]", "", marker.upper())
            if cleaned:
                markers.add(cleaned)
        if any(marker and marker in upper for marker in markers):
            return provider
    return None


def http_client_for_package(ecosystem: str, package: str) -> str | None:
    lowered = package.lower()
    key = ecosystem.lower()
    candidates = list(HTTP_CLIENT_PACKAGES.get(key, ()))
    if key in {"npm", "js", "javascript", "typescript"}:
        candidates += list(HTTP_CLIENT_PACKAGES.get("npm", ()))
    elif key in {"pypi", "python"}:
        candidates += list(HTTP_CLIENT_PACKAGES.get("python", ()))
    for candidate in candidates:
        cand = candidate.lower()
        if lowered == cand or lowered.startswith((cand + "/", cand + "-")):
            return candidate.split(":")[-1]
    return None
