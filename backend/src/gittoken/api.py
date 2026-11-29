import asyncio
import logging
import secrets
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from functools import partial
from types import MappingProxyType
from typing import Annotated
from uuid import uuid4

import sentry_sdk
from fastapi import (
    BackgroundTasks,
    Cookie,
    FastAPI,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import RedirectResponse
from loguru import logger
from pydantic import (
    BaseModel,
    Field,
    HttpUrl,
    PositiveInt,
    SecretStr,
    field_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from sentry_sdk.integrations.loguru import LoguruIntegration

from gittoken.application import (
    fetch_fresh_leaderboard,
    fetch_profile_avatar,
    find_installation_login,
    find_session,
    finish_authorized_installation,
    lookup_commit_levels,
    lookup_profile,
    report_profile_search,
    sign_in,
    today_utc,
    withdraw_consent,
)
from gittoken.badge import (
    Theme,
    render_badge,
    render_error_card,
    render_heatmap,
    render_profile_card,
    render_scanning_card,
    render_wide_profile_card,
)
from gittoken.db import SupabaseClient, create_supabase_client
from gittoken.domain import (
    GITHUB_LOGIN_PATTERN,
    MIN_TOKENS_BY_RARITY,
    NAME_BY_AGENT,
    Agent,
    GithubAuthorizationCode,
    GithubLoginKey,
    GithubProfile,
    GithubRequestError,
    InstallationAuthorization,
    InstallationId,
    InstallationNotFoundError,
    InvalidAuthorizationCodeError,
    InvalidWebhookError,
    OrganizationInstallationError,
    ProfileNotFoundError,
    ProfileStoreError,
    Rarity,
    VerifiedGithubUsername,
    heatmap,
    login_key,
)
from gittoken.github import (
    GithubApiClient,
    GithubApp,
    GithubOauthClient,
    create_github_api_client,
    create_github_avatar_client,
    create_github_oauth_client,
    github_app_install_url,
    github_sign_in_url,
    load_github_app_private_key,
    parse_webhook,
)
from gittoken.session import SESSION_LIFETIME
from gittoken.slack import SlackActivityClient, create_slack_activity_client

# Profiles are rescanned at most daily, so the CDN may keep these responses for a day.
_DAILY_CACHE_CONTROL = "public, max-age=0, s-maxage=86400, stale-while-revalidate=3600"
# GitHub's image proxy gives up after a few seconds, so a slower first scan answers with a placeholder.
_BADGE_LOOKUP_WAIT_SECONDS = 3
_SCANNING_CACHE_CONTROL = "public, max-age=0, s-maxage=60"
# Badge errors are drawn as a card with status 200, as a broken image explains nothing in a README.
_BADGE_ERROR_CACHE_CONTROL = "public, max-age=0, s-maxage=600"
_SLACK_WEBHOOK_URL_PREFIX = "https://hooks.slack.com/"
_NO_STORE = "no-store"
_NO_STORE_HEADERS = MappingProxyType({"Cache-Control": _NO_STORE})
_SESSION_COOKIE = "gittoken_session"
_SIGN_IN_STATE_COOKIE = "gittoken_sign_in_state"
_SIGN_IN_STATE_LIFETIME_SECONDS = 600


class ApiSettings(BaseSettings):
    # Validation errors would otherwise echo the raw settings, secrets included, into the logs.
    model_config = SettingsConfigDict(hide_input_in_errors=True, env_ignore_empty=True)

    github_token: SecretStr
    supabase_url: HttpUrl
    supabase_secret_key: SecretStr
    sentry_dsn: SecretStr = SecretStr("")
    github_app_id: PositiveInt
    github_app_private_key: SecretStr
    github_webhook_secret: SecretStr
    github_app_slug: str = Field(pattern="^[a-z0-9][a-z0-9-]*$")
    github_app_client_id: str = Field(min_length=1)
    github_app_client_secret: SecretStr
    slack_activity_webhook_url: SecretStr
    session_secret: SecretStr = Field(min_length=32)

    @property
    def github_app(self) -> GithubApp:
        return GithubApp(
            self.github_app_id,
            load_github_app_private_key(self.github_app_private_key),
            self.github_webhook_secret,
            self.github_app_slug,
            self.github_app_client_id,
            self.github_app_client_secret,
        )

    @field_validator("slack_activity_webhook_url")
    @classmethod
    def require_slack_webhook_url(cls, webhook_url: SecretStr) -> SecretStr:
        if not webhook_url.get_secret_value().startswith(_SLACK_WEBHOOK_URL_PREFIX):
            raise ValueError(
                f"SLACK_ACTIVITY_WEBHOOK_URL must start with {_SLACK_WEBHOOK_URL_PREFIX}"
            )
        return webhook_url


class ProfileTokensResponse(BaseModel):
    login: str
    total_tokens: int
    rarity: Rarity
    tokens_by_agent: dict[Agent, int]
    includes_private_repositories: bool


class SessionResponse(BaseModel):
    login: str
    is_app_installed: bool
    install_url: str


class MonthLabelResponse(BaseModel):
    week: int
    name: str


class ActivityResponse(BaseModel):
    """Levels run one per day from the Sunday that starts the 53-week window up to today (UTC), so day i sits in
    week column i // 7 and weekday row i % 7; 0 is no agent commits and 1 to 4 are the quartiles of tokens on
    active days. A month label's week is the column of the first Sunday in that month."""

    total_tokens: int
    agent_commits: int
    levels: list[Annotated[int, Field(ge=0, le=4)]]
    month_labels: list[MonthLabelResponse]


class CommitsResponse(BaseModel):
    """Levels run one per day from the Sunday that starts the 53-week window up to today (UTC), so
    day i sits in week column i // 7 and weekday row i % 7; 0 is no commits and 1 to 4 are the
    quartiles of commits on active days."""

    levels: list[Annotated[int, Field(ge=0, le=4)]]


class ProfileSearchEvent(BaseModel):
    login: Annotated[VerifiedGithubUsername, Field(pattern=GITHUB_LOGIN_PATTERN)]


class LeaderboardEntryResponse(BaseModel):
    login: str
    total_tokens: int
    rarity: Rarity


class AgentResponse(BaseModel):
    agent: Agent
    name: str


class RarityResponse(BaseModel):
    rarity: Rarity
    min_tokens: int


async def _lookup_or_http_error[Result](lookup: Awaitable[Result]) -> Result:
    try:
        return await lookup
    except ProfileNotFoundError as error:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, str(error), headers=_NO_STORE_HEADERS
        ) from error
    except (GithubRequestError, ProfileStoreError) as error:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "Profile lookup unavailable",
            headers=_NO_STORE_HEADERS,
        ) from error


def _svg_response(svg: str, cache_control: str) -> Response:
    return Response(
        svg,
        media_type="image/svg+xml",
        headers={"Cache-Control": cache_control, "X-Content-Type-Options": "nosniff"},
    )


def _badge_error_response(login: str, message: str, theme: Theme) -> Response:
    return _svg_response(render_error_card(login, message, theme), _BADGE_ERROR_CACHE_CONTROL)


async def _finish_lookup(lookup: asyncio.Task[GithubProfile]) -> None:
    with suppress(ProfileNotFoundError, GithubRequestError, ProfileStoreError):
        await lookup


class _RunningLookups[Result]:
    """Invariant: at most one running lookup per login in any casing, so concurrent requests
    share one lookup."""

    def __init__(
        self, lookup: Callable[[VerifiedGithubUsername], Coroutine[object, object, Result]]
    ) -> None:
        self._lookup = lookup
        self._running_lookup_by_login_key: dict[GithubLoginKey, asyncio.Task[Result]] = {}

    def start_or_join(self, login: VerifiedGithubUsername) -> asyncio.Task[Result]:
        key = login_key(login)
        if key not in self._running_lookup_by_login_key:
            self._running_lookup_by_login_key[key] = asyncio.create_task(self._lookup(login))
            self._running_lookup_by_login_key[key].add_done_callback(
                lambda _: self._running_lookup_by_login_key.pop(key)
            )
        return self._running_lookup_by_login_key[key]


async def _badge_response(
    login: VerifiedGithubUsername,
    theme: Theme,
    lookup: asyncio.Task[GithubProfile],
    background_tasks: BackgroundTasks,
    render_card: Callable[[GithubProfile], Awaitable[str]],
) -> Response:
    """Post: the card, an error card, or a scanning placeholder; always an SVG a README can show.
    A lookup still running after the badge wait is finished once the response is sent."""
    await asyncio.wait({lookup}, timeout=_BADGE_LOOKUP_WAIT_SECONDS)
    if lookup.done():
        try:
            svg = await render_card(lookup.result())
        except ProfileNotFoundError:
            return _badge_error_response(login, "No GitHub user with this name", theme)
        except GithubRequestError:
            return _badge_error_response(login, "GitHub is unavailable, retrying soon", theme)
        except ProfileStoreError:
            return _badge_error_response(login, "GitToken is unavailable, retrying soon", theme)
        return _svg_response(svg, _DAILY_CACHE_CONTROL)
    background_tasks.add_task(_finish_lookup, lookup)
    return _svg_response(render_scanning_card(login, theme), _SCANNING_CACHE_CONTROL)


async def _finish_sign_in(
    github_app: GithubApp,
    github_client: GithubApiClient,
    oauth_client: GithubOauthClient,
    session_secret: SecretStr,
    code: GithubAuthorizationCode,
) -> RedirectResponse:
    """Post: session cookie set; redirects to the profile, or to the install page when the app is
    not installed."""
    try:
        signed_in = await sign_in(oauth_client, github_client, github_app, session_secret, code)
    except InvalidAuthorizationCodeError as error:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, str(error), headers=_NO_STORE_HEADERS
        ) from error
    except GithubRequestError as error:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "GitHub sign-in unavailable", headers=_NO_STORE_HEADERS
        ) from error
    user = signed_in.session.user
    response = RedirectResponse(
        f"/{user.login}"
        if signed_in.session.is_app_installed
        else github_app_install_url(github_app, user.github_id),
        status.HTTP_303_SEE_OTHER,
        headers=_NO_STORE_HEADERS,
    )
    response.set_cookie(
        _SESSION_COOKIE,
        signed_in.session_token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        secure=True,
        samesite="lax",
    )
    response.delete_cookie(_SIGN_IN_STATE_COOKIE)
    return response


async def _finish_installation(
    github_app: GithubApp,
    github_client: GithubApiClient,
    oauth_client: GithubOauthClient,
    supabase_client: SupabaseClient,
    installation: InstallationAuthorization | InstallationId,
) -> RedirectResponse:
    """Post: the browser heads to the installation's profile. An InstallationAuthorization, which
    carries the code of a user who authorized the app, also has the profile rescanned."""
    try:
        match installation:
            case InstallationAuthorization():
                login = await finish_authorized_installation(
                    github_client, oauth_client, supabase_client, github_app, installation
                )
            case _:
                login = await find_installation_login(github_client, github_app, installation)
    except InvalidAuthorizationCodeError as error:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, str(error), headers=_NO_STORE_HEADERS
        ) from error
    except OrganizationInstallationError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error), headers=_NO_STORE_HEADERS
        ) from error
    except InstallationNotFoundError as error:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, str(error), headers=_NO_STORE_HEADERS
        ) from error
    except (GithubRequestError, ProfileStoreError) as error:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "GitHub App setup unavailable",
            headers=_NO_STORE_HEADERS,
        ) from error
    # A fresh key for the profile page to pass on to its API requests, past the CDN's
    # copies from before the install.
    return RedirectResponse(
        f"/{login}?connected={uuid4().hex[:8]}",
        status.HTTP_303_SEE_OTHER,
        headers=_NO_STORE_HEADERS,
    )


def _add_session_routes(
    app: FastAPI, github_app: GithubApp, github_client: GithubApiClient, session_secret: SecretStr
) -> None:
    @app.get("/v1/session/sign-in")
    def start_sign_in() -> RedirectResponse:
        """GitHub sends the browser back to /v1/github-app/setup."""
        state = secrets.token_urlsafe(32)
        response = RedirectResponse(
            github_sign_in_url(github_app, state),
            status.HTTP_303_SEE_OTHER,
            headers=_NO_STORE_HEADERS,
        )
        response.set_cookie(
            _SIGN_IN_STATE_COOKIE,
            state,
            max_age=_SIGN_IN_STATE_LIFETIME_SECONDS,
            httponly=True,
            secure=True,
            samesite="lax",
        )
        return response

    @app.get("/v1/session")
    async def get_session(
        response: Response,
        session_token: Annotated[str | None, Cookie(alias=_SESSION_COOKIE)] = None,
    ) -> SessionResponse | None:
        """Post: null when the browser holds no valid session."""
        response.headers["Cache-Control"] = _NO_STORE
        try:
            session = (
                await find_session(github_client, github_app, session_secret, session_token)
                if session_token is not None
                else None
            )
        except GithubRequestError as error:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, "Session unavailable", headers=_NO_STORE_HEADERS
            ) from error
        if session is not None:
            return SessionResponse(
                login=session.user.login,
                is_app_installed=session.is_app_installed,
                install_url=github_app_install_url(github_app, session.user.github_id),
            )
        return None

    @app.post("/v1/session/sign-out", status_code=status.HTTP_204_NO_CONTENT)
    def sign_out(response: Response) -> None:
        response.headers["Cache-Control"] = _NO_STORE
        response.delete_cookie(_SESSION_COOKIE)


def _add_github_app_routes(
    app: FastAPI,
    github_app: GithubApp,
    supabase_client: SupabaseClient,
    finish_installation: Callable[
        [InstallationAuthorization | InstallationId], Awaitable[RedirectResponse]
    ],
    finish_sign_in: Callable[[GithubAuthorizationCode], Awaitable[RedirectResponse]],
) -> None:
    @app.get("/v1/github-app/setup")
    async def finish_github_authorization(
        installation_id: Annotated[InstallationId | None, Query(gt=0)] = None,
        code: Annotated[GithubAuthorizationCode | None, Query(min_length=1)] = None,
        state: Annotated[str | None, Query(min_length=1)] = None,
        error: Annotated[str | None, Query(min_length=1)] = None,
        sign_in_state: Annotated[str | None, Cookie(alias=_SIGN_IN_STATE_COOKIE)] = None,
    ) -> RedirectResponse:
        """GitHub sends the browser here after an install or a repository change, with
        installation_id and with code when the user authorized the app, or after a sign-in started
        at /v1/session/sign-in, with code and the state that route kept in a cookie, or with
        error when the user declined."""
        if error is not None:
            return RedirectResponse("/", status.HTTP_303_SEE_OTHER, headers=_NO_STORE_HEADERS)
        if installation_id is not None:
            return await finish_installation(
                InstallationAuthorization(installation_id, code)
                if code is not None
                else installation_id
            )
        if (
            code is not None
            and state is not None
            and sign_in_state is not None
            and secrets.compare_digest(state, sign_in_state)
        ):
            return await finish_sign_in(code)
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Sign-in expired; start again from GitToken",
            headers=_NO_STORE_HEADERS,
        )

    @app.post("/v1/github-app/webhook", status_code=status.HTTP_204_NO_CONTENT)
    async def receive_github_webhook(
        request: Request,
        x_github_event: Annotated[str, Header()],
        x_hub_signature_256: Annotated[str, Header()],
    ) -> None:
        try:
            withdrawal = parse_webhook(
                github_app.webhook_secret,
                x_github_event,
                x_hub_signature_256,
                await request.body(),
            )
        except InvalidWebhookError as error:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
        if withdrawal is not None:
            try:
                await withdraw_consent(supabase_client, withdrawal)
            except ProfileStoreError as error:
                raise HTTPException(
                    status.HTTP_502_BAD_GATEWAY,
                    "Profiles covering withdrawn repositories could not be deleted",
                ) from error


def _add_commits_route(app: FastAPI, commit_lookups: _RunningLookups[tuple[int, ...]]) -> None:
    @app.get("/v1/users/{login}/commits")
    async def get_user_commits(
        login: Annotated[VerifiedGithubUsername, Path(pattern=GITHUB_LOGIN_PATTERN)],
        response: Response,
    ) -> CommitsResponse:
        levels = await _lookup_or_http_error(asyncio.shield(commit_lookups.start_or_join(login)))
        response.headers["Cache-Control"] = _DAILY_CACHE_CONTROL
        return CommitsResponse(levels=list(levels))


def _add_profile_search_route(app: FastAPI, slack_client: SlackActivityClient) -> None:
    @app.post("/v1/events/profile-search", status_code=status.HTTP_202_ACCEPTED)
    async def receive_profile_search(event: ProfileSearchEvent) -> None:
        """The site sends this when a visitor submits a search. The Slack message is sent before
        answering, within its two-second timeout, as a serverless function may be frozen once it
        has answered; a failed send still answers 202."""
        await report_profile_search(slack_client, event.login)


def _add_catalog_routes(app: FastAPI) -> None:
    @app.get("/v1/agents")
    def get_agents() -> list[AgentResponse]:
        return [AgentResponse(agent=agent, name=name) for agent, name in NAME_BY_AGENT.items()]

    @app.get("/v1/rarities")
    def get_rarities() -> list[RarityResponse]:
        """Post: lowest rarity first."""
        return [
            RarityResponse(rarity=rarity, min_tokens=min_tokens)
            for rarity, min_tokens in MIN_TOKENS_BY_RARITY.items()
        ]


def create_app() -> FastAPI:
    settings = ApiSettings()
    logger.remove()
    logger.add(sys.stderr, serialize=True, diagnose=False, backtrace=False)
    if settings.sentry_dsn.get_secret_value():
        sentry_sdk.init(
            dsn=settings.sentry_dsn.get_secret_value(),
            default_integrations=False,
            integrations=[
                LoguruIntegration(
                    level=None,
                    event_level=logging.WARNING,
                    sentry_logs_level=None,
                    capture_sentry_logs=False,
                )
            ],
            send_default_pii=False,
            include_local_variables=False,
            traces_sample_rate=1.0,
        )
    github_app = settings.github_app
    github_client = create_github_api_client(settings.github_token)
    avatar_client = create_github_avatar_client()
    oauth_client = create_github_oauth_client()
    supabase_client = create_supabase_client(settings.supabase_url, settings.supabase_secret_key)
    slack_client = create_slack_activity_client(settings.slack_activity_webhook_url)

    @asynccontextmanager
    async def close_clients_on_shutdown(_: FastAPI) -> AsyncIterator[None]:
        yield
        await github_client.aclose()
        await avatar_client.aclose()
        await oauth_client.aclose()
        await supabase_client.aclose()
        await slack_client.aclose()

    app = FastAPI(title="GitToken", lifespan=close_clients_on_shutdown)
    profile_lookups = _RunningLookups(
        partial(lookup_profile, github_client, supabase_client, github_app)
    )

    @app.get("/v1/users/{login}")
    async def get_user_tokens(
        login: Annotated[VerifiedGithubUsername, Path(pattern=GITHUB_LOGIN_PATTERN)],
        response: Response,
    ) -> ProfileTokensResponse:
        profile = await _lookup_or_http_error(asyncio.shield(profile_lookups.start_or_join(login)))
        response.headers["Cache-Control"] = _DAILY_CACHE_CONTROL
        return ProfileTokensResponse(
            login=profile.login,
            total_tokens=profile.total_tokens,
            rarity=profile.rarity,
            tokens_by_agent=profile.tokens_by_agent,
            includes_private_repositories=profile.includes_private_repositories,
        )

    @app.get("/v1/users/{login}/activity")
    async def get_user_activity(
        login: Annotated[VerifiedGithubUsername, Path(pattern=GITHUB_LOGIN_PATTERN)],
        response: Response,
    ) -> ActivityResponse:
        profile = await _lookup_or_http_error(asyncio.shield(profile_lookups.start_or_join(login)))
        activity_heatmap = heatmap(profile, today_utc())
        response.headers["Cache-Control"] = _DAILY_CACHE_CONTROL
        return ActivityResponse(
            total_tokens=activity_heatmap.total_tokens,
            agent_commits=activity_heatmap.agent_commits,
            levels=[cell.level for cell in activity_heatmap.cells],
            month_labels=[
                MonthLabelResponse(week=label.week, name=label.name)
                for label in activity_heatmap.month_labels
            ],
        )

    _add_commits_route(app, _RunningLookups(partial(lookup_commit_levels, github_client)))
    _add_profile_search_route(app, slack_client)

    @app.get("/v1/badges/{login}.svg")
    async def get_badge(
        login: Annotated[VerifiedGithubUsername, Path(pattern=GITHUB_LOGIN_PATTERN)],
        background_tasks: BackgroundTasks,
        theme: Theme = Theme.DARK,
    ) -> Response:
        async def render_card(profile: GithubProfile) -> str:
            return render_badge(profile, theme)

        return await _badge_response(
            login,
            theme,
            profile_lookups.start_or_join(login),
            background_tasks,
            render_card,
        )

    @app.get("/v1/badges/{login}/profile.svg")
    async def get_profile_card(
        login: Annotated[VerifiedGithubUsername, Path(pattern=GITHUB_LOGIN_PATTERN)],
        background_tasks: BackgroundTasks,
        theme: Theme = Theme.DARK,
    ) -> Response:
        async def render_card(profile: GithubProfile) -> str:
            avatar = await fetch_profile_avatar(avatar_client, login)
            return render_profile_card(profile, avatar, theme)

        return await _badge_response(
            login,
            theme,
            profile_lookups.start_or_join(login),
            background_tasks,
            render_card,
        )

    @app.get("/v1/badges/{login}/wide-profile.svg")
    async def get_wide_profile_card(
        login: Annotated[VerifiedGithubUsername, Path(pattern=GITHUB_LOGIN_PATTERN)],
        background_tasks: BackgroundTasks,
        theme: Theme = Theme.DARK,
    ) -> Response:
        async def render_card(profile: GithubProfile) -> str:
            avatar = await fetch_profile_avatar(avatar_client, login)
            return render_wide_profile_card(profile, avatar, theme)

        return await _badge_response(
            login,
            theme,
            profile_lookups.start_or_join(login),
            background_tasks,
            render_card,
        )

    @app.get("/v1/badges/{login}/activity.svg")
    async def get_activity_heatmap(
        login: Annotated[VerifiedGithubUsername, Path(pattern=GITHUB_LOGIN_PATTERN)],
        background_tasks: BackgroundTasks,
        theme: Theme = Theme.DARK,
    ) -> Response:
        async def render_card(profile: GithubProfile) -> str:
            return render_heatmap(profile, theme, today_utc())

        return await _badge_response(
            login,
            theme,
            profile_lookups.start_or_join(login),
            background_tasks,
            render_card,
        )

    @app.get("/v1/leaderboard")
    async def get_leaderboard(response: Response) -> list[LeaderboardEntryResponse]:
        try:
            entries = await fetch_fresh_leaderboard(supabase_client)
        except ProfileStoreError as error:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                "Leaderboard unavailable",
                headers=_NO_STORE_HEADERS,
            ) from error

        response.headers["Cache-Control"] = (
            "public, max-age=0, s-maxage=60, stale-while-revalidate=300"
        )
        return [
            LeaderboardEntryResponse(
                login=entry.login, total_tokens=entry.total_tokens, rarity=entry.rarity
            )
            for entry in entries
        ]

    _add_github_app_routes(
        app,
        github_app,
        supabase_client,
        partial(_finish_installation, github_app, github_client, oauth_client, supabase_client),
        partial(_finish_sign_in, github_app, github_client, oauth_client, settings.session_secret),
    )
    _add_session_routes(app, github_app, github_client, settings.session_secret)
    _add_catalog_routes(app)
    app.frontend("/", directory="frontend/dist")
    return app


app = create_app()
