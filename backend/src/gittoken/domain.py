from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import NewType


class Agent(StrEnum):
    CLAUDE_CODE = "claude_code"
    CODEX = "codex"
    COPILOT = "copilot"
    CURSOR = "cursor"
    DEVIN = "devin"
    JULES = "jules"
    AIDER = "aider"


NAME_BY_AGENT = {
    Agent.CLAUDE_CODE: "Claude Code",
    Agent.CODEX: "Codex",
    Agent.COPILOT: "Copilot",
    Agent.CURSOR: "Cursor",
    Agent.DEVIN: "Devin",
    Agent.JULES: "Jules",
    Agent.AIDER: "Aider",
}


# Lowercase emails each agent leaves as a commit author or co-author.
AGENT_BY_EMAIL = {
    "noreply@anthropic.com": Agent.CLAUDE_CODE,
    "noreply@openai.com": Agent.CODEX,
    "199175422+chatgpt-codex-connector[bot]@users.noreply.github.com": Agent.CODEX,
    "cursoragent@cursor.com": Agent.CURSOR,
    "agent@cursor.com": Agent.CURSOR,
    "198982749+copilot@users.noreply.github.com": Agent.COPILOT,
    "223556219+copilot@users.noreply.github.com": Agent.COPILOT,
    "158243242+devin-ai-integration[bot]@users.noreply.github.com": Agent.DEVIN,
    "161369871+google-labs-jules[bot]@users.noreply.github.com": Agent.JULES,
    "aider@aider.chat": Agent.AIDER,
    "noreply@aider.chat": Agent.AIDER,
}


def find_agent(author_emails: Iterable[str]) -> Agent | None:
    """Post: the first agent among a commit's authors and co-authors, or None for a commit with no agent."""
    for author_email in author_emails:
        if author_email.lower() in AGENT_BY_EMAIL:
            return AGENT_BY_EMAIL[author_email.lower()]
    return None


# v0 guess: ~30 output tokens per added line, ~100 input tokens (mostly cache reads) per output token.
TOKENS_PER_ADDED_LINE = 3000


def estimate_tokens(lines_added: int) -> int:
    return lines_added * TOKENS_PER_ADDED_LINE


@dataclass(frozen=True)
class DayActivity:
    """Agent commits authored on one UTC day and the lines they added."""

    commits: int
    lines_added: int

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.lines_added)


HEATMAP_WEEKS = 53
DAYS_PER_WEEK = 7
_NO_ACTIVITY = DayActivity(0, 0)


@dataclass(frozen=True)
class HeatmapCell:
    week: int
    weekday: int
    level: int


@dataclass(frozen=True)
class MonthLabel:
    week: int
    name: str


@dataclass(frozen=True)
class Heatmap:
    cells: tuple[HeatmapCell, ...]
    month_labels: tuple[MonthLabel, ...]
    total_tokens: int
    agent_commits: int


class Rarity(StrEnum):
    COMMON = "common"
    RARE = "rare"
    EPIC = "epic"
    LEGENDARY = "legendary"
    CHAMPION = "champion"


# v0 guess, lowest first: each tier is ten times the previous one (~3.3k added lines for rare).
MIN_TOKENS_BY_RARITY = {
    Rarity.COMMON: 0,
    Rarity.RARE: 10_000_000,
    Rarity.EPIC: 100_000_000,
    Rarity.LEGENDARY: 1_000_000_000,
    Rarity.CHAMPION: 10_000_000_000,
}


def rarity_for(total_tokens: int) -> Rarity:
    """Post: the highest rarity whose minimum total_tokens reaches."""
    reached_rarities = [
        rarity for rarity, min_tokens in MIN_TOKENS_BY_RARITY.items() if total_tokens >= min_tokens
    ]
    return reached_rarities[-1]


class GithubRequestError(Exception):
    pass


class ProfileNotFoundError(Exception):
    pass


class ProfileStoreError(Exception):
    pass


class SlackNotificationError(Exception):
    pass


class InvalidWebhookError(Exception):
    pass


class InstallationNotFoundError(Exception):
    pass


class OrganizationInstallationError(Exception):
    pass


class InvalidSessionError(Exception):
    pass


class InvalidAuthorizationCodeError(Exception):
    pass


GITHUB_LOGIN_PATTERN = "^[A-Za-z0-9][A-Za-z0-9-]{0,38}$"

# A username that passed the format check at the boundary.
VerifiedGithubUsername = NewType("VerifiedGithubUsername", str)

# The case-insensitive identity of a login: GitHub treats logins that differ only in case as one.
GithubLoginKey = NewType("GithubLoginKey", str)


def login_key(login: VerifiedGithubUsername) -> GithubLoginKey:
    return GithubLoginKey(login.lower())


# Image bytes that GitHub served with a PNG, JPEG or GIF media type.
Avatar = NewType("Avatar", bytes)

# GitHub's immutable numeric user id; logins can be renamed.
GithubUserId = NewType("GithubUserId", int)


# GitHub's id for one account's installation of the GitHub App.
InstallationId = NewType("InstallationId", int)


@dataclass(frozen=True)
class PersonalInstallation:
    github_id: GithubUserId
    login: VerifiedGithubUsername


@dataclass(frozen=True)
class GithubUser:
    github_id: GithubUserId
    login: VerifiedGithubUsername


# A one-time code GitHub hands the browser when a user authorizes the app during installation.
GithubAuthorizationCode = NewType("GithubAuthorizationCode", str)


@dataclass(frozen=True)
class InstallationAuthorization:
    installation_id: InstallationId
    code: GithubAuthorizationCode


# GitHub's immutable numeric repository id; names are never stored.
RepositoryId = NewType("RepositoryId", int)


@dataclass(frozen=True)
class AccountDisconnected:
    github_id: GithubUserId


@dataclass(frozen=True)
class RepositoriesRevoked:
    repository_ids: tuple[RepositoryId, *tuple[RepositoryId, ...]]


# An account took back access, so the profiles scanned from those private repositories are deleted.
type ConsentWithdrawal = AccountDisconnected | RepositoriesRevoked


@dataclass(frozen=True)
class AgentCommit:
    agent: Agent
    authored_day: date
    lines_added: int


@dataclass(frozen=True)
class GithubProfile:
    github_id: GithubUserId
    login: VerifiedGithubUsername
    lines_added_by_agent: MappingProxyType[Agent, int]
    activity_by_day: MappingProxyType[date, DayActivity]
    private_repository_ids: tuple[RepositoryId, ...]

    @property
    def includes_private_repositories(self) -> bool:
        return len(self.private_repository_ids) > 0

    @property
    def total_tokens(self) -> int:
        return estimate_tokens(sum(self.lines_added_by_agent.values()))

    @property
    def tokens_by_agent(self) -> dict[Agent, int]:
        """Post: agents with at least one commit, largest first, ties by agent."""
        return {
            agent: estimate_tokens(lines_added)
            for agent, lines_added in sorted(
                self.lines_added_by_agent.items(), key=lambda item: (-item[1], item[0])
            )
        }

    @property
    def rarity(self) -> Rarity:
        return rarity_for(self.total_tokens)


def profile_from_commits(
    github_id: GithubUserId,
    login: VerifiedGithubUsername,
    commits: Iterable[AgentCommit],
    private_repository_ids: tuple[RepositoryId, ...],
) -> GithubProfile:
    """Post: lines added summed per agent, and commits and lines added summed per authored day."""
    lines_added_by_agent: Counter[Agent] = Counter()
    commits_by_day: Counter[date] = Counter()
    lines_added_by_day: Counter[date] = Counter()
    for commit in commits:
        lines_added_by_agent[commit.agent] += commit.lines_added
        commits_by_day[commit.authored_day] += 1
        lines_added_by_day[commit.authored_day] += commit.lines_added
    return GithubProfile(
        github_id,
        login,
        MappingProxyType(dict(lines_added_by_agent)),
        MappingProxyType(
            {
                day: DayActivity(commit_count, lines_added_by_day[day])
                for day, commit_count in commits_by_day.items()
            }
        ),
        private_repository_ids,
    )


@dataclass(frozen=True)
class LeaderboardEntry:
    login: VerifiedGithubUsername
    total_tokens: int

    @property
    def rarity(self) -> Rarity:
        return rarity_for(self.total_tokens)


def _shade_level(value: int, quartiles: tuple[int, ...]) -> int:
    """Pre: the day is active and quartiles are those of the window's active days.
    Post: 1 to 4 by quartile, as GitHub shades its graph."""
    return 1 + sum(value > quartile for quartile in quartiles)


def _quartiles(active_values: list[int]) -> tuple[int, ...]:
    """Post: the first, second and third quartiles of the values on active days; empty if there are none."""
    ordered_values = sorted(active_values)
    quartiles: tuple[int, ...] = ()
    if ordered_values:
        quartiles = tuple(
            ordered_values[len(ordered_values) * quarter // 4] for quarter in (1, 2, 3)
        )
    return quartiles


def window_first_day(today: date, weeks: int) -> date:
    """Post: the Sunday that starts the window of weeks whose last week holds today."""
    return today - timedelta(
        days=(today.weekday() + 1) % DAYS_PER_WEEK + DAYS_PER_WEEK * (weeks - 1)
    )


def _window_days(first_day: date, today: date) -> list[date]:
    return [first_day + timedelta(days=offset) for offset in range((today - first_day).days + 1)]


def heatmap(profile: GithubProfile, today: date) -> Heatmap:
    """Post: the 53 weeks up to today, Sunday first, one cell per day in date order, each shaded by its tokens."""
    days = _window_days(window_first_day(today, HEATMAP_WEEKS), today)
    activity_by_day = profile.activity_by_day
    daily_activities = [activity_by_day.get(day, _NO_ACTIVITY) for day in days]
    quartile_tokens = _quartiles(
        [activity.tokens for activity in daily_activities if activity.commits]
    )
    return Heatmap(
        cells=tuple(
            HeatmapCell(
                offset // DAYS_PER_WEEK,
                offset % DAYS_PER_WEEK,
                _shade_level(activity.tokens, quartile_tokens) if activity.commits else 0,
            )
            for offset, activity in enumerate(daily_activities)
        ),
        month_labels=tuple(
            MonthLabel(offset // DAYS_PER_WEEK, day.strftime("%b"))
            for offset, day in enumerate(days)
            if offset % DAYS_PER_WEEK == 0 and day.day <= DAYS_PER_WEEK
        ),
        total_tokens=sum(activity.tokens for activity in daily_activities),
        agent_commits=sum(activity.commits for activity in daily_activities),
    )


def commit_levels(
    commits_by_day: Mapping[date, int], first_day: date, today: date
) -> tuple[int, ...]:
    """Pre: first_day is a Sunday no later than today.
    Post: one level per day from first_day to today: 0 for no commits, else 1 to 4 by quartile of
    commits on days with any."""
    daily_commits = [commits_by_day.get(day, 0) for day in _window_days(first_day, today)]
    quartiles = _quartiles([commits for commits in daily_commits if commits])
    return tuple(_shade_level(commits, quartiles) if commits else 0 for commits in daily_commits)
