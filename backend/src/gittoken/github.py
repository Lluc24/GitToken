import asyncio
import hmac
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from types import MappingProxyType
from typing import Literal, NewType, Self
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    SecretStr,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from gittoken.domain import (
    GITHUB_LOGIN_PATTERN,
    AccountDisconnected,
    AgentCommit,
    Avatar,
    ConsentWithdrawal,
    GithubAuthorizationCode,
    GithubProfile,
    GithubRequestError,
    GithubUser,
    GithubUserId,
    InstallationId,
    InstallationNotFoundError,
    InvalidAuthorizationCodeError,
    InvalidWebhookError,
    OrganizationInstallationError,
    PersonalInstallation,
    ProfileNotFoundError,
    RepositoriesRevoked,
    RepositoryId,
    VerifiedGithubUsername,
    find_agent,
    profile_from_commits,
)

_API_URL = "https://api.github.com"
_AVATAR_URL = "https://avatars.githubusercontent.com"
_OAUTH_URL = "https://github.com"
# Twice the 276-pixel photo on the profile card, for high-density screens.
_AVATAR_SIZE_PIXELS = 552
_AVATAR_MEDIA_TYPES = frozenset({"image/png", "image/jpeg", "image/gif"})
_TIMEOUT_SECONDS = 30
_MAXIMUM_CONCURRENT_REPOSITORIES = 8
_COMMITS_SINCE = datetime(2025, 1, 1, tzinfo=UTC)
# GitHub rejects app tokens that expire more than 10 minutes ahead; a minute back absorbs clock drift.
_APP_TOKEN_ISSUED_EARLIER = timedelta(minutes=1)
_APP_TOKEN_LIFETIME = timedelta(minutes=9)
_REST_HEADERS = MappingProxyType(
    {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
)
_REPOSITORIES_PER_PAGE = 100

GithubApiClient = NewType("GithubApiClient", httpx.AsyncClient)

# A client for GitHub's OAuth host; a separate client so the API token never reaches it.
GithubOauthClient = NewType("GithubOauthClient", httpx.AsyncClient)

# A client for GitHub's avatar host; a separate client so the API token never reaches it.
GithubAvatarClient = NewType("GithubAvatarClient", httpx.AsyncClient)

_RepositoryNodeId = NewType("_RepositoryNodeId", str)


@dataclass(frozen=True)
class GithubApp:
    id: int
    private_key: RSAPrivateKey
    webhook_secret: SecretStr
    slug: str
    client_id: str
    client_secret: SecretStr


def github_app_install_url(github_app: GithubApp, github_id: GithubUserId) -> str:
    """Post: the page that installs the app on that account, skipping GitHub's account picker.
    GitHub answers 404 to anyone who cannot install on that account."""
    return f"https://github.com/apps/{github_app.slug}/installations/new/permissions?target_id={github_id}"


def github_sign_in_url(github_app: GithubApp, state: str) -> str:
    """Post: GitHub hands state back with the authorization code."""
    return f"{_OAUTH_URL}/login/oauth/authorize?{urlencode({'client_id': github_app.client_id, 'state': state})}"


def load_github_app_private_key(private_key_pem: SecretStr) -> RSAPrivateKey:
    """Post: the RSA key, or ValueError naming what the PEM holds instead."""
    private_key = load_pem_private_key(private_key_pem.get_secret_value().encode(), password=None)
    if isinstance(private_key, RSAPrivateKey):
        return private_key
    raise ValueError(f"GITHUB_APP_PRIVATE_KEY holds a {type(private_key).__name__}, not an RSA key")


def create_github_api_client(token: SecretStr) -> GithubApiClient:
    return GithubApiClient(
        httpx.AsyncClient(
            base_url=_API_URL,
            headers={"Authorization": f"Bearer {token.get_secret_value()}"},
            timeout=httpx.Timeout(_TIMEOUT_SECONDS, pool=None),
        )
    )


def create_github_oauth_client() -> GithubOauthClient:
    return GithubOauthClient(
        httpx.AsyncClient(
            base_url=_OAUTH_URL, headers={"Accept": "application/json"}, timeout=_TIMEOUT_SECONDS
        )
    )


def create_github_avatar_client() -> GithubAvatarClient:
    return GithubAvatarClient(
        httpx.AsyncClient(base_url=_AVATAR_URL, timeout=_TIMEOUT_SECONDS, follow_redirects=True)
    )


_REPOSITORIES_QUERY = """
query($login: String!, $cursor: String) {
  user(login: $login) {
    databaseId
    login
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC,
                 orderBy: {field: PUSHED_AT, direction: DESC}, after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes { id pushedAt }
    }
  }
}
"""

_COMMITS_QUERY = """
query($repositoryId: ID!, $since: GitTimestamp!, $cursor: String) {
  node(id: $repositoryId) {
    ... on Repository {
      defaultBranchRef {
        target {
          ... on Commit {
            history(first: 100, since: $since, after: $cursor) {
              pageInfo { hasNextPage endCursor }
              nodes { additions authoredDate authors(first: 100) { pageInfo { hasNextPage endCursor } nodes { email } } }
            }
          }
        }
      }
    }
  }
}
"""


# GitHub counts a commit here when it is on a repository's default branch and authored with an email linked
# to the account.
_COMMIT_CONTRIBUTIONS_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!, $maxRepositories: Int!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      commitContributionsByRepository(maxRepositories: $maxRepositories) {
        contributions(first: 100) {
          pageInfo { hasNextPage endCursor }
          nodes { occurredAt commitCount }
        }
      }
    }
  }
}
"""
# A repository has one contribution per active day, so a period shorter than a page of 100 needs no paging.
_CONTRIBUTION_PERIOD = timedelta(weeks=8)
# GitHub's cap on commitContributionsByRepository.
_MAX_REPOSITORIES_PER_COLLECTION = 100
_MIN_CONTRIBUTION_PERIOD = timedelta(weeks=1)


class _Repository(BaseModel):
    node_id: _RepositoryNodeId = Field(alias="id")
    pushed_at: AwareDatetime | None = Field(alias="pushedAt")


class _PageInfo(BaseModel):
    has_next_page: bool = Field(alias="hasNextPage")
    end_cursor: str | None = Field(alias="endCursor")

    @model_validator(mode="after")
    def validate_cursor(self) -> Self:
        if self.has_next_page and not self.end_cursor:
            raise ValueError("a next page requires a non-empty cursor")
        return self

    @property
    def next_cursor(self) -> str | None:
        """Post: the non-empty cursor of the next page, or None on the last page."""
        return self.end_cursor if self.has_next_page else None


class _Repositories(BaseModel):
    page_info: _PageInfo = Field(alias="pageInfo")
    nodes: list[_Repository]


class _User(BaseModel):
    database_id: int = Field(alias="databaseId")
    login: str = Field(pattern=GITHUB_LOGIN_PATTERN)
    repositories: _Repositories


class _UserData(BaseModel):
    user: _User | None


class _GraphqlError(BaseModel):
    message: str
    type: str | None = None
    path: tuple[str | int, ...] = ()

    @property
    def is_missing_user(self) -> bool:
        return self.type == "NOT_FOUND" and self.path == ("user",)


class _GraphqlResponse(BaseModel):
    data: object = None
    errors: list[_GraphqlError] = Field(default_factory=list)


class _Author(BaseModel):
    email: str


class _Authors(BaseModel):
    page_info: _PageInfo = Field(alias="pageInfo")
    nodes: list[_Author]

    @model_validator(mode="after")
    def validate_complete_authors(self) -> Self:
        if self.page_info.has_next_page:
            raise ValueError("a commit requires its complete author list")
        return self


class _Commit(BaseModel):
    additions: int = Field(strict=True, ge=0)
    authored_date: AwareDatetime = Field(alias="authoredDate")
    authors: _Authors


class _History(BaseModel):
    page_info: _PageInfo = Field(alias="pageInfo")
    nodes: list[_Commit]


class _Target(BaseModel):
    history: _History


class _Branch(BaseModel):
    target: _Target


class _RepositoryCommits(BaseModel):
    default_branch: _Branch | None = Field(alias="defaultBranchRef")


class _CommitsData(BaseModel):
    node: _RepositoryCommits


class _CommitContribution(BaseModel):
    occurred_at: AwareDatetime = Field(alias="occurredAt")
    commit_count: int = Field(strict=True, ge=0, alias="commitCount")


class _CommitContributions(BaseModel):
    page_info: _PageInfo = Field(alias="pageInfo")
    nodes: list[_CommitContribution]

    @model_validator(mode="after")
    def validate_complete_contributions(self) -> Self:
        if self.page_info.has_next_page:
            raise ValueError("a period requires all of a repository's contributions on one page")
        return self


class _RepositoryCommitContributions(BaseModel):
    contributions: _CommitContributions


class _ContributionsCollection(BaseModel):
    commit_contributions_by_repository: list[_RepositoryCommitContributions] = Field(
        alias="commitContributionsByRepository"
    )


class _ContributingUser(BaseModel):
    contributions_collection: _ContributionsCollection = Field(alias="contributionsCollection")


class _ContributionsData(BaseModel):
    user: _ContributingUser | None


def _is_pushed_since_commits_start(pushed_at: datetime | None) -> bool:
    return pushed_at is not None and pushed_at >= _COMMITS_SINCE


def _is_pushed_before_commits_start(pushed_at: datetime | None) -> bool:
    return pushed_at is not None and pushed_at < _COMMITS_SINCE


async def _query(
    github_client: GithubApiClient,
    query: str,
    variables: Mapping[str, str | int | None],
    headers: Mapping[str, str],
) -> object:
    try:
        response = await github_client.post(
            "/graphql", json={"query": query, "variables": variables}, headers=headers
        )
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise GithubRequestError("GitHub could not answer the GraphQL query") from error
    try:
        result = _GraphqlResponse.model_validate_json(response.content)
    except ValidationError as error:
        raise GithubRequestError("GitHub returned an invalid GraphQL response") from error
    if any(not error.is_missing_user for error in result.errors) or result.data is None:
        raise GithubRequestError("GitHub could not complete the profile lookup")
    return result.data


async def _scan_repository(
    github_client: GithubApiClient,
    repository_node_id: _RepositoryNodeId,
    headers: Mapping[str, str],
) -> tuple[AgentCommit, ...]:
    """Post: the agent commits on the default branch since 2025, each on its UTC authored day."""
    agent_commits: list[AgentCommit] = []
    cursor: str | None = None
    seen_cursors: set[str | None] = set()
    has_next_page = True
    while has_next_page:
        variables = {
            "repositoryId": repository_node_id,
            "since": _COMMITS_SINCE.isoformat(),
            "cursor": cursor,
        }
        try:
            data = _CommitsData.model_validate(
                await _query(github_client, _COMMITS_QUERY, variables, headers)
            )
        except ValidationError as error:
            raise GithubRequestError("GitHub returned invalid commit data") from error
        next_cursor: str | None = None
        if data.node.default_branch is not None:
            history = data.node.default_branch.target.history
            for commit in history.nodes:
                agent = find_agent(author.email for author in commit.authors.nodes)
                if agent is not None:
                    agent_commits.append(
                        AgentCommit(
                            agent, commit.authored_date.astimezone(UTC).date(), commit.additions
                        )
                    )
            next_cursor = history.page_info.next_cursor
        if next_cursor in seen_cursors:
            raise GithubRequestError("GitHub repeated a commit pagination cursor")
        seen_cursors.add(next_cursor)
        cursor = next_cursor
        has_next_page = next_cursor is not None
    return tuple(agent_commits)


@dataclass(frozen=True)
class _PublicRepositories:
    github_id: GithubUserId
    login: VerifiedGithubUsername
    repository_node_ids: tuple[_RepositoryNodeId, ...]


async def _fetch_public_repositories(
    github_client: GithubApiClient, login: VerifiedGithubUsername
) -> _PublicRepositories:
    """Post: the account, with its login in GitHub's casing, and its public non-fork repositories
    pushed since 2025."""
    repository_node_ids: list[_RepositoryNodeId] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    while True:
        try:
            data = _UserData.model_validate(
                await _query(
                    github_client, _REPOSITORIES_QUERY, {"login": login, "cursor": cursor}, {}
                )
            )
        except ValidationError as error:
            raise GithubRequestError("GitHub returned invalid repository data") from error
        if data.user is None:
            raise ProfileNotFoundError(f"no GitHub user named {login!r}")
        page = data.user.repositories
        repository_node_ids.extend(
            repository.node_id
            for repository in page.nodes
            if _is_pushed_since_commits_start(repository.pushed_at)
        )
        next_cursor = page.page_info.next_cursor
        # The query lists the most recently pushed first, so one older repository ends the listing.
        if next_cursor is None or any(
            _is_pushed_before_commits_start(repository.pushed_at) for repository in page.nodes
        ):
            return _PublicRepositories(
                GithubUserId(data.user.database_id),
                VerifiedGithubUsername(data.user.login),
                tuple(repository_node_ids),
            )
        if next_cursor in seen_cursors:
            raise GithubRequestError("GitHub repeated a repository pagination cursor")
        seen_cursors.add(next_cursor)
        cursor = next_cursor


async def _scan_repositories(
    github_client: GithubApiClient,
    repository_node_ids: tuple[_RepositoryNodeId, ...],
    headers: Mapping[str, str],
) -> tuple[AgentCommit, ...]:
    """Post: the agent commits of every repository in repository_node_ids."""
    pending_repositories = iter(enumerate(repository_node_ids))
    scans: list[tuple[AgentCommit, ...]] = [() for _ in repository_node_ids]

    async def scan_next_repositories() -> None:
        for index, repository_node_id in pending_repositories:
            scans[index] = await _scan_repository(github_client, repository_node_id, headers)

    try:
        async with asyncio.TaskGroup() as workers:
            for _ in range(min(_MAXIMUM_CONCURRENT_REPOSITORIES, len(repository_node_ids))):
                workers.create_task(scan_next_repositories())
    except* GithubRequestError as scan_errors:
        raise GithubRequestError("GitHub could not complete the repository scan") from scan_errors
    return tuple(commit for scan in scans for commit in scan)


class _Account(BaseModel):
    id: int
    login: str = Field(pattern=GITHUB_LOGIN_PATTERN)
    type: Literal["User", "Organization"]


class _Installation(BaseModel):
    id: int
    account: _Account
    suspended_at: str | None


class _InstallationToken(BaseModel):
    token: SecretStr


class _Owner(BaseModel):
    id: int


class _InstallationRepository(BaseModel):
    id: int = Field(gt=0)
    node_id: _RepositoryNodeId
    private: bool
    fork: bool
    pushed_at: AwareDatetime | None
    owner: _Owner


class _InstallationRepositories(BaseModel):
    total_count: int = Field(ge=0)
    repositories: list[_InstallationRepository]


_INSTALLATION_TOKEN = TypeAdapter(_InstallationToken)
_INSTALLATION_REPOSITORIES = TypeAdapter(_InstallationRepositories)


async def _request_rest[Body](
    client: GithubApiClient | GithubOauthClient,
    request: httpx.Request,
    body_adapter: TypeAdapter[Body],
) -> Body:
    try:
        response = await client.send(request)
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise GithubRequestError(
            f"GitHub could not complete {request.method} {request.url.path}"
        ) from error
    try:
        return body_adapter.validate_json(response.content)
    except ValidationError as error:
        raise GithubRequestError(f"GitHub answered {request.url.path} unexpectedly") from error


def _app_authorization(github_app: GithubApp, now: datetime) -> dict[str, str]:
    app_token = jwt.encode(
        {
            "iat": int((now - _APP_TOKEN_ISSUED_EARLIER).timestamp()),
            "exp": int((now + _APP_TOKEN_LIFETIME).timestamp()),
            "iss": str(github_app.id),
        },
        github_app.private_key,
        algorithm="RS256",
    )
    return {**_REST_HEADERS, "Authorization": f"Bearer {app_token}"}


async def _fetch_installation(
    github_client: GithubApiClient, app_authorization: Mapping[str, str], path: str
) -> _Installation | None:
    """Post: the installation at path, or None when GitHub has no such installation."""
    request = github_client.build_request("GET", path, headers=app_authorization)
    try:
        response = await github_client.send(request)
    except httpx.HTTPError as error:
        raise GithubRequestError(f"GitHub could not look up {path}") from error
    if response.status_code != httpx.codes.NOT_FOUND:
        try:
            response.raise_for_status()
            return _Installation.model_validate_json(response.content)
        except (httpx.HTTPError, ValidationError) as error:
            raise GithubRequestError(f"GitHub answered {path} unexpectedly") from error
    return None


async def _fetch_installation_repositories(
    github_client: GithubApiClient, installation_authorization: Mapping[str, str]
) -> list[_InstallationRepository]:
    repositories: list[_InstallationRepository] = []
    page = 1
    while True:
        request = github_client.build_request(
            "GET",
            "/installation/repositories",
            params={"per_page": _REPOSITORIES_PER_PAGE, "page": page},
            headers=installation_authorization,
        )
        body = await _request_rest(github_client, request, _INSTALLATION_REPOSITORIES)
        repositories.extend(body.repositories)
        if len(repositories) >= body.total_count or not body.repositories:
            return repositories
        page += 1


async def fetch_personal_installation(
    github_client: GithubApiClient,
    github_app: GithubApp,
    installation_id: InstallationId,
    now: datetime,
) -> PersonalInstallation:
    """Post: the installation's personal account, InstallationNotFoundError when the app has no
    such installation, or OrganizationInstallationError for an organization's installation."""
    installation = await _fetch_installation(
        github_client,
        _app_authorization(github_app, now),
        f"/app/installations/{installation_id}",
    )
    if installation is not None:
        if installation.account.type == "Organization":
            raise OrganizationInstallationError(
                f"GitToken scans personal accounts only, and {installation.account.login} is an "
                f"organization. Uninstall the GitHub App from {installation.account.login}'s "
                "settings."
            )
        return PersonalInstallation(
            GithubUserId(installation.account.id),
            VerifiedGithubUsername(installation.account.login),
        )
    raise InstallationNotFoundError(f"the GitHub App has no installation {installation_id}")


class _UserAccessToken(BaseModel):
    access_token: SecretStr


class _BadVerificationCode(BaseModel):
    error: Literal["bad_verification_code"]


class _AuthenticatedUser(BaseModel):
    id: int
    login: str = Field(pattern=GITHUB_LOGIN_PATTERN)


_ACCESS_TOKEN_ANSWER = TypeAdapter(_UserAccessToken | _BadVerificationCode)
_AUTHENTICATED_USER = TypeAdapter(_AuthenticatedUser)


async def _revoke_user_token(
    github_client: GithubApiClient, github_app: GithubApp, access_token: str
) -> None:
    try:
        response = await github_client.request(
            "DELETE",
            f"/applications/{github_app.client_id}/token",
            json={"access_token": access_token},
            headers=_REST_HEADERS,
            auth=httpx.BasicAuth(github_app.client_id, github_app.client_secret.get_secret_value()),
        )
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise GithubRequestError("GitHub could not revoke the user's token") from error


async def fetch_authorizing_user(
    oauth_client: GithubOauthClient,
    github_client: GithubApiClient,
    github_app: GithubApp,
    code: GithubAuthorizationCode,
) -> GithubUser:
    """Post: the GitHub user who authorized the app with code, or
    InvalidAuthorizationCodeError for a used, expired or forged code. Any other OAuth answer
    raises GithubRequestError. The user's token is revoked whether or not reading the user
    worked."""
    token_request = oauth_client.build_request(
        "POST",
        "/login/oauth/access_token",
        data={
            "client_id": github_app.client_id,
            "client_secret": github_app.client_secret.get_secret_value(),
            "code": code,
        },
    )
    answer = await _request_rest(oauth_client, token_request, _ACCESS_TOKEN_ANSWER)
    if isinstance(answer, _BadVerificationCode):
        raise InvalidAuthorizationCodeError("The GitHub authorization code is used or expired")
    access_token = answer.access_token.get_secret_value()
    user_request = github_client.build_request(
        "GET", "/user", headers={**_REST_HEADERS, "Authorization": f"Bearer {access_token}"}
    )
    try:
        user = await _request_rest(github_client, user_request, _AUTHENTICATED_USER)
    finally:
        await _revoke_user_token(github_client, github_app, access_token)
    return GithubUser(GithubUserId(user.id), VerifiedGithubUsername(user.login))


async def _revoke_installation_token(
    github_client: GithubApiClient, installation_authorization: Mapping[str, str]
) -> None:
    try:
        response = await github_client.delete(
            "/installation/token", headers=installation_authorization
        )
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise GithubRequestError("GitHub could not revoke the installation token") from error


async def _fetch_active_installation(
    github_client: GithubApiClient,
    github_app: GithubApp,
    login: VerifiedGithubUsername,
    now: datetime,
) -> _Installation | None:
    """Post: the installation on the login's account, or None when the account has not installed
    the app or GitHub suspended the installation."""
    installation = await _fetch_installation(
        github_client, _app_authorization(github_app, now), f"/users/{login}/installation"
    )
    if installation is not None and installation.suspended_at is None:
        return installation
    return None


async def has_active_installation(
    github_client: GithubApiClient, github_app: GithubApp, user: GithubUser, now: datetime
) -> bool:
    """Post: whether the app is installed, and not suspended, on that user's own account."""
    installation = await _fetch_active_installation(github_client, github_app, user.login, now)
    return installation is not None and installation.account.id == user.github_id


@dataclass(frozen=True)
class _PrivateCommits:
    repository_ids: tuple[RepositoryId, ...]
    commits: tuple[AgentCommit, ...]


async def _fetch_private_commits(
    github_client: GithubApiClient,
    github_app: GithubApp,
    github_id: GithubUserId,
    login: VerifiedGithubUsername,
    now: datetime,
) -> _PrivateCommits:
    """Post: the agent commits since 2025 in every private non-fork repository the account owns
    and granted to the app; none when the account has not installed it or GitHub suspended the
    installation. The installation token is revoked before returning or raising."""
    private_commits = _PrivateCommits((), ())
    installation = await _fetch_active_installation(github_client, github_app, login, now)
    if installation is not None:
        if installation.account.id != github_id:
            raise GithubRequestError(f"the installation of {login!r} is on another account")
        token_request = github_client.build_request(
            "POST",
            f"/app/installations/{installation.id}/access_tokens",
            headers=_app_authorization(github_app, now),
        )
        installation_token = await _request_rest(github_client, token_request, _INSTALLATION_TOKEN)
        installation_authorization = {
            **_REST_HEADERS,
            "Authorization": f"Bearer {installation_token.token.get_secret_value()}",
        }
        try:
            repositories = [
                repository
                for repository in await _fetch_installation_repositories(
                    github_client, installation_authorization
                )
                if repository.private
                and not repository.fork
                and repository.owner.id == github_id
                and _is_pushed_since_commits_start(repository.pushed_at)
            ]
            private_commits = _PrivateCommits(
                tuple(RepositoryId(repository.id) for repository in repositories),
                await _scan_repositories(
                    github_client,
                    tuple(repository.node_id for repository in repositories),
                    installation_authorization,
                ),
            )
        finally:
            await _revoke_installation_token(github_client, installation_authorization)
    return private_commits


async def fetch_github_profile(
    github_client: GithubApiClient,
    github_app: GithubApp,
    login: VerifiedGithubUsername,
    now: datetime,
) -> GithubProfile:
    """Post: the agent commits since 2025 across the account's public non-fork repositories and
    the private ones it granted to the app, under its login in GitHub's casing, or
    ProfileNotFoundError. Failed or incomplete GitHub responses raise GithubRequestError."""
    public_repositories = await _fetch_public_repositories(github_client, login)
    try:
        async with asyncio.TaskGroup() as scans:
            public_scan = scans.create_task(
                _scan_repositories(github_client, public_repositories.repository_node_ids, {})
            )
            private_scan = scans.create_task(
                _fetch_private_commits(
                    github_client,
                    github_app,
                    public_repositories.github_id,
                    public_repositories.login,
                    now,
                )
            )
    except* GithubRequestError as scan_errors:
        raise GithubRequestError("GitHub could not complete the profile scan") from scan_errors
    private_commits = private_scan.result()
    return profile_from_commits(
        public_repositories.github_id,
        public_repositories.login,
        (*public_scan.result(), *private_commits.commits),
        private_commits.repository_ids,
    )


async def _fetch_period_repositories(
    github_client: GithubApiClient,
    login: VerifiedGithubUsername,
    since: datetime,
    until: datetime,
) -> tuple[_RepositoryCommitContributions, ...]:
    """Pre: until is less than 100 days after since."""
    variables: dict[str, str | int] = {
        "login": login,
        "from": since.isoformat(),
        "to": until.isoformat(),
        "maxRepositories": _MAX_REPOSITORIES_PER_COLLECTION,
    }
    try:
        data = _ContributionsData.model_validate(
            await _query(github_client, _COMMIT_CONTRIBUTIONS_QUERY, variables, {})
        )
    except ValidationError as error:
        raise GithubRequestError("GitHub returned invalid commit contribution data") from error
    if data.user is None:
        raise ProfileNotFoundError(f"no GitHub user named {login!r}")
    return tuple(data.user.contributions_collection.commit_contributions_by_repository)


async def _fetch_period_commit_contributions(
    github_client: GithubApiClient,
    login: VerifiedGithubUsername,
    since: datetime,
    until: datetime,
) -> tuple[_CommitContribution, ...]:
    """Pre: until is less than 100 days after since, and since is a UTC midnight.
    Post: every commit contribution in the period. A period listing _MAX_REPOSITORIES_PER_COLLECTION
    repositories may be cut off, so it is fetched again in halves; one of _MIN_CONTRIBUTION_PERIOD
    or less that still lists that many raises GithubRequestError rather than undercount."""
    repositories = await _fetch_period_repositories(github_client, login, since, until)
    if len(repositories) < _MAX_REPOSITORIES_PER_COLLECTION:
        contributions = tuple(
            contribution
            for repository in repositories
            for contribution in repository.contributions.nodes
        )
    elif until - since > _MIN_CONTRIBUTION_PERIOD:
        # Whole UTC days keep each day's contributions in one half and leave no second between them.
        middle = datetime.combine((since + (until - since) / 2).date(), time(), UTC)
        contributions = (
            *await _fetch_period_commit_contributions(
                github_client, login, since, middle - timedelta(seconds=1)
            ),
            *await _fetch_period_commit_contributions(github_client, login, middle, until),
        )
    else:
        raise GithubRequestError(
            f"GitHub listed its maximum of {_MAX_REPOSITORIES_PER_COLLECTION} repositories for "
            f"{_MIN_CONTRIBUTION_PERIOD.days} days or less, so commits may be missing"
        )
    return contributions


def _contribution_periods(since: datetime, until: datetime) -> list[tuple[datetime, datetime]]:
    """Post: back-to-back periods of at most _CONTRIBUTION_PERIOD covering since to until; each ends a
    second before the next starts, as GitHub's to bound is inclusive."""
    starts = [since]
    while starts[-1] + _CONTRIBUTION_PERIOD < until:
        starts.append(starts[-1] + _CONTRIBUTION_PERIOD)
    ends = [next_start - timedelta(seconds=1) for next_start in starts[1:]] + [until]
    return list(zip(starts, ends, strict=True))


async def fetch_commits_by_day(
    github_client: GithubApiClient,
    login: VerifiedGithubUsername,
    since: datetime,
    until: datetime,
) -> MappingProxyType[date, int]:
    """Pre: since is a UTC midnight.
    Post: the account's commits per UTC day between since and until, across every repository
    GitHub counts them in, or ProfileNotFoundError."""
    commits_by_day: Counter[date] = Counter()
    for start, end in _contribution_periods(since, until):
        for contribution in await _fetch_period_commit_contributions(
            github_client, login, start, end
        ):
            commits_by_day[contribution.occurred_at.astimezone(UTC).date()] += (
                contribution.commit_count
            )
    return MappingProxyType(dict(commits_by_day))


class _WebhookAction(BaseModel):
    action: str


class _InstalledAccount(BaseModel):
    account: _Account


class _InstallationEvent(BaseModel):
    installation: _InstalledAccount


class _RepositoryReference(BaseModel):
    id: int = Field(gt=0)


class _RepositoriesRemovedEvent(BaseModel):
    repositories_removed: list[_RepositoryReference] = Field(min_length=1)


class _RepositoryEvent(BaseModel):
    repository: _RepositoryReference


def _parse_signed_webhook(event_name: str, payload: bytes) -> ConsentWithdrawal | None:
    if event_name in {"installation", "installation_repositories", "repository"}:
        match event_name, _WebhookAction.model_validate_json(payload).action:
            case "installation", "deleted" | "suspend":
                account = _InstallationEvent.model_validate_json(payload).installation.account
                if account.type == "User":
                    return AccountDisconnected(GithubUserId(account.id))
            case "installation_repositories", "removed":
                first_repository, *other_repositories = (
                    _RepositoriesRemovedEvent.model_validate_json(payload).repositories_removed
                )
                return RepositoriesRevoked(
                    (
                        RepositoryId(first_repository.id),
                        *(RepositoryId(repository.id) for repository in other_repositories),
                    )
                )
            case "repository", "publicized" | "deleted" | "transferred":
                repository = _RepositoryEvent.model_validate_json(payload).repository
                return RepositoriesRevoked((RepositoryId(repository.id),))
    return None


def parse_webhook(
    webhook_secret: SecretStr, event_name: str, signature: str, payload: bytes
) -> ConsentWithdrawal | None:
    """Post: the consent the event withdraws, None for an event that withdraws nothing, or
    InvalidWebhookError when the payload is not signed with webhook_secret or is malformed."""
    expected_signature = (
        b"sha256="
        + hmac.new(webhook_secret.get_secret_value().encode(), payload, sha256).hexdigest().encode()
    )
    # Starlette decodes headers as latin-1; bytes keep a non-ASCII header a mismatch, not a crash.
    if not hmac.compare_digest(expected_signature, signature.encode("latin-1")):
        raise InvalidWebhookError("the webhook signature does not match the payload")
    try:
        return _parse_signed_webhook(event_name, payload)
    except ValidationError as error:
        raise InvalidWebhookError(f"the {event_name!r} webhook has an unexpected shape") from error


async def fetch_avatar(avatar_client: GithubAvatarClient, login: VerifiedGithubUsername) -> Avatar:
    """Post: the user's avatar image, or GithubRequestError for a failed or non-image answer."""
    try:
        response = await avatar_client.get(f"/{login}", params={"size": _AVATAR_SIZE_PIXELS})
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise GithubRequestError(f"GitHub could not serve the avatar of {login!r}") from error
    media_type = response.headers.get("Content-Type", "").split(";")[0].strip()
    if media_type not in _AVATAR_MEDIA_TYPES:
        raise GithubRequestError(f"GitHub returned an avatar of type {media_type!r}")
    return Avatar(response.content)
